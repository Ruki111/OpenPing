"""Signed intake waits for RabbitMQ confirmation; webhooks.worker handles durable processing."""

import logging

import whatsapp_sdk
from fastapi import HTTPException, Request, Response, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.settings import settings
from app.core.whatsapp_connection import active_scope, uses_environment

logger = logging.getLogger(__name__)


def verify_subscription(mode: str | None, token: str | None, challenge: str | None):
    """Answer Meta's GET handshake when the callback URL is first saved."""
    if not settings.meta_webhook_verify_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp is not connected",
        )

    params = {"hub.mode": mode, "hub.verify_token": token}
    if whatsapp_sdk.verify_challenge(params, settings.meta_webhook_verify_token) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Verification failed"
        )

    if not challenge:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Missing hub.challenge"
        )

    # Meta expects the raw challenge echoed back, not JSON.
    return Response(content=challenge, media_type="text/plain")


def verify_signature(raw_body: bytes, signature_header: str | None, *, app_secret: str | None = None) -> None:
    """Verify Meta's HMAC; this public endpoint has no session authentication."""
    app_secret = settings.meta_app_secret if app_secret is None else app_secret
    if not app_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp is not connected",
        )

    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Hub-Signature-256",
        )

    if not whatsapp_sdk.verify_signature(app_secret, raw_body, signature_header):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature"
        )


async def receive_event(request: Request, session: AsyncSession) -> dict:
    from app.workers.webhook_worker import publish
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > settings.webhook_max_bytes:
            raise HTTPException(413, "Webhook body exceeds configured limit")
    body = bytes(raw)
    waba, number, connection = await active_scope(session)
    if not waba or not number:
        raise HTTPException(503, "WhatsApp is not connected")
    secret = connection.app_secret if connection and not uses_environment() else settings.meta_app_secret
    verify_signature(body, request.headers.get("x-hub-signature-256"), app_secret=secret)
    try:
        receipt_id = await publish(body, waba=waba, number=number)
    except Exception as error:
        logger.warning("Webhook not confirmed by broker: %s", type(error).__name__)
        raise HTTPException(503, "Webhook was not durably confirmed; retry later") from error
    return {"received": True, "receipt_id": receipt_id}
