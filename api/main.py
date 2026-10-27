import asyncio
import logging
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from modules.analytics import clickhouse
from modules.auth.route import router as auth_router
from modules.broadcasts import consumer as broadcast_consumer
from modules.messages import queue as send_queue
from modules.broadcasts.route import router as broadcasts_router
from modules.contacts.route import router as contacts_router
from modules.flow_workflow.route import router as flows_router
from modules.db import init_db
from modules.discord_bot import bot as discord_bot
from modules.db.session import engine
from sqlmodel.ext.asyncio.session import AsyncSession
from modules.whatsapp.connection import load_into_settings as load_whatsapp_connection
from modules.environment_variable_settings import settings
from modules.middlewares import AuthenticationMiddleware
from modules.middlewares.access_logging import RedactQuerySecrets
from modules.middlewares.upload_guard import UploadGuard
from modules.templates.route import router as templates_router
from modules.uploads import importer as upload_importer
from modules.uploads.route import router as uploads_router
from modules.webhooks.route import router as webhooks_router
from modules.whatsapp.route import router as whatsapp_router

from modules.flow_workflow.media import LIMITS as FLOW_LIMITS
from modules.inbox.media import LIMITS as INBOX_LIMITS
from modules.inbox.route import media_router as inbox_media_router, router as inbox_router
from modules.inbox import worker as inbox_worker
from modules.inbox.realtime import notifications, router as inbox_live_router
from modules.webhooks import worker as webhook_worker

logger = logging.getLogger(__name__)

logging.getLogger("uvicorn.access").addFilter(RedactQuerySecrets())


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await clickhouse.init_clickhouse()
    async with AsyncSession(engine) as session:
        await load_whatsapp_connection(session, validate_environment=True)
    worker = asyncio.create_task(broadcast_consumer.run_forever())
    inbox = asyncio.create_task(inbox_worker.run_forever())
    webhooks = asyncio.create_task(webhook_worker.run_forever())
    live = asyncio.create_task(notifications.run())
    imports = asyncio.create_task(upload_importer.run_forever())
    discord = asyncio.create_task(discord_bot.run_forever())
    yield
    for task in (worker, inbox, webhooks, live, imports, discord):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await send_queue.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(UploadGuard, limits={"/inbox/media": INBOX_LIMITS, "/flows/media": FLOW_LIMITS})
app.add_middleware(AuthenticationMiddleware)

cors_origins = settings.resolved_cors_origins
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(auth_router)
app.include_router(broadcasts_router)
app.include_router(contacts_router)
app.include_router(flows_router)
app.include_router(templates_router)
app.include_router(uploads_router)
app.include_router(webhooks_router)
app.include_router(whatsapp_router)
app.include_router(inbox_router)
app.include_router(inbox_live_router)
app.include_router(inbox_media_router)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/health/analytics")
async def analytics_health():
    """Internal ClickHouse probe; always returns 200 to avoid restart loops. Alert on
    "clickhouse": "unreachable"."""
    try:
        await clickhouse.execute("SELECT 1", timeout=3)
    except Exception as error:
        return {"clickhouse": "unreachable", "error": str(error)[:200]}
    return {"clickhouse": "ok", "error": None}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
