import csv
import io
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import HTTPException, Request, Response, UploadFile, status
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import reports
from modules.broadcasts.model import Broadcast, BroadcastRecipient, OptOut
from modules.broadcasts.payload import (
    MissingValue,
    build_components,
    missing_variables,
    phone_digits,
    required_variables,
    unsupported_reason,
)
from modules.broadcasts.queue import publish_broadcast
from modules.broadcasts.schemas import BroadcastCreate, BroadcastPreview, BroadcastTest
from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.middlewares import current_user_id
from modules.templates.controller import _active_waba_id, _scoped_template, _waba_scope
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp
from modules.whatsapp.connection import configuration_error

logger = logging.getLogger(__name__)

# Meta will not send an unapproved template, and a broadcast is the wrong
# place to find that out.
_SENDABLE_STATUS = "APPROVED"

# What a Meta error code means to the person reading the report. Only codes
# with something actionable to say — anything else shows Meta's own text.
ERROR_LABELS = {
    10: "Meta denied sending for this WhatsApp Business Account — check the token's WABA access and sending-number registration",
    130429: "Meta's throughput limit was hit; retried automatically",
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
    """`recipient` is a row dict, from PostgreSQL or from ClickHouse after close-out."""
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
    """Broadcasts are per-user, unlike templates.

    A template is an asset of the WABA and shared; a broadcast is a record of
    who *this* account messaged, built from their own contact list, so another
    user's broadcast is indistinguishable from one that does not exist.
    """
    broadcast = await session.get(Broadcast, broadcast_id)
    if broadcast is None or broadcast.owner_id != owner_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Broadcast not found"
        )
    return broadcast


async def _dashboard_counts(
    session: AsyncSession, owner_id: int, broadcasts: list[Broadcast]
) -> dict[int, dict]:
    """Recipient counts per broadcast, from ClickHouse's recipient_state.

    Derived on read, never stored: webhooks arrive out of order and more than
    once. ClickHouse lags webhooks by about a second. If it is unreachable,
    open broadcasts fall back to counting their PostgreSQL rows; closed-out
    ones have none left and are absent from the result.
    """
    if not broadcasts:
        return {}
    try:
        found = await reports.counts(owner_id, [b.id for b in broadcasts])
        return {b.id: reports.with_pending(found.get(b.id, {}), b.total) for b in broadcasts}
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse counts unavailable, using PostgreSQL: %s", error)

    counts: dict[int, dict] = {b.id: {} for b in broadcasts if not b.closed_out_at}
    if counts:
        for broadcast_id, row_status, count in (
            await session.exec(
                select(BroadcastRecipient.broadcast_id, BroadcastRecipient.status, func.count())
                .where(BroadcastRecipient.broadcast_id.in_(list(counts)))
                .group_by(BroadcastRecipient.broadcast_id, BroadcastRecipient.status)
            )
        ).all():
            counts[broadcast_id][row_status] = count
    return counts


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


