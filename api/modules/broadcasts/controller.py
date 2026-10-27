import csv
import io
import json
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import HTTPException, Request, Response, UploadFile, status
from sqlalchemy import func, text, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import reports
from modules.broadcasts import allowance
from modules.broadcasts.model import Broadcast, blocks
from modules.broadcasts.payload import (
    MissingValue,
    build_components,
    missing_variables,
    required_variables,
    unsupported_reason,
)
from modules.broadcasts.queue import signal_broadcast, start_broadcast
from modules.broadcasts.schemas import BroadcastCreate, BroadcastPreview, BroadcastTest
from modules.contacts.model import Contact, OptOut, phone_digits
from modules.environment_variable_settings import settings
from modules.middlewares import current_user_id
from modules.templates.repository import TemplateRepository, waba_scope
from modules.templates.service import TemplateService
from modules.templates.model import Template, utcnow
from modules.uploads import audience
from modules.uploads.model import Upload
from modules.whatsapp import client as whatsapp
from modules.whatsapp.connection import active_waba_id, configuration_error

logger = logging.getLogger(__name__)

# Meta will not send an unapproved template, and a broadcast is the wrong
# place to find that out.
_SENDABLE_STATUS = "APPROVED"

# What a Meta error code means to the person reading the report. Only codes
# with something actionable to say — anything else shows Meta's own text.
ERROR_LABELS = {
    10: "Meta denied sending for this WhatsApp Business Account — check the token's WABA access and sending-number registration",
    130429: "Meta's throughput limit was hit — send again shortly",
    131026: "Not deliverable — the number may not be on WhatsApp",
    131047: "More than 24 hours since this person last messaged you",
    131053: "WhatsApp could not download the attachment — upload the file instead of using this URL",
    131048: "Too many of your recent messages were reported as spam",
    131049: "Meta capped marketing messages to this person — retry after 24 hours",
    131050: "This person stopped marketing messages from you",
    131056: "Too many messages to this number in a short time",
    132000: "The number of variables does not match the template",
    132001: "The template does not exist in this language, or is not approved",
    132015: "Meta paused this template for low quality",
    132016: "Meta disabled this template for low quality",
}


def error_label(recipient: dict) -> str | None:
    """`recipient` is a recipient row dict (see _recipients)."""
    return ERROR_LABELS.get(recipient["error_code"]) or recipient["error"]


def _require_sending_configured() -> None:
    if error := configuration_error():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"WhatsApp configuration is invalid: {error}",
        )
    if not settings.meta_sending_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Sending is not configured. Finish onboarding to connect "
                "your WhatsApp number."
            ),
        )


_MEDIA_TYPES = {
    "image/jpeg": ("image", 5 * 1024 * 1024),
    "image/png": ("image", 5 * 1024 * 1024),
    "video/mp4": ("video", 16 * 1024 * 1024),
    "video/3gpp": ("video", 16 * 1024 * 1024),
    "application/pdf": ("document", 100 * 1024 * 1024),
}


async def upload_media(file: UploadFile) -> dict:
    """Upload one shared campaign attachment without sending any messages."""
    _require_sending_configured()
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    media_type = _MEDIA_TYPES.get(content_type)
    if media_type is None:
        raise HTTPException(400, "Upload a JPEG/PNG image, MP4/3GP video, or PDF document")
    kind, limit = media_type
    content = await file.read(limit + 1)
    if not content:
        raise HTTPException(400, "The attachment is empty")
    if len(content) > limit:
        raise HTTPException(413, f"{kind.capitalize()} attachments must be at most {limit // (1024 * 1024)} MB")
    filename = (file.filename or f"attachment.{kind}").replace("\\", "/").rsplit("/", 1)[-1]
    try:
        media_id = await whatsapp.upload_message_media(
            file_name=filename, file_type=content_type, content=content,
        )
    except whatsapp.MetaApiError as error:
        raise HTTPException(
            400 if error.code and error.status_code < 500 else 502,
            detail=f"Attachment upload failed: {error.message}",
        ) from error
    return {"media_id": media_id, "media_type": kind, "filename": filename}


async def _owned_broadcast(
    session: AsyncSession, broadcast_id: int, owner_id: int
) -> Broadcast:
    """Fetch a user-owned broadcast; another user's broadcast returns 404."""
    broadcast = await session.get(Broadcast, broadcast_id)
    if broadcast is None or broadcast.owner_id != owner_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Broadcast not found"
        )
    return broadcast


