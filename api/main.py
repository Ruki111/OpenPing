import asyncio
import logging
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from modules.analytics import closeout as analytics_closeout
from modules.analytics import relay as analytics_relay
from modules.analytics.clickhouse import init_clickhouse
from modules.auth.route import router as auth_router
from modules.broadcasts import consumer as broadcast_consumer
from modules.broadcasts import queue as broadcast_queue
from modules.broadcasts.route import router as broadcasts_router
from modules.broadcasts.sender import backfill_sender_numbers
from modules.contacts.route import router as contacts_router
from modules.db import init_db
from modules.db.session import engine
from sqlmodel.ext.asyncio.session import AsyncSession
from modules.whatsapp.connection import load_into_settings as load_whatsapp_connection
from modules.environment_variable_settings import settings
from modules.middlewares import AuthenticationMiddleware
from modules.middlewares.access_logging import RedactQuerySecrets
from modules.templates.route import router as templates_router
from modules.webhooks.route import router as webhooks_router
from modules.whatsapp.route import router as whatsapp_router
from modules.templates.model import utcnow
from sqlalchemy import text

logger = logging.getLogger(__name__)

logging.getLogger("uvicorn.access").addFilter(RedactQuerySecrets())


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await init_clickhouse()
    async with AsyncSession(engine) as session:
        await load_whatsapp_connection(session, validate_environment=True)
        await backfill_sender_numbers(session)
    worker = asyncio.create_task(broadcast_consumer.run_forever())
    relay = asyncio.create_task(analytics_relay.run_forever())
    closeout = asyncio.create_task(analytics_closeout.run_forever())
    yield
    for task in (worker, relay, closeout):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await broadcast_queue.close()


app = FastAPI(lifespan=lifespan)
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
app.include_router(templates_router)
app.include_router(webhooks_router)
app.include_router(whatsapp_router)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/health/analytics")
async def analytics_health():
    """Relay progress. Kept off /health, which Caddy makes public.

    Always 200, so no orchestrator restarts the API over a ClickHouse outage;
    that shows here as a growing outbox and an old oldest_pending_seconds.
    """
    analytics = {"outbox_rows": None}
    try:
        async with engine.connect() as conn:
            # Capped so a long outage doesn't make every probe a full scan.
            analytics["outbox_rows"] = (await conn.execute(text(
                "SELECT count(*) FROM (SELECT 1 FROM analytics_outbox LIMIT 100001) capped"
            ))).scalar_one()
    except Exception:
        logger.warning("Health check could not read the analytics outbox", exc_info=True)
    now = utcnow()
    for key in ("last_success", "oldest_pending"):
        at = analytics_relay.state[key]
        analytics[f"{key}_seconds"] = round((now - at).total_seconds()) if at else None
    analytics["last_error"] = analytics_relay.state["last_error"]
    return analytics


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
