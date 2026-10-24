"""Signed intake waits for RabbitMQ confirmation; webhooks.worker handles durable processing.
Parsing helpers also serve broadcast reports and template lifecycle events."""

import hashlib
import hmac
import logging
from datetime import datetime, timezone

from fastapi import HTTPException, Request, Response, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse_service as clickhouse
from modules.analytics.model import RANKS, WEBHOOK_EVENTS
from modules.broadcasts.model import Broadcast
from modules.environment_variable_settings import settings
from modules.templates.controller import (
    _waba_scope,
    apply_meta_state,
    imported_template,
    notify_templates_changed,
)
from modules.templates.meta_payload_utility import from_meta_components, merge_media_handles
from modules.templates.model import Template, utcnow
from modules.whatsapp import client_service as whatsapp

logger = logging.getLogger(__name__)

TEMPLATE_FIELDS = {
    "message_template_status_update",
    "message_template_quality_update",
    "template_category_update",
    "message_template_components_update",
}

# A components_update means one Graph call. Bound it so a burst cannot stall
# the handler past Meta's delivery window.
_MAX_COMPONENT_FETCHES = 5
_COMPONENT_FETCH_TIMEOUT = 5.0

# Map webhook event vocabulary to template status explicitly; the two sets of values differ.
_EVENT_STATUSES = {
    "APPROVED",
    "REJECTED",
    "PAUSED",
    "DISABLED",
    "PENDING",
    "PENDING_DELETION",
    "DELETED",
    "IN_APPEAL",
    "LIMIT_EXCEEDED",
}
_EVENT_ALIASES = {"REINSTATED": "APPROVED"}


# Match whole English messages for consent changes, including Meta's STOP PROMOTIONS button; add
# other locales here.
_OPT_OUT_WORDS = {"STOP", "STOP PROMOTIONS", "UNSUBSCRIBE", "OPT OUT"}
_OPT_IN_WORDS = {"START", "SUBSCRIBE"}


def _reply_text(message: dict) -> str:
    """The words a customer sent, whether typed or tapped on a button."""
    kind = message.get("type")
    if kind == "text":
        text = (message.get("text") or {}).get("body")
    elif kind == "button":
        text = (message.get("button") or {}).get("text")
    elif kind == "interactive":
        text = ((message.get("interactive") or {}).get("button_reply") or {}).get("title")
    else:
        text = None
    return " ".join(str(text or "").upper().split())


def _status_from_event(event) -> str | None:
    """Map event to status, or None for quality-only events such as FLAGGED that preserve current
    status."""
    normalized = str(event or "").upper()
    mapped = _EVENT_ALIASES.get(normalized, normalized)
    if mapped in _EVENT_STATUSES:
        return mapped
    if normalized:
        logger.info("Webhook event %s carries no status change", normalized)
    return None