async def _dashboard_counts(owner_id: int, broadcasts: list[Broadcast]) -> dict[int, dict]:
    """Derive recipient counts from strongest ClickHouse events; return empty counts during an
    outage."""
    if not broadcasts:
        return {}
    try:
        found = await reports.counts([b.id for b in broadcasts])
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse counts unavailable: %s", error)
        return {}
    return {b.id: reports.with_pending(found.get(b.id, {}), b.total) for b in broadcasts}


def delivery_outcome(counts: dict[str, int]) -> str:
    """Separate message delivery from the worker's COMPLETED run state."""
    if counts.get("PENDING"):
        return "PENDING"
    if counts.get("IN_FLIGHT"):
        return "UNKNOWN"
    accepted = sum(counts.get(key, 0) for key in ("SENT", "DELIVERED", "READ"))
    if counts.get("FAILED"):
        return "PARTIAL_FAILURE" if accepted else "FAILED"
    if counts.get("SENT"):
        return "AWAITING_DELIVERY"
    if counts.get("DELIVERED") or counts.get("READ"):
        return "DELIVERED"
    return "SKIPPED" if counts.get("SKIPPED") else "PENDING"


async def daily_allowance() -> dict:
    """Meta's daily messaging limit for the connected number, and how much of
    it OpenPing used in the last 24 hours, for the New broadcast page."""
    room = await allowance.check(settings.meta_phone_number_id, 0)
    return {
        "known": room.status != "unknown",
        "unlimited": room.status == "unlimited",
        "limit": room.limit,
        "used": room.used,
        "available": room.available,
    }


async def list_sendable_templates(request: Request, session: AsyncSession) -> dict:
    """List approved sendable templates with required variables derived from their stored
    components."""
    rows = (
        await session.exec(
            select(Template).where(
                Template.channel == "whatsapp",
                Template.status == _SENDABLE_STATUS,
                waba_scope(await active_waba_id(session)),
            )
        )
    ).all()

    templates = []
    for row in rows:
        reason = unsupported_reason(row.components)
        templates.append(
            {
                "id": row.id,
                "name": row.name,
                "category": row.category,
                "language": row.language,
                "type": (row.components or {}).get("type") or "STANDARD",
                "components": row.components,
                "quality_score": row.quality_score,
                # Listed either way, with the reason attached: silently hiding
                # an approved template is how "why can't I send this?" starts.
                "sendable": reason is None,
                "reason": reason,
                "variables": required_variables(row.components),
            }
        )

    return {"templates": templates}


async def preview_broadcast(
    request: Request, body: BroadcastPreview, session: AsyncSession
) -> dict:
    """The exact components array one recipient would receive. Sends nothing."""
    template = await TemplateService(TemplateRepository(session)).get_scoped(
        body.template_id, await active_waba_id(session)
    )

    contact = None
    if body.contact_id is not None:
        contact = await session.get(Contact, body.contact_id)
        if contact is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found"
            )

    try:
        components = build_components(template.components, body.variables, contact)
    except MissingValue as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error

    return {
        "template": template.name,
        "language": template.language,
        "to": phone_digits(contact.phone) if contact else None,
        "components": components,
    }


async def _sendable_template(
    session: AsyncSession, template_id: int, waba_id: str | None, variables: dict, columns=()
) -> Template:
    """Validate sendability and variables for both real and test sends; raise 4xx on rejection."""
    template = await TemplateService(TemplateRepository(session)).get_scoped(template_id, waba_id)

    if template.status != _SENDABLE_STATUS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"'{template.name}' is {template.status.replace('_', ' ').lower()}. "
                "Only approved templates can be sent."
            ),
        )

    reason = unsupported_reason(template.components)
    if reason:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)

    missing = missing_variables(template.components, variables, columns)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fill in every variable first: {', '.join(missing)}",
        )
    return template


async def _opted_out(session: AsyncSession, waba_id: str | None, phones, *, marketing: bool) -> set[str]:
    return set(
        (
            await session.exec(
                select(OptOut.phone).where(
                    OptOut.waba_id == waba_id, OptOut.phone.in_(list(phones)), blocks(marketing)
                )
            )
        ).all()
    )


