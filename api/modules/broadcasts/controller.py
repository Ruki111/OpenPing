import logging

from fastapi import BackgroundTasks, HTTPException, Request, status
from sqlalchemy import func, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast, BroadcastRecipient
from modules.broadcasts.payload import (
    MissingValue,
    build_components,
    missing_variables,
    phone_digits,
    required_variables,
    unsupported_reason,
)
from modules.broadcasts.schemas import BroadcastCreate, BroadcastPreview
from modules.broadcasts.sender import run_broadcast
from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.middlewares import current_user_id
from modules.templates.controller import _active_waba_id, _scoped_template, _waba_scope
from modules.templates.model import Template, utcnow

logger = logging.getLogger(__name__)

# Meta will not send an unapproved template, and a broadcast is the wrong
# place to find that out.
_SENDABLE_STATUS = "APPROVED"


def _require_sending_configured() -> None:
    if not settings.meta_sending_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Sending is not configured. Set META_ACCESS_TOKEN, META_WABA_ID "
                "and META_PHONE_NUMBER_ID."
            ),
        )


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


async def _status_counts(session: AsyncSession, broadcast_id: int) -> dict:
    """Counts derived on read rather than kept on the row.

    Delivery webhooks arrive out of order and more than once; a stored counter
    and an at-least-once webhook do not survive each other.
    """
    rows = (
        await session.exec(
            select(BroadcastRecipient.status, func.count())
            .where(BroadcastRecipient.broadcast_id == broadcast_id)
            .group_by(BroadcastRecipient.status)
        )
    ).all()
    return {row[0]: row[1] for row in rows}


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


async def create_broadcast(
    request: Request,
    body: BroadcastCreate,
    session: AsyncSession,
    background_tasks: BackgroundTasks,
) -> dict:
    owner_id = current_user_id(request)
    waba_id = _active_waba_id()
    _require_sending_configured()

    template = await _scoped_template(session, body.template_id, waba_id)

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

    missing = missing_variables(template.components, body.variables)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Fill in every variable first: {', '.join(missing)}",
        )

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

    # Read before the commit below: committing expires every attribute on
    # both rows, and touching template.name afterwards is a lazy load in a
    # context that cannot do IO.
    template_name = template.name

    broadcast = Broadcast(
        owner_id=owner_id,
        waba_id=waba_id,
        name=body.name,
        template_id=template.id,
        template_name=template.name,
        language=template.language,
        category=template.category,
        variables=body.variables,
        status="QUEUED",
        total=len(recipients),
    )
    session.add(broadcast)
    await session.flush()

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

    # Queued only after the rows are committed: a task that started first
    # would find nothing to send.
    background_tasks.add_task(run_broadcast, broadcast.id)
    logger.info(
        "Queued broadcast %s (%s) to %d recipients",
        broadcast.id,
        template_name,
        len(recipients),
    )

    return {
        "message": f"Sending '{template_name}' to {len(recipients)} contacts",
        "broadcast": broadcast.model_dump(),
    }


async def list_broadcasts(
    request: Request, session: AsyncSession, limit: int = 20, offset: int = 0
) -> dict:
    owner_id = current_user_id(request)
    query = select(Broadcast).where(Broadcast.owner_id == owner_id)

    total = (await session.exec(select(func.count()).select_from(query.subquery()))).one()
    rows = (
        await session.exec(query.order_by(Broadcast.id.desc()).offset(offset).limit(limit))
    ).all()

    # One grouped query for the page, not one per row.
    counts: dict[int, dict] = {}
    if rows:
        for broadcast_id, row_status, count in (
            await session.exec(
                select(
                    BroadcastRecipient.broadcast_id,
                    BroadcastRecipient.status,
                    func.count(),
                )
                .where(BroadcastRecipient.broadcast_id.in_([row.id for row in rows]))
                .group_by(BroadcastRecipient.broadcast_id, BroadcastRecipient.status)
            )
        ).all():
            counts.setdefault(broadcast_id, {})[row_status] = count

    return {
        "broadcasts": [
            {**row.model_dump(), "counts": counts.get(row.id, {})} for row in rows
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

    recipients = (
        await session.exec(
            select(BroadcastRecipient)
            .where(BroadcastRecipient.broadcast_id == broadcast_id)
            .order_by(BroadcastRecipient.id)
            .offset(offset)
            .limit(limit)
        )
    ).all()

    return {
        "broadcast": broadcast.model_dump(),
        "counts": await _status_counts(session, broadcast_id),
        "recipients": [row.model_dump() for row in recipients],
    }


async def retry_broadcast(
    request: Request,
    broadcast_id: int,
    session: AsyncSession,
    background_tasks: BackgroundTasks,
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

    The SENDING check below is a friendly early answer, not the guard — a
    background task only starts once the response is flushed, so two retries
    pressed at once would both read QUEUED and both pass it. What actually
    stops a second fan-out is the atomic claim at the top of run_broadcast.
    """
    owner_id = current_user_id(request)
    broadcast = await _owned_broadcast(session, broadcast_id, owner_id)
    _require_sending_configured()

    if broadcast.status == "SENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This broadcast is already sending",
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

    broadcast.status = "QUEUED"
    broadcast.error = None
    broadcast.updated_at = utcnow()
    session.add(broadcast)
    await session.commit()

    background_tasks.add_task(run_broadcast, broadcast_id)
    message = f"Resuming {pending} recipients"
    if released:
        message += f", including {released} whose outcome was never recorded"
    return {"message": message, "queued": pending, "released": released}
