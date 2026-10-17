"""Fan one broadcast out to its recipients.

Meta has no bulk send, so this is the loop that makes a broadcast a broadcast:
one Graph call per recipient, bounded concurrency, and a per-recipient result
written back so a partial send is legible afterwards.

Nothing calls this from a request. The worker loop (worker.py) picks up any
broadcast that is due, and the lease below means a broadcast whose process
died mid-send is picked up again rather than left SENDING forever.
"""

import asyncio
import logging
from datetime import datetime, timedelta

import httpx
from sqlalchemy import and_, or_, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast, BroadcastRecipient, OptOut
from modules.broadcasts.delivery import record_status
from modules.broadcasts.payload import MissingValue, build_components
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp
from modules.whatsapp.connection import configuration_error

logger = logging.getLogger(__name__)

# Recipients claimed and committed per pass. Also how far a send runs on
# after Pause or Cancel is pressed, so kept small.
_CHUNK = 50
# A SENDING broadcast whose heartbeat is older than this belongs to a process
# that died. It must comfortably exceed one chunk's worst case: 50 recipients
# at concurrency 10 with a 15s timeout is 75s.
LEASE = timedelta(minutes=5)
# ponytail: fixed backoff. Against a 24h messaging cap this retries every two
# minutes for hours — each attempt a few unbilled refusals. Make it
# exponential, with an auto-PAUSE, if that noise starts to matter.
RATE_LIMIT_BACKOFF = timedelta(minutes=2)
# A single send is one small POST; the 30s default is for template CRUD.
_SEND_TIMEOUT = httpx.Timeout(15.0)

# Errors that say "not now" rather than "not ever". These must not become
# FAILED: a rate-limited recipient is perfectly deliverable in a minute, and
# burying it in a terminal state loses it, because Resume only picks up
# PENDING. Other explicit client rejections are terminal; ambiguous responses
# remain unknown rather than becoming automatically retryable.
# A definite throttle can be retried. A timeout or server error is ambiguous:
# Meta may have accepted the POST before the response was lost. Re-queuing it
# would risk a second billable message.
_TRANSIENT_HTTP = {429}
_TRANSIENT_CODES = {
    4,       # application request limit reached
    80007,   # rate limit issues
    130429,  # Cloud API throughput limit
    131056,  # pair rate limit (too many messages to one recipient)
    133016,  # temporary account restriction
}


def claimable(now: datetime):
    """Due to run, or abandoned by a worker that stopped heartbeating."""
    return or_(
        and_(Broadcast.status == "QUEUED", Broadcast.run_after <= now),
        and_(Broadcast.status == "SENDING", Broadcast.updated_at < now - LEASE),
    )


def _is_transient(error: "whatsapp.MetaApiError") -> bool:
    """Worth trying again, as opposed to permanently refused.

    Only explicit throttling is safe to retry automatically. A missing code,
    timeout, or 5xx has an unknown send outcome.
    """
    return error.code in _TRANSIENT_CODES or error.status_code in _TRANSIENT_HTTP


def _is_unknown_outcome(error: "whatsapp.MetaApiError") -> bool:
    return error.code is None or error.status_code in {408, 500, 502, 503, 504}