async def _created_by(session: AsyncSession, owner_id: int, key: str) -> dict | None:
    """The broadcast an earlier request with this Idempotency-Key created."""
    broadcast = (
        await session.exec(
            select(Broadcast).where(Broadcast.owner_id == owner_id, Broadcast.request_key == key)
        )
    ).first()
    if broadcast is None:
        return None
    # ponytail: no request fingerprint. A reused key with a different body
    # still gets the first broadcast; compare the body if clients ever reuse keys.
    return {
        "message": f"Already created: '{broadcast.name}' to {broadcast.total} contacts",
        "broadcast": broadcast.model_dump(),
        "skipped": 0,
    }


# Contacts opted out of this WABA's broadcasts. ponytail: all of them, then
# checked against the upload; fine while opt-outs number in the thousands.
_OPTED_OUT_IDS = text("""
    SELECT c.id FROM opt_outs o JOIN contacts c ON c.phone_digits = o.phone
    WHERE o.waba_id = :waba AND (o.suppressed OR (:marketing AND o.marketing_stopped))
""")


async def _opted_out_count(session: AsyncSession, waba_id: str, upload_id: int | None, contact_ids: list[int],
                           *, marketing: bool) -> int:
    """How many of the upload's contacts (or of `contact_ids`) opted out."""
    opted = (await session.execute(_OPTED_OUT_IDS, {"waba": waba_id, "marketing": marketing})).scalars().all()
    if upload_id is None:
        return len(set(opted) & set(contact_ids))
    return sum([len(await audience.members(upload_id, opted[i:i + 10_000])) for i in range(0, len(opted), 10_000)])


async def _selection_upload(session: AsyncSession, owner_id: int, contact_ids: list[int]) -> tuple[Upload, list[Contact]]:
    """Represent hand-picked contacts as an upload, preserving contact.name; write its audience
    after creation is assured."""
    contacts = (await session.exec(select(Contact).where(Contact.id.in_(contact_ids)))).all()
    contacts = [c for c in contacts if phone_digits(c.phone)]
    if not contacts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="None of the selected contacts have a usable phone number",
        )
    upload = Upload(
        file_name="Selected contacts", uploaded_by=owner_id, status="DONE", columns=["name"],
        rows_done=len(contacts), contacts=len(contacts),
    )
    session.add(upload)
    await session.flush()
    return upload, contacts