def verify_subscription(mode: str | None, token: str | None, challenge: str | None):
    """Answer Meta's GET handshake when the callback URL is first saved."""
    if not settings.meta_webhook_verify_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp is not connected",
        )

    # Bytes, not str: compare_digest raises TypeError on non-ASCII strings,
    # and this value comes straight off the query string.
    if mode != "subscribe" or not hmac.compare_digest(
        (token or "").encode(), settings.meta_webhook_verify_token.encode()
    ):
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

    expected = hmac.new(
        app_secret.encode(), raw_body, hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(
        expected.encode(), signature_header.split("=", 1)[1].encode()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature"
        )


async def _template_for(session: AsyncSession, meta_template_id: str, waba_id: str) -> Template | None:
    template = (
        await session.exec(
            select(Template).where(
                Template.meta_template_id == meta_template_id, _waba_scope(waba_id)
            )
        )
    ).first()
    if template is not None and template.waba_id is None:
        # Rows from before waba_id existed; meta_template_id is unique, so importing a
        # second copy would fail forever. Claim the row for the WABA Meta named.
        template.waba_id = waba_id
    return template


async def _fetch_template(meta_template_id: str) -> dict | None:
    if not settings.meta_configured:
        return None
    try:
        return await whatsapp.get_message_template(
            meta_template_id, timeout=_COMPONENT_FETCH_TIMEOUT
        )
    except whatsapp.MetaApiError as error:
        logger.warning("Could not fetch template %s: %s", meta_template_id, error)
        return None


async def _fetch_components(meta_template_id: str) -> dict | None:
    """Refetch full components from Meta; partial components_update events omit examples/formats
    and vary by API version."""
    item = await _fetch_template(meta_template_id)
    if item is None:
        return None
    try:
        return from_meta_components(item.get("components") or [])
    except Exception:
        logger.exception("Could not map components for template %s", meta_template_id)
        return None


def _callback(entry: dict) -> tuple[int, int]:
    """(broadcast_id, contact_id) from the callback data the sender set, or
    (0, 0) for a message OpenPing didn't send from a broadcast."""
    try:
        broadcast_id, contact_id = str(entry["biz_opaque_callback_data"]).split(":")
        return int(broadcast_id), int(contact_id)
    except (KeyError, ValueError):
        return 0, 0


def _status_row(entry: dict, raw: str, phone_number_id: str) -> dict:
    """Build an event for each status, retaining Meta's timestamp so repeated events deduplicate
    exactly."""
    try:
        event_ts = datetime.fromtimestamp(int(entry["timestamp"]), timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        event_ts = utcnow()
    errors = entry.get("errors")
    error = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    details = error.get("error_data")
    error_code = error.get("code")
    pricing = entry.get("pricing")
    category = pricing.get("category") if isinstance(pricing, dict) else None
    status_ = WEBHOOK_EVENTS[raw]
    broadcast_id, contact_id = _callback(entry)
    return {
        "broadcast_id": broadcast_id, "contact_id": contact_id, "phone_number_id": phone_number_id,
        "message_id": str(entry["id"]), "status": status_, "status_rank": RANKS[status_],
        "source": "webhook", "event_ts": event_ts, "received_ts": utcnow(),
        "error_code": error_code if isinstance(error_code, int) else None,
        "error": (details.get("details") if isinstance(details, dict) else None)
        or error.get("title") or error.get("message")
        or ("Meta could not deliver this message" if raw == "failed" else None),
        "pricing_category": str(category) if category else None,
    }


def _status_rows(value: dict) -> list[dict]:
    """Rows for every known status in one `messages` change. Each carries its
    WABA as `_waba` until _own_broadcasts has checked it."""
    statuses = value.get("statuses")
    if not isinstance(statuses, list):
        return []
    metadata = value.get("metadata")
    phone_number_id = str((metadata or {}).get("phone_number_id") or "") if isinstance(metadata, dict) else ""
    rows = []
    for entry in statuses:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        raw = str(entry.get("status") or "").lower()
        if raw in WEBHOOK_EVENTS:
            rows.append(_status_row(entry, raw, phone_number_id))
    return rows


async def _own_broadcasts(session: AsyncSession, rows: list[dict]) -> list[dict]:
    """Match callback statuses to the broadcast's WABA; mismatches belong to broadcast 0 despite
    matching callback IDs."""
    ids = {row["broadcast_id"] for row in rows if row["broadcast_id"]}
    owners = {bid: (waba, number) for bid, waba, number in
        (await session.exec(select(Broadcast.id, Broadcast.waba_id, Broadcast.phone_number_id).where(Broadcast.id.in_(ids)))).all()
    } if ids else {}
    checked = []
    for row in rows:
        waba = row.pop("_waba")
        owner = owners.get(row["broadcast_id"])
        if row["broadcast_id"] and (not owner or owner[0] != (waba or settings.meta_waba_id)
                                    or (owner[1] and owner[1] != row["phone_number_id"])):
            row = {**row, "broadcast_id": 0, "contact_id": 0}
        checked.append(row)
    return checked


async def _handle_change(
    session: AsyncSession, field: str, value: dict, budget: list[int], waba_id: str
) -> dict | None:
    meta_template_id = value.get("message_template_id")
    if meta_template_id is None:
        return None

    template = await _template_for(session, str(meta_template_id), waba_id)
    if template is None:
        # Created outside OpenPing. The worker already matched this signed event to our WABA,
        # so fetching it is safe and saves waiting for the next sync.
        if _status_from_event(value.get("event")) in {"DELETED", "PENDING_DELETION"}:
            return None
        if budget[0] <= 0:
            raise RuntimeError("Template fetch budget exhausted; retry this element")
        budget[0] -= 1
        item = await _fetch_template(str(meta_template_id))
        if item is None:
            raise RuntimeError("Unknown template could not be fetched; retry this element")
        template = imported_template(item, waba_id)
        session.add(template)
        await notify_templates_changed(session, waba_id, "created", template)
        return {"template_id": None, "meta_template_id": template.meta_template_id,
                "name": template.name, "status": template.status, "field": field}

    if field == "message_template_status_update":
        changed = apply_meta_state(
            template,
            new_status=_status_from_event(value.get("event")),
            rejected_reason=value.get("reason"),
        )
    elif field == "message_template_quality_update":
        changed = apply_meta_state(
            template, quality_score=value.get("new_quality_score")
        )
    elif field == "message_template_components_update":
        if budget[0] <= 0:
            raise RuntimeError("Template component fetch budget exhausted; retry this element")
        budget[0] -= 1
        components = await _fetch_components(str(meta_template_id))
        if components is None:
            raise RuntimeError("Template components could not be fetched; retry this element")
        changed = apply_meta_state(
            template,
            components=merge_media_handles(components, template.components),
        )
    else:  # template_category_update
        changed = apply_meta_state(template, category=value.get("new_category"))

    if not changed:
        return None

    session.add(template)
    await notify_templates_changed(session, waba_id, field, template)
    return {
        "template_id": template.id,
        "meta_template_id": template.meta_template_id,
        "name": template.name,
        "status": template.status,
        "field": field,
    }


async def receive_event(request: Request, session: AsyncSession) -> dict:
    from modules.webhooks.worker_service import publish
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > settings.webhook_max_bytes:
            raise HTTPException(413, "Webhook body exceeds configured limit")
    body = bytes(raw)
    from modules.inbox.service import active_scope
    from modules.whatsapp.connection_service import uses_environment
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
