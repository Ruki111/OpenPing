"""Receiver for WhatsApp Business Account webhooks.

Two families of event arrive on this one endpoint.

`messages` carries per-message delivery status — sent / delivered / read /
failed — keyed by the wamid the send call returned. That is the only thing
that ever moves a broadcast recipient past SENT: the Graph response says Meta
accepted the message, not that a handset received it.

The rest push template lifecycle events instead of making us poll:

  message_template_status_update      APPROVED / REJECTED / PAUSED / DISABLED
  message_template_quality_update     GREEN / YELLOW / RED after real sends
  template_category_update            Meta re-classified the template
  message_template_components_update  someone edited it in WhatsApp Manager

Delivery requires three things to line up: the callback URL verified below,
the WABA subscribed to the app (POST /{waba-id}/subscribed_apps), and the
app subscribed to these webhook fields in the App Dashboard.
"""

import hashlib
import hmac
import logging
from datetime import datetime, timezone

from fastapi import HTTPException, Request, Response, status
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics.model import WEBHOOK_EVENTS, AnalyticsOutbox
from modules.broadcasts.model import OptOut
from modules.broadcasts.delivery import apply_receipt, record_status
from modules.environment_variable_settings import settings
from modules.templates.controller import apply_meta_state
from modules.templates.meta_payload import from_meta_components, merge_media_handles
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp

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

# The status webhook reports an `event`, which overlaps with but is not the
# same vocabulary as the `status` field. Writing one straight into the other
# left rows in states nothing else recognises — blocking Edit until a sync
# and rendering an unstyled badge.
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

# Meta delivery statuses; ordering is enforced by broadcasts.delivery.PRIORITY.
_DELIVERY_STATUSES = {"sent": "SENT", "failed": "FAILED", "delivered": "DELIVERED", "read": "READ"}


# Replies that opt a number out of, or back into, broadcasts. Matched on the
# whole message, so "stop" opts out but "don't stop the sale" does not.
# "STOP PROMOTIONS" is the quick-reply text of Meta's marketing opt-out button.
# ponytail: English keywords only; add your markets' words here.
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
    """The status an `event` implies, or None if it does not imply one.

    FLAGGED is the common case for None: it is a quality warning, and the
    template keeps whatever status it had.
    """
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


def verify_signature(raw_body: bytes, signature_header: str | None) -> None:
    """Confirm the payload really came from Meta.

    The endpoint is unauthenticated by necessity, so the HMAC is the only
    thing standing between the internet and our template table.
    """
    if not settings.meta_app_secret:
        if settings.app_env == "development":
            logger.warning(
                "WhatsApp app secret unset — accepting webhook without signature "
                "verification. Do not run this in production."
            )
            return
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
        settings.meta_app_secret.encode(), raw_body, hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(
        expected.encode(), signature_header.split("=", 1)[1].encode()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature"
        )


async def _template_for(session: AsyncSession, meta_template_id: str) -> Template | None:
    return (
        await session.exec(
            select(Template).where(Template.meta_template_id == meta_template_id)
        )
    ).first()


async def _fetch_components(meta_template_id: str) -> dict | None:
    """Pull the template's current components straight from Meta.

    The components_update payload is a flattened partial projection
    (message_template_element, message_template_buttons, ...) rather than the
    `components` array — it omits examples and formats, and its keys have
    shifted between API versions. Refetching keeps one mapper as the single
    source of truth instead of a second, divergent one.
    """
    if not settings.meta_configured:
        return None
    try:
        item = await whatsapp.get_message_template(
            meta_template_id, timeout=_COMPONENT_FETCH_TIMEOUT
        )
    except whatsapp.MetaApiError as error:
        logger.warning(
            "Could not refetch components for template %s: %s",
            meta_template_id,
            error,
        )
        return None
    try:
        return from_meta_components(item.get("components") or [])
    except Exception:
        logger.exception("Could not map components for template %s", meta_template_id)
        return None


def _outbox_event(entry: dict, raw: str, waba_id: str) -> AnalyticsOutbox:
    """Every status Meta sends, duplicates and late ones included.

    Unlike the ranked receipt, history keeps them all; ClickHouse collapses
    exact repeats. Meta's timestamp is what makes a repeat exact.
    """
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
    return AnalyticsOutbox(
        message_id=str(entry["id"]), waba_id=waba_id, status=WEBHOOK_EVENTS[raw],
        source="webhook", event_ts=event_ts,
        error_code=error_code if isinstance(error_code, int) else None,
        error=(details.get("details") if isinstance(details, dict) else None)
        or error.get("title") or error.get("message"),
        pricing_category=str(category) if category else None,
    )