async def create_broadcast(
    request: Request, body: BroadcastCreate, session: AsyncSession
) -> dict:
    owner_id = current_user_id(request)
    key = request.headers.get("Idempotency-Key") or None
    if key and len(key) > 200:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is too long")
    if key and (earlier := await _created_by(session, owner_id, key)):
        return earlier
    waba_id = await active_waba_id(session)
    _require_sending_configured()

    selected: list[Contact] = []
    if body.upload_id is not None:
        # Locked until the broadcast is committed, so importer.cleanup can't
        # delete this upload's audience in between.
        upload = await session.get(Upload, body.upload_id, with_for_update=True)
        if upload is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
        if upload.status != "DONE":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "IMPORTING": "This upload is still importing",
                    "EXPIRED": "This upload's contacts were cleared after its broadcasts finished; upload the file again",
                }.get(upload.status, "This upload failed to import"),
            )
        columns = upload.columns
    else:
        upload, columns = None, ["name"]
    template = await _sendable_template(session, body.template_id, waba_id, body.variables, columns)
    if body.reminder_template_id is not None:
        # Checked now so a bad reminder fails here, not silently a day after sending.
        await _sendable_template(session, body.reminder_template_id, waba_id, body.reminder_variables, columns)
    if upload is None:
        upload, selected = await _selection_upload(session, owner_id, body.contact_ids)

    # Counted, not removed: the sender skips anyone opted out when it gets to
    # them, so a STOP after this moment counts too.
    try:
        skipped = await _opted_out_count(
            session, waba_id, None if selected else upload.id, [c.id for c in selected],
            marketing=template.category == "MARKETING")
    except audience.RedisError as error:
        logger.warning("Redis unavailable creating a broadcast: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The contact list store (Redis) is unavailable; try again shortly",
        ) from error
    if skipped == upload.contacts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every contact in this upload has opted out of broadcasts",
        )
    total = upload.contacts

    # Over the full daily limit: rejected unless the caller chose to skip whoever doesn't fit. Over
    # only today's remaining allowance: the sender waits or skips, as chosen.
    phone_number_id = settings.meta_phone_number_id
    room = await allowance.check(phone_number_id, total - skipped)
    if room.status == "over" and body.on_limit != "skip":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=room.message)

    # Capture attributes before commit expires them; later lazy loads would fail in this async
    # context.
    template_name = template.name

    broadcast = Broadcast(
        owner_id=owner_id,
        waba_id=waba_id,
        phone_number_id=settings.meta_phone_number_id or None,
        name=body.name,
        template_id=template.id,
        template_name=template.name,
        language=template.language,
        category=template.category,
        variables=body.variables,
        status="QUEUED",
        run_after=body.scheduled_at or utcnow(),
        upload_id=upload.id,
        on_limit=body.on_limit,
        total=total,
        request_key=key,
        reminder_template_id=body.reminder_template_id,
        reminder_variables=body.reminder_variables if body.reminder_template_id is not None else None,
    )
    session.add(broadcast)
    try:
        await session.flush()
    except IntegrityError:
        # The same key raced in from a second request and won.
        await session.rollback()
        if key and (earlier := await _created_by(session, owner_id, key)):
            return earlier
        raise
    if selected:
        # ponytail: if the commit below fails, these keys stay with no upload
        # row to clean them up; small (a hand-picked list) and rare.
        await audience.add(upload.id, [(c.id, {"name": c.name}) for c in selected])

    await session.commit()
    await session.refresh(broadcast)

    # Nothing is sent from here: the broadcast's workflow waits for run_after, then sends.
    await start_broadcast(broadcast.id)
    logger.info(
        "Queued broadcast %s (%s) to %d contacts",
        broadcast.id,
        template_name,
        total,
    )

    message = (
        f"Scheduled '{template_name}' to {total} contacts"
        if body.scheduled_at
        else f"Sending '{template_name}' to {total} contacts"
    )
    if skipped:
        message += f" ({skipped} will be skipped: opted out)"
    if body.reminder_template_id is not None:
        message += ". A reminder follows 24 hours after it finishes, to anyone who hasn't replied"
    if room.status in ("wait", "over") and body.on_limit == "skip":
        message += (f". Meta's daily limit has room for {room.available:,} now; "
                    "the rest will be skipped")
    elif room.status == "wait":
        message += f". It will wait for Meta's daily limit: {room.message}"
    elif room.status == "unknown":
        message += f". {room.message}"
    return {
        "message": message,
        "broadcast": broadcast.model_dump(),
        "skipped": skipped,
    }


async def send_test(request: Request, body: BroadcastTest, session: AsyncSession) -> dict:
    """Send the real message to one contact. No broadcast row, no recipients."""
    waba_id = await active_waba_id(session)
    _require_sending_configured()
    template = await _sendable_template(session, body.template_id, waba_id, body.variables)

    contact = await session.get(Contact, body.contact_id)
    if contact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    to = phone_digits(contact.phone)
    if not to:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This contact has no usable phone number",
        )
    if await _opted_out(session, waba_id, [to], marketing=template.category == "MARKETING"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This contact has opted out of broadcasts",
        )

    try:
        components = build_components(template.components, body.variables, contact)
    except MissingValue as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error

    from modules.inbox.coordinator import sender_turn
    from modules.broadcasts.pacing import pace
    try:
        async with sender_turn(settings.meta_phone_number_id) as held:
            if not held:
                raise HTTPException(429, "The sender is busy. Try the test again shortly.")
            speed = await pace(settings.meta_phone_number_id)
            await speed.limiter.acquire()
            response = await whatsapp.send_template_message(
                to=to,
                name=template.name,
                language=template.language,
                components=components,
                marketing=template.category == "MARKETING",
            )
    except whatsapp.MetaApiError as error:
        label = ERROR_LABELS.get(error.code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Meta refused the test: {label or error.message}",
        ) from error

    messages = response.get("messages") if isinstance(response, dict) else None
    message_id = (
        messages[0].get("id")
        if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
    )
    if not message_id:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Meta returned no message ID; the send outcome is unknown. Check the recipient before retrying.",
        )
    return {"message": f"Test sent to {contact.name}", "message_id": message_id}


