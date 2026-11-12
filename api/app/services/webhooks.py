"""Processing of webhook elements: broadcast statuses and template lifecycle events. The worker
calls these; controller.py only takes the signed request in."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse  # noqa: F401  (tests patch service.clickhouse)
from app.models.analytics import RANKS, WEBHOOK_EVENTS
from app.repositories.broadcasts import BroadcastRepository
from app.services.broadcasts import broadcast_service_for
from app.core.settings import settings
from app.utils.template_payload import from_meta_components, merge_media_handles
from app.models.templates import Template, utcnow  # noqa: F401  (tests build Template rows from here)
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateService, apply_meta_state, imported_template
from app.core import whatsapp_client as whatsapp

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


def _callback(entry: dict) -> tuple[str, str]:
    """(broadcast_id, contact_id) from the callback data the sender set, or
    ("", "") for a message OpenPing didn't send from a broadcast."""
    try:
        broadcast_id, contact_id = str(entry["biz_opaque_callback_data"]).split(":")
        return str(UUID(broadcast_id)), str(UUID(contact_id))
    except (KeyError, ValueError):
        return "", ""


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
    """Match callback statuses to the broadcast's WABA; mismatches belong to no broadcast ("") despite
    matching callback IDs."""
    owners = await broadcast_service_for(session).scopes({row["broadcast_id"] for row in rows if row["broadcast_id"]})
    checked = []
    for row in rows:
        waba = row.pop("_waba")
        owner = owners.get(row["broadcast_id"])
        if row["broadcast_id"] and (not owner or owner[0] != (waba or settings.meta_waba_id)
                                    or (owner[1] and owner[1] != row["phone_number_id"])):
            row = {**row, "broadcast_id": "", "contact_id": ""}
        checked.append(row)
    return checked


async def _handle_change(
    session: AsyncSession, field: str, value: dict, budget: list[int], waba_id: str,
    resumed: list[str] | None = None,
) -> dict | None:
    """Apply one template event. Broadcasts it re-queues are added to resumed, for the caller to
    wake once committed."""
    meta_template_id = value.get("message_template_id")
    if meta_template_id is None:
        return None

    templates = TemplateService(TemplateRepository(session))
    template = await templates.find_by_meta_id(str(meta_template_id), waba_id)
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
        await templates.stage_change(template, waba_id, "created")
        return {"template_id": None, "meta_template_id": template.meta_template_id,
                "name": template.name, "status": template.status, "field": field}

    if field == "message_template_status_update":
        new_status = _status_from_event(value.get("event"))
        changed = apply_meta_state(template, new_status=new_status, rejected_reason=value.get("reason"))
        # Even if unchanged: a template sync may have seen the reinstatement first.
        if new_status == "APPROVED" and resumed is not None:
            resumed += await BroadcastRepository(session).queue_template_paused(template.id)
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

    await templates.stage_change(template, waba_id, field)
    return {
        "template_id": template.id,
        "meta_template_id": template.meta_template_id,
        "name": template.name,
        "status": template.status,
        "field": field,
    }