async def list_sendable_templates(request: Request, session: AsyncSession) -> dict:
    """Approved templates that can actually be broadcast, each with the
    variables the form has to collect.

    Derived here so the placeholder rules stay in one place — the builder,
    the sender and this list all read the same stored components.
    """
    rows = (
        await session.exec(
            select(Template).where(
                Template.channel == "whatsapp",
                Template.status == _SENDABLE_STATUS,
                _waba_scope(_active_waba_id()),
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
    owner_id = current_user_id(request)
    template = await _scoped_template(session, body.template_id, _active_waba_id())

    contact = None
    if body.contact_id is not None:
        contact = await session.get(Contact, body.contact_id)
        if contact is None or contact.owner_id != owner_id:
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
    session: AsyncSession, template_id: int, waba_id: str | None, variables: dict
) -> Template:
    """The template, if it can be sent with these variables; 4xx otherwise.

    Shared by the real send and the test send, so a test that passes means
    the broadcast will not be refused for the same reason.
    """
    template = await _scoped_template(session, template_id, waba_id)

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

    missing = missing_variables(template.components, variables)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fill in every variable first: {', '.join(missing)}",
        )
    return template


async def _opted_out(session: AsyncSession, waba_id: str | None, phones) -> set[str]:
    return set(
        (
            await session.exec(
                select(OptOut.phone).where(
                    OptOut.waba_id == waba_id, OptOut.phone.in_(list(phones))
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


async def create_broadcast(
    request: Request, body: BroadcastCreate, session: AsyncSession
) -> dict:
    owner_id = current_user_id(request)
    key = request.headers.get("Idempotency-Key") or None
    if key and len(key) > 200:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is too long")
    if key and (earlier := await _created_by(session, owner_id, key)):
        return earlier
    waba_id = _active_waba_id()
    _require_sending_configured()

    template = await _sendable_template(session, body.template_id, waba_id, body.variables)

    query = select(Contact).where(Contact.owner_id == owner_id)
    if body.audience == "selected":
        query = query.where(Contact.id.in_(body.contact_ids))
    contacts = (await session.exec(query)).all()

    # Deduplicated by number, not by contact row. The same person imported
    # twice is one message: two is a double charge and, to the recipient, spam.
    recipients: dict[str, Contact] = {}
    for contact in contacts:
        digits = phone_digits(contact.phone)
        if digits:
            recipients.setdefault(digits, contact)

    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="None of the selected contacts have a usable phone number",
        )

    # Left out entirely rather than written as SKIPPED: they were never part
    # of this send. The sender re-checks per chunk for later opt-outs.
    opted_out = await _opted_out(session, waba_id, recipients)
    for digits in opted_out:
        del recipients[digits]
    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every selected contact has opted out of broadcasts",
        )

    # Read before the commit below: committing expires every attribute on
    # both rows, and touching template.name afterwards is a lazy load in a
    # context that cannot do IO.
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
        total=len(recipients),
        request_key=key,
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

    session.add_all(
        [
            BroadcastRecipient(
                broadcast_id=broadcast.id,
                contact_id=contact.id,
                name=contact.name,
                phone=digits,
            )
            for digits, contact in recipients.items()
        ]
    )
    await session.commit()
    await session.refresh(broadcast)

    # Nothing is sent from here. A send-now goes straight to RabbitMQ; a
    # scheduled one waits for run_after; the scheduler publishes it then.
    if not body.scheduled_at:
        await publish_broadcast(broadcast.id, broadcast.phone_number_id)
    logger.info(
        "Queued broadcast %s (%s) to %d recipients",
        broadcast.id,
        template_name,
        len(recipients),
    )

    message = (
        f"Scheduled '{template_name}' to {len(recipients)} contacts"
        if body.scheduled_at
        else f"Sending '{template_name}' to {len(recipients)} contacts"
    )
    if opted_out:
        message += f" ({len(opted_out)} skipped: opted out)"
    return {
        "message": message,
        "broadcast": broadcast.model_dump(),
        "skipped": len(opted_out),
    }


async def send_test(request: Request, body: BroadcastTest, session: AsyncSession) -> dict:
    """Send the real message to one contact. No broadcast row, no recipients."""
    owner_id = current_user_id(request)
    waba_id = _active_waba_id()
    _require_sending_configured()
    template = await _sendable_template(session, body.template_id, waba_id, body.variables)

    contact = await session.get(Contact, body.contact_id)
    if contact is None or contact.owner_id != owner_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    to = phone_digits(contact.phone)
    if not to:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This contact has no usable phone number",
        )
    if await _opted_out(session, waba_id, [to]):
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

    try:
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

    counts = await _dashboard_counts(session, owner_id, list(rows))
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

    counts = (await _dashboard_counts(session, owner_id, [broadcast])).get(broadcast_id)
    if counts is None:  # closed out, and ClickHouse is down
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This broadcast's report is temporarily unavailable; try again shortly",
        )
    if broadcast.closed_out_at:
        # Its recipient rows now live only in ClickHouse.
        async with _clickhouse_or_503(broadcast_id):
            recipients = await reports.recipients(owner_id, broadcast_id, limit=limit, offset=offset)
    else:
        recipients = [
            row.model_dump()
            for row in (
                await session.exec(
                    select(BroadcastRecipient)
                    .where(BroadcastRecipient.broadcast_id == broadcast_id)
                    .order_by(BroadcastRecipient.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        ]
    return {
        "broadcast": broadcast.model_dump(),
        "counts": counts,
        "delivery_outcome": delivery_outcome(counts),
        "recipients": [{**row, "error_label": error_label(row)} for row in recipients],
    }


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
    found = await reports.counts(broadcast.owner_id, [broadcast.id])
    return reports.with_pending(found.get(broadcast.id, {}), broadcast.total)


async def broadcast_report(request: Request, broadcast_id: int, session: AsyncSession) -> dict:
    """Recipient counts from ClickHouse's recipient_state, one row per recipient.

    Each recipient counts once, at its highest-ranked event, so duplicate and
    late webhooks can't inflate anything. Keys match GET /broadcasts/{id}.
    Recipients with no event yet (not sent, outcome unknown, or still in the
    relay) count as PENDING.
    """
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
    """Every recipient as CSV, for support and audit.

    ponytail: built in memory — ~10 MB at 100k recipients. Stream it if
    broadcasts grow past that.
    """
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)
    if broadcast.closed_out_at:
        async with _clickhouse_or_503(broadcast_id):
            rows = await reports.recipients(owner_id, broadcast_id, limit=broadcast.total or 1)
    else:
        rows = [
            row.model_dump()
            for row in (
                await session.exec(
                    select(BroadcastRecipient)
                    .where(BroadcastRecipient.broadcast_id == broadcast_id)
                    .order_by(BroadcastRecipient.id)
                )
            ).all()
        ]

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
                # IN_FLIGHT on a broadcast that is not sending is a fan-out
                # that died mid-call: Meta may or may not have the message.
                "UNKNOWN"
                if row["status"] == "IN_FLIGHT" and broadcast.status != "SENDING"
                else row["status"],
                error_label(row) or "",
                row["message_id"] or "",
                row["error_code"] if row["error_code"] is not None else "",
                row["error"] or "",
                updated_at if isinstance(updated_at, str) else updated_at.isoformat(),
            ]
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="broadcast-{broadcast_id}.csv"'
        },
    )