async def list_broadcasts(
    request: Request, session: AsyncSession, limit: int = 20, offset: int = 0
) -> dict:
    owner_id = current_user_id(request)
    query = select(Broadcast).where(Broadcast.owner_id == owner_id)

    total = (await session.exec(select(func.count()).select_from(query.subquery()))).one()
    rows = (
        await session.exec(query.order_by(Broadcast.id.desc()).offset(offset).limit(limit))
    ).all()

    counts = await _dashboard_counts(owner_id, list(rows))
    return {
        "broadcasts": [
            {
                **row.model_dump(),
                "counts": counts.get(row.id, {}),
                "delivery_outcome": delivery_outcome(counts.get(row.id, {})),
            }
            for row in rows
        ],
        "total": total,
    }


async def get_broadcast(
    request: Request,
    broadcast_id: int,
    session: AsyncSession,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)

    counts = (await _dashboard_counts(owner_id, [broadcast])).get(broadcast_id)
    if counts is None:  # ClickHouse is down
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This broadcast's report is temporarily unavailable; try again shortly",
        )
    async with _clickhouse_or_503(broadcast_id):
        recipients = await _recipients(session, broadcast, limit=limit, offset=offset)
    return {
        "broadcast": broadcast.model_dump(),
        "counts": counts,
        "delivery_outcome": delivery_outcome(counts),
        "recipients": [{**row, "error_label": error_label(row)} for row in recipients],
    }


# Contacts per ClickHouse lookup when exporting; their ids go in the URL.
_EXPORT_PAGE = 1000


async def _recipients(
    session: AsyncSession, broadcast: Broadcast, *, limit: int, offset: int = 0, after_id: int = 0
) -> list[dict]:
    """A page of the broadcast's contacts, in send order, each with its status
    from ClickHouse. Contacts with no row yet are PENDING."""
    if broadcast.upload_id is None:
        return []
    # Use the retained audience to include PENDING contacts; after expiry, list contacts with
    # ClickHouse events.
    try:
        kept = await audience.exists(broadcast.upload_id)
        if kept:
            ids = await audience.page(broadcast.upload_id, after=after_id, offset=offset, limit=limit)
        else:
            ids = await reports.contact_ids(broadcast.id, after=after_id, offset=offset, limit=limit)
        fields = await audience.fields(broadcast.upload_id, ids) if kept else {}
    except audience.RedisError as error:
        raise RuntimeError(f"Redis: {error}") from error  # a 503, like ClickHouse
    if not ids:
        return []
    contacts = (await session.exec(select(Contact).where(Contact.id.in_(ids)).order_by(Contact.id))).all()
    page = [(fields.get(c.id), c) for c in contacts]
    found = await reports.states(broadcast.id, [contact.id for _, contact in page])
    pending = {"status": "PENDING", "message_id": None, "error_code": None, "error": None, "updated_at": None,
               "sent_at": None}
    return [
        {
            "id": contact.id,
            "contact_id": contact.id,
            "name": (fields or {}).get("name") or contact.name,
            "phone": phone_digits(contact.phone),
            **found.get(contact.id, pending),
        }
        for fields, contact in page
    ]


@asynccontextmanager
async def _clickhouse_or_503(broadcast_id: int):
    try:
        yield
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse read for broadcast %s failed: %s", broadcast_id, error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This broadcast's report is temporarily unavailable; try again shortly",
        ) from error


async def _clickhouse_counts(broadcast: Broadcast) -> dict[str, int]:
    found = await reports.counts([broadcast.id])
    return reports.with_pending(found.get(broadcast.id, {}), broadcast.total)


async def broadcast_report(request: Request, broadcast_id: int, session: AsyncSession) -> dict:
    """Count each recipient's strongest ClickHouse event using GET /broadcasts/{id} keys; 503 if
    unavailable."""
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)
    async with _clickhouse_or_503(broadcast_id):
        counts = await _clickhouse_counts(broadcast)
    return {
        "broadcast_id": broadcast_id,
        "total": broadcast.total,
        "counts": counts,
        "delivery_outcome": delivery_outcome(counts),
        # Cumulative: DELIVERED excludes recipients who went on to READ.
        "delivered_total": counts.get("DELIVERED", 0) + counts.get("READ", 0),
        "read_total": counts.get("READ", 0),
    }