async def _send_one(
    recipient: BroadcastRecipient,
    *,
    template: Template,
    variables: dict,
    contact: Contact | None,
    marketing: bool,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> bool:
    """Send to one recipient and record the outcome on the row.

    Returns True if the failure was transient, which tells the caller to stop
    the fan-out rather than keep hammering a rate limit.

    Handles provider refusals per recipient. The caller preserves an unknown
    outcome if an unexpected exception escapes, without cancelling siblings.
    """
    try:
        components = build_components(template.components, variables, contact)
    except MissingValue as error:
        # Caught before the call: Meta would refuse it anyway, and this way
        # the row says which variable was empty instead of quoting a Graph
        # error about parameter counts.
        recipient.status = "FAILED"
        recipient.error = str(error)
        recipient.updated_at = utcnow()
        return False
    except Exception:
        # A stored component this cannot read. Nothing has been sent, so
        # FAILED is the honest state — and letting it escape would discard
        # the whole chunk's results, including recipients Meta already
        # accepted, and leave them PENDING for Resume to send again.
        logger.exception(
            "Could not build the payload for recipient %s", recipient.id
        )
        recipient.status = "FAILED"
        recipient.error = "This template could not be filled in for this contact"
        recipient.updated_at = utcnow()
        return False

    async with semaphore:
        try:
            response = await whatsapp.send_template_message(
                to=recipient.phone,
                name=template.name,
                language=template.language,
                components=components,
                marketing=marketing,
                client=client,
                timeout=_SEND_TIMEOUT,
            )
        except whatsapp.MetaApiError as error:
            transient = _is_transient(error)
            # The response to a timed-out or server-failed POST tells us
            # nothing about acceptance. Keep it out of automatic retries.
            recipient.status = (
                "PENDING" if transient else "IN_FLIGHT" if _is_unknown_outcome(error) else "FAILED"
            )
            recipient.error_code = error.code
            recipient.error = (
                f"Send outcome unknown: {error.message}. Check before resending."
                if recipient.status == "IN_FLIGHT" else error.message
            )
            recipient.updated_at = utcnow()
            return transient

    # Read defensively: Meta accepted the message, so this must not raise —
    # an exception here would discard a send that has already been billed for.
    # A missing id is an unknown outcome, never proof of acceptance.
    messages = response.get("messages") if isinstance(response, dict) else None
    message_id = None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        message_id = messages[0].get("id")

    # SENT here means Meta accepted it, not that it reached a handset. Only the
    # delivery webhook moves a row past this, keyed by the wamid above.
    recipient.message_id = str(message_id) if message_id else None
    recipient.status = "SENT" if message_id else "IN_FLIGHT"
    recipient.error = None if message_id else "Meta returned no message ID; send outcome unknown. Check before resending."
    recipient.error_code = None
    recipient.updated_at = utcnow()
    return False


async def _skip_opted_out(
    session: AsyncSession, broadcast: Broadcast, recipients: list[BroadcastRecipient]
) -> list[BroadcastRecipient]:
    """Mark recipients who opted out since the broadcast was created.

    Checked per chunk rather than only at create: a scheduled broadcast can
    sit for days, and a STOP that arrives in that time still has to count.
    """
    opted_out = set(
        (
            await session.exec(
                select(OptOut.phone).where(
                    OptOut.waba_id == broadcast.waba_id,
                    OptOut.phone.in_([r.phone for r in recipients]),
                )
            )
        ).all()
    )
    for recipient in recipients:
        if recipient.phone in opted_out:
            recipient.status = "SKIPPED"
            recipient.error = "Opted out of broadcasts"
            recipient.updated_at = utcnow()
    return [r for r in recipients if r.phone not in opted_out]


async def _finish(session: AsyncSession, broadcast_id: int, **values) -> None:
    """Write the end state — but only if we still hold the broadcast.

    Conditional on SENDING so an operator's Pause or Cancel, pressed while the
    last chunk was in flight, is not overwritten with COMPLETED.
    """
    await session.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING")
        .values(updated_at=utcnow(), **values)
    )
    await session.commit()


async def _persist_outcomes(
    session: AsyncSession, recipients: list[BroadcastRecipient], waba_id: str
) -> None:
    # Match the webhook's lock order across batches to avoid deadlocks when
    # several callbacks and one sender transaction touch the same messages.
    for recipient in sorted(recipients, key=lambda row: (row.message_id or "", row.id)):
        values = {
            "status": recipient.status, "message_id": recipient.message_id,
            "error": recipient.error, "error_code": recipient.error_code,
            "updated_at": recipient.updated_at,
        }
        if recipient.status == "SENT" and recipient.message_id:
            receipt = await record_status(
                session, message_id=recipient.message_id, waba_id=waba_id, status="SENT",
            )
            if receipt is None:
                raise ValueError("Provider message ID belongs to a different WABA")
            values.update(status=receipt["status"], error=receipt["error"], error_code=receipt["error_code"])
        await session.execute(
            update(BroadcastRecipient)
            .where(BroadcastRecipient.id == recipient.id, BroadcastRecipient.status == "IN_FLIGHT")
            .values(**values)
            .execution_options(synchronize_session=False)
        )


