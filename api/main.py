import asyncio
import logging
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from modules.auth.route import router as auth_router
from modules.broadcasts import consumer as broadcast_consumer
from modules.broadcasts import queue as broadcast_queue
from modules.broadcasts import worker as broadcast_worker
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

logging.getLogger("uvicorn.access").addFilter(RedactQuerySecrets())


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with AsyncSession(engine) as session:
        await load_whatsapp_connection(session, validate_environment=True)
        await backfill_sender_numbers(session)
    worker = asyncio.create_task(
        broadcast_consumer.run_forever()
        if settings.broadcast_queue == "rabbitmq"
        else broadcast_worker.run_forever()
    )
    yield
    worker.cancel()
    with suppress(asyncio.CancelledError):
        await worker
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


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