async def _handle_status(
    session: AsyncSession, value: dict, waba_id: str | None = None
) -> list[dict]:
    """Retain callbacks that arrive before the send response is committed."""
    statuses = value.get("statuses")
    if not isinstance(statuses, list) or not statuses:
        return []
    if waba_id is None:
        waba_id = settings.meta_waba_id
    if not waba_id:
        return []
    entries = [entry for entry in statuses if isinstance(entry, dict) and entry.get("id")]
    applied = []
    for entry in sorted(entries, key=lambda item: str(item["id"])):
        raw = str(entry.get("status") or "").lower()
        if raw in WEBHOOK_EVENTS:
            session.add(_outbox_event(entry, raw, waba_id))
        mapped = _DELIVERY_STATUSES.get(raw)
        if mapped is None:
            continue
        error_code = None
        error_message = None
        if raw == "failed":
            errors = entry.get("errors") or []
            error = errors[0] if errors and isinstance(errors[0], dict) else {}
            error_code = error.get("code")
            details = error.get("error_data") or {}
            error_message = (
                (details.get("details") if isinstance(details, dict) else None)
                or error.get("title")
                or error.get("message")
                or "Meta could not deliver this message"
            )
        receipt = await record_status(
            session, message_id=str(entry["id"]), waba_id=waba_id,
            status=mapped, error_code=error_code, error=error_message,
        )
        if receipt:
            applied += await apply_receipt(session, receipt)
    return applied


async def _handle_inbound(
    session: AsyncSession, waba_id: str | None, value: dict
) -> list[dict]:
    """Record STOP / START replies against the WABA they were sent to.

    Upsert and delete are both idempotent, which is what an at-least-once
    webhook needs.
    """
    applied = []
    for message in value.get("messages") or []:
        if not isinstance(message, dict) or not message.get("from"):
            continue
        phone = "".join(ch for ch in str(message["from"]) if ch.isdigit())
        words = _reply_text(message)
        if words in _OPT_OUT_WORDS:
            await session.execute(
                insert(OptOut)
                .values(waba_id=waba_id, phone=phone, source="keyword", created_at=utcnow())
                .on_conflict_do_nothing(index_elements=["waba_id", "phone"])
            )
            applied.append({"phone": phone, "opted_out": True, "field": "messages"})
        elif words in _OPT_IN_WORDS:
            await session.execute(
                delete(OptOut).where(OptOut.waba_id == waba_id, OptOut.phone == phone)
            )
            applied.append({"phone": phone, "opted_out": False, "field": "messages"})
    return applied


async def _handle_change(
    session: AsyncSession, field: str, value: dict, budget: list[int]
) -> dict | None:
    meta_template_id = value.get("message_template_id")
    if meta_template_id is None:
        return None

    template = await _template_for(session, str(meta_template_id))
    if template is None:
        # Templates created directly in Business Manager have no local row.
        # Sync imports those; doing it here would mean a public, unauthenticated
        # endpoint making outbound Graph calls for arbitrary ids.
        logger.info("Webhook for unknown template %s — ignored", meta_template_id)
        return None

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
            logger.warning("Component refetch budget exhausted; leaving %s to sync", meta_template_id)
            return None
        budget[0] -= 1
        components = await _fetch_components(str(meta_template_id))
        if components is None:
            return None
        changed = apply_meta_state(
            template,
            components=merge_media_handles(components, template.components),
        )
    else:  # template_category_update
        changed = apply_meta_state(template, category=value.get("new_category"))

    if not changed:
        return None

    session.add(template)
    return {
        "template_id": template.id,
        "meta_template_id": template.meta_template_id,
        "name": template.name,
        "status": template.status,
        "field": field,
    }


async def receive_event(request: Request, session: AsyncSession) -> dict:
    raw_body = await request.body()
    verify_signature(raw_body, request.headers.get("x-hub-signature-256"))

    try:
        payload = await request.json()
    except ValueError:
        # Never make Meta retry a payload we will never parse.
        logger.warning("Webhook body was not JSON")
        return {"received": True, "applied": []}

    if not isinstance(payload, dict):
        logger.warning("Webhook body was not a JSON object")
        return {"received": True, "applied": []}

    if payload.get("object") != "whatsapp_business_account":
        return {"received": True, "applied": []}

    applied = []
    budget = [_MAX_COMPONENT_FETCHES]
    delivery_batches: dict[str, list] = {}
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            field = change.get("field")
            value = change.get("value") or {}
            if not isinstance(value, dict):
                continue

            if field == "messages":
                statuses = value.get("statuses")
                if isinstance(statuses, list):
                    delivery_batches.setdefault(str(entry.get("id") or ""), []).extend(statuses)
                applied += await _handle_inbound(session, entry.get("id"), value)
                continue

            if field not in TEMPLATE_FIELDS:
                continue
            result = await _handle_change(session, field, value, budget)
            if result:
                applied.append(result)

    # Sorted across the whole payload so lock order matches the sender's.
    for waba_id, statuses in sorted(delivery_batches.items()):
        applied += await _handle_status(session, {"statuses": statuses}, waba_id)

    try:
        # Always commit: an unmatched receipt is reconciled when the sender saves.
        await session.commit()
        if applied:
            logger.info("Applied %d WhatsApp webhook update(s)", len(applied))
    except IntegrityError as error:
        await session.rollback()
        # Deduplication is handled by conditional upserts. An arbitrary integrity
        # failure is not evidence of a duplicate: acknowledge only persisted work.
        logger.exception("Webhook commit failed; requesting redelivery")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook could not be persisted; retry later",
        ) from error

    # Unknown/unmatched events can be acknowledged, but failed persistence must
    # remain non-200 so Meta can retry. Early unmatched receipts were committed.
    return {"received": True, "applied": applied}