# Which states each operator action may start from.
_PAUSABLE = ("QUEUED", "SENDING")
_CANCELLABLE = ("QUEUED", "SENDING", "PAUSED")


async def _set_status(
    request: Request,
    broadcast_id: int,
    session: AsyncSession,
    new_status: str,
    allowed: tuple[str, ...],
) -> dict:
    """Pause or cancel, as one conditional UPDATE.

    Conditional so it cannot race the worker's own final write: whichever
    lands first wins, and the sender's end-state write only applies while the
    row is still SENDING. A sending broadcast stops after its current chunk.
    """
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)

    values = {"status": new_status, "updated_at": utcnow()}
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
    """Re-queue the recipients a send never reached.

    Only PENDING rows are picked up, so anyone already SENT stays sent rather
    than being charged for again. Genuinely FAILED rows are left alone: a
    frequency cap or an invalid number does not become deliverable by asking
    again.

    `include_unknown` also releases IN_FLIGHT rows — ones claimed by a fan-out
    that died before recording an outcome. Meta may or may not have accepted
    those, and without a wamid there is no way to find out, so re-sending them
    is a decision with a real chance of a duplicate. It is opt-in for exactly
    that reason, and never the default.

    Nothing is sent from here: the broadcast goes back to QUEUED, due now,
    and the worker's atomic claim decides who runs it — so two retries pressed
    at once still produce one fan-out. Also how a rate-limited broadcast is
    pushed to retry immediately instead of waiting out its backoff.
    """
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
    if broadcast.closed_out_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This broadcast has been archived and cannot be resumed",
        )

    released = 0
    if include_unknown:
        result = await session.execute(
            update(BroadcastRecipient)
            .where(
                BroadcastRecipient.broadcast_id == broadcast_id,
                BroadcastRecipient.status == "IN_FLIGHT",
            )
            .values(status="PENDING", updated_at=utcnow())
        )
        released = result.rowcount or 0

    pending = (
        await session.exec(
            select(func.count())
            .select_from(BroadcastRecipient)
            .where(
                BroadcastRecipient.broadcast_id == broadcast_id,
                BroadcastRecipient.status == "PENDING",
            )
        )
    ).one()
    if not pending:
        await session.rollback()
        return {"message": "Every recipient has already been sent to", "queued": 0}

    # Read before the commit expires it. Pre-snapshot rows send from the
    # connected number.
    phone_number_id = broadcast.phone_number_id or settings.meta_phone_number_id
    broadcast.status = "QUEUED"
    broadcast.run_after = utcnow()
    broadcast.error = None
    broadcast.updated_at = utcnow()
    session.add(broadcast)
    await session.commit()
    await publish_broadcast(broadcast_id, phone_number_id)

    message = f"Resuming {pending} recipients"
    if released:
        message += f", including {released} whose outcome was never recorded"
    return {"message": message, "queued": pending, "released": released}