async def export_broadcast(
    request: Request, broadcast_id: int, session: AsyncSession
) -> Response:
    """Export all recipients as CSV; currently built in memory (~10 MB per 100k recipients)."""
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)
    async with _clickhouse_or_503(broadcast_id):
        rows = []
        while page := await _recipients(
            session, broadcast, limit=_EXPORT_PAGE, after_id=rows[-1]["contact_id"] if rows else 0
        ):
            rows += page

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["phone", "name", "status", "reason", "message_id", "error_code", "error", "updated_at"]
    )
    for row in rows:
        updated_at = row["updated_at"]
        writer.writerow(
            [
                row["phone"],
                row["name"] or "",
                # A send cut off mid-call: Meta may or may not have it.
                "UNKNOWN" if row["status"] == "IN_FLIGHT" else row["status"],
                error_label(row) or "",
                row["message_id"] or "",
                row["error_code"] if row["error_code"] is not None else "",
                row["error"] or "",
                updated_at or "",
            ]
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="broadcast-{broadcast_id}.csv"'
        },
    )


_PAUSABLE = ("QUEUED", "SENDING", "WAITING")
_CANCELLABLE = ("QUEUED", "SENDING", "WAITING", "PAUSED")


async def _set_status(
    request: Request,
    broadcast_id: int,
    session: AsyncSession,
    new_status: str,
    allowed: tuple[str, ...],
) -> dict:
    """Conditionally pause/cancel, then tell the broadcast's workflow; sending stops after the
    current chunk."""
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)

    values = {"status": new_status, "status_reason": None, "updated_at": utcnow()}
    if new_status == "CANCELLED":
        values["completed_at"] = utcnow()
    result = await session.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status.in_(allowed))
        .values(**values)
    )
    await session.commit()
    if not result.rowcount:
        await session.refresh(broadcast)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A {broadcast.status.lower()} broadcast cannot be {new_status.lower()}",
        )
    # The row already shows it; the workflow stops after its current chunk.
    await signal_broadcast(broadcast_id, "pause" if new_status == "PAUSED" else "cancel")
    return {"message": f"Broadcast {new_status.lower()}", "status": new_status}


async def pause_broadcast(request: Request, broadcast_id: int, session: AsyncSession) -> dict:
    return await _set_status(request, broadcast_id, session, "PAUSED", _PAUSABLE)


async def cancel_broadcast(request: Request, broadcast_id: int, session: AsyncSession) -> dict:
    return await _set_status(request, broadcast_id, session, "CANCELLED", _CANCELLABLE)


async def retry_broadcast(
    request: Request,
    broadcast_id: int,
    session: AsyncSession,
    include_unknown: bool = False,
) -> dict:
    """Resume retries and untaken contacts; only include_unknown explicitly permits resending
    uncertain outcomes."""
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)
    _require_sending_configured()

    if broadcast.status == "SENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This broadcast is already sending",
        )
    if broadcast.status == "CANCELLED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A cancelled broadcast cannot be resumed",
        )
    if broadcast.upload_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This broadcast is from before uploads and can't be resumed; create a new one",
        )

    released = 0
    if include_unknown:
        async with _clickhouse_or_503(broadcast_id):
            unknown = await reports.unknown_contacts(broadcast_id, limit=broadcast.total or 1)
        if unknown:
            await session.execute(
                text("UPDATE broadcasts SET retry = retry || CAST(:ids AS jsonb) WHERE id = :id AND status <> 'SENDING'"),
                {"ids": json.dumps(unknown), "id": broadcast_id},
            )
            released = len(unknown)
    await session.refresh(broadcast)

    upload = await session.get(Upload, broadcast.upload_id)
    if upload is None or upload.status != "DONE":
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This broadcast's contact list was cleared after it finished; upload the file again "
            "and create a new broadcast",
        )
    try:
        remaining = len(broadcast.retry) + await audience.count_after(broadcast.upload_id, broadcast.taken_through)
    except audience.RedisError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The contact list store (Redis) is unavailable; try again shortly",
        ) from error
    if not remaining and not broadcast.in_flight:
        await session.rollback()
        return {"message": "Every recipient has already been sent to", "queued": 0}

    broadcast.status, broadcast.status_reason = "QUEUED", None
    broadcast.run_after = utcnow()
    broadcast.updated_at = utcnow()
    session.add(broadcast)
    await session.commit()
    if not await start_broadcast(broadcast_id, resume=True):
        # A paused workflow only wakes on this signal; the minute sweep can't do it.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sending is unavailable right now; press Resume again in a moment",
        )

    message = f"Resuming {remaining} recipients"
    if released:
        message += f", including {released} whose outcome was never recorded"
    return {"message": message, "queued": remaining, "released": released}