async def run_broadcast(broadcast_id: int) -> None:
    """Send every PENDING recipient of a broadcast.

    Idempotent by recipient status, so a re-run after a crash picks up where
    it stopped rather than double-charging for everyone already sent.
    """
    # expire_on_commit=False because this function commits once per chunk and
    # keeps using the same Broadcast and Template rows afterwards. With the
    # default, every commit expires them and the next attribute read is a lazy
    # load — which raises MissingGreenlet on asyncpg rather than reloading.
    async with AsyncSession(engine, expire_on_commit=False) as session:
        # Claim the broadcast before doing anything else, as one conditional
        # UPDATE: two workers polling at once, or a reclaim racing a slow
        # heartbeat, both resolve here. Losing this race is normal, not an
        # error.
        claimed = await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, claimable(utcnow()))
            .values(status="SENDING", error=None, updated_at=utcnow())
        )
        await session.commit()
        if not claimed.rowcount:
            logger.info("Broadcast %s is not due or already held", broadcast_id)
            return

        broadcast = await session.get(Broadcast, broadcast_id)
        template = await session.get(Template, broadcast.template_id)
        # Checked when the send starts, not only at create: a scheduled
        # broadcast can outlive its template's approval or the connection.
        if template is None or template.status != "APPROVED":
            await _finish(
                session,
                broadcast_id,
                status="FAILED",
                completed_at=utcnow(),
                error=(
                    "The template was deleted before the broadcast started"
                    if template is None
                    else f"The template is {template.status.lower()} at Meta, so nothing was sent"
                ),
            )
            return
        if configuration_error() or not settings.meta_sending_configured:
            await _finish(
                session,
                broadcast_id,
                status="FAILED",
                completed_at=utcnow(),
                error=configuration_error() or "WhatsApp sending is not configured. Reconnect, then press Resume.",
            )
            return

        if broadcast.waba_id != settings.meta_waba_id or (
            template.waba_id is not None and template.waba_id != broadcast.waba_id
        ):
            await _finish(
                session, broadcast_id, status="FAILED", completed_at=utcnow(),
                error="The active WhatsApp Business Account changed. Reconnect the original account before resuming this broadcast.",
            )
            return

        marketing = broadcast.category == "MARKETING"
        variables = broadcast.variables or {}
        semaphore = asyncio.Semaphore(max(1, settings.broadcast_concurrency))

        rate_limited = False

        try:
            async with httpx.AsyncClient(timeout=_SEND_TIMEOUT) as client:
                while True:
                    # Claim the chunk before sending it, as one committed
                    # UPDATE. This is what closes the crash window: a process
                    # that dies mid-chunk leaves these rows IN_FLIGHT, not
                    # PENDING, so Resume cannot re-send someone Meta may
                    # already have accepted and billed for. SKIP LOCKED means
                    # two workers can share one broadcast without overlapping.
                    claimable_rows = (
                        select(BroadcastRecipient.id)
                        .where(
                            BroadcastRecipient.broadcast_id == broadcast_id,
                            BroadcastRecipient.status == "PENDING",
                        )
                        .order_by(BroadcastRecipient.id)
                        .limit(_CHUNK)
                        .with_for_update(skip_locked=True)
                    )
                    claimed = await session.execute(
                        update(BroadcastRecipient)
                        .where(BroadcastRecipient.id.in_(claimable_rows))
                        .values(status="IN_FLIGHT", updated_at=utcnow())
                        .returning(BroadcastRecipient.id)
                    )
                    claimed_ids = [row[0] for row in claimed]
                    await session.commit()
                    if not claimed_ids:
                        break

                    chunk = (
                        await session.exec(
                            select(BroadcastRecipient)
                            .where(BroadcastRecipient.id.in_(claimed_ids))
                            .order_by(BroadcastRecipient.id)
                        )
                    ).all()
                    # Results are applied conditionally below, after locking
                    # each message receipt. An automatic ORM flush of stale
                    # objects must not overwrite a concurrent delivery event.
                    for recipient in chunk:
                        session.expunge(recipient)
                    pending = await _skip_opted_out(session, broadcast, list(chunk))

                    # One query for the chunk's contacts rather than one per
                    # recipient: the mapping usually reads contact.name, and
                    # N+1 here would be N+1 round trips per broadcast.
                    contact_ids = [r.contact_id for r in pending if r.contact_id]
                    contacts = {}
                    if contact_ids:
                        contacts = {
                            contact.id: contact
                            for contact in (
                                await session.exec(
                                    select(Contact).where(Contact.id.in_(contact_ids))
                                )
                            ).all()
                        }

                    # return_exceptions=True so one unexpected error cannot
                    # cancel the chunk: without it, gather propagates at once,
                    # the results of every sibling send are thrown away, and
                    # recipients Meta already accepted stay PENDING for Resume
                    # to send a second time.
                    outcomes = await asyncio.gather(
                        *(
                            _send_one(
                                recipient,
                                template=template,
                                variables=variables,
                                contact=contacts.get(recipient.contact_id),
                                marketing=marketing,
                                client=client,
                                semaphore=semaphore,
                            )
                            for recipient in pending
                        ),
                        return_exceptions=True,
                    )

                    for recipient, outcome in zip(pending, outcomes):
                        if outcome is True:
                            rate_limited = True
                            continue
                        if not isinstance(outcome, BaseException):
                            continue
                        # _send_one is written not to raise, so this is a bug
                        # rather than a rejection — and the recipient's real
                        # state is unknown. IN_FLIGHT rather than PENDING on
                        # purpose: Resume must not risk billing for a message
                        # Meta may already have accepted.
                        logger.error(
                            "Unexpected error sending to recipient %s: %r",
                            recipient.id,
                            outcome,
                        )
                        recipient.status = "IN_FLIGHT"
                        recipient.error = (
                            "The send failed unexpectedly; check before resending"
                        )
                        recipient.updated_at = utcnow()

                    await _persist_outcomes(session, list(chunk), broadcast.waba_id)
                    await session.commit()

                    if rate_limited:
                        # Every transient failure went back to PENDING, so
                        # carrying on would re-claim the same rows and spin
                        # against the limit. Stop; the worker comes back once
                        # the backoff has passed.
                        logger.warning(
                            "Broadcast %s backing off: Meta rate-limited the send",
                            broadcast_id,
                        )
                        break

                    # Heartbeat and stop-check in one statement: it only
                    # matches while the broadcast is still ours to send, so a
                    # Pause or Cancel pressed meanwhile ends the loop here.
                    still_ours = await session.execute(
                        update(Broadcast)
                        .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING")
                        .values(updated_at=utcnow())
                    )
                    await session.commit()
                    if not still_ours.rowcount:
                        logger.info("Broadcast %s stopped by an operator", broadcast_id)
                        return
        except Exception:
            logger.exception("Broadcast %s failed mid-send", broadcast_id)
            await session.rollback()
            await _finish(
                session,
                broadcast_id,
                status="FAILED",
                completed_at=utcnow(),
                error=(
                    "The send stopped part way through. Recipients still "
                    "marked pending were not messaged — press Resume to continue."
                ),
            )
            return

        if rate_limited:
            retry_at = utcnow() + RATE_LIMIT_BACKOFF
            await _finish(
                session,
                broadcast_id,
                status="QUEUED",
                run_after=retry_at,
                error=(
                    "Meta rate-limited the send. The recipients still pending "
                    f"will be retried automatically at {retry_at:%H:%M} UTC."
                ),
            )
        else:
            await _finish(session, broadcast_id, status="COMPLETED", completed_at=utcnow())
