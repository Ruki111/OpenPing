"""Fan one broadcast out to its recipients.

Meta has no bulk send, so this is the loop that makes a broadcast a broadcast:
one Graph call per recipient, bounded concurrency, and a per-recipient result
written back so a partial send is legible afterwards.

Nothing calls this from a request. A RabbitMQ consumer (consumer.py) runs a
broadcast that is due, and
the lease below means a broadcast whose process died mid-send is picked up
again rather than left SENDING forever.
"""

import asyncio
import logging
from datetime import datetime, timedelta

import httpx
from sqlalchemy import and_, exists, or_, text, update
from sqlalchemy.orm import aliased
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse, history
from modules.broadcasts.model import Broadcast, BroadcastRecipient, OptOut
from modules.broadcasts.payload import MissingValue, build_components
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp
from modules.whatsapp import connection as whatsapp_connection
from modules.whatsapp.connection import configuration_error

logger = logging.getLogger(__name__)

# Recipients claimed and committed per pass. Also how far a send runs on
# after Pause or Cancel is pressed, so kept small.
_CHUNK = 50
# A SENDING broadcast whose heartbeat is older than this belongs to a process
# that died. A background task beats every HEARTBEAT however long a chunk
# takes, so the lease only has to outlast a few missed beats — it is how long
# a crashed worker's broadcast waits before another worker takes it over.
LEASE = timedelta(seconds=60)
HEARTBEAT = timedelta(seconds=15)
# ponytail: fixed backoff. Against a 24h messaging cap this retries every two
# minutes for hours — each attempt a few unbilled refusals. Make it
# exponential, with an auto-PAUSE, if that noise starts to matter.
RATE_LIMIT_BACKOFF = timedelta(minutes=2)
# ClickHouse is where every send outcome is recorded, so nothing is sent
# while it is down: a run that finds it unreachable waits this long. Outcomes
# of a chunk already sent are retried for up to CLICKHOUSE_RETRY before the
# broadcast stops. See docs/Messaging/clickhouse-only-messages.md.
CLICKHOUSE_BACKOFF = timedelta(minutes=1)
CLICKHOUSE_RETRY = timedelta(minutes=5)
# A single send is one small POST; the 30s default is for template CRUD.
_SEND_TIMEOUT = httpx.Timeout(15.0)

# Explicit throttles go back to PENDING for retry. Timeouts/5xx may already be
# accepted by Meta, so they stay IN_FLIGHT rather than risk a double bill.
_TRANSIENT_HTTP = {429}
_UNKNOWN_OUTCOME_HTTP = {408, 500, 502, 503, 504}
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


def sender_free(now: datetime):
    """No other broadcast on this one's number is sending under a live lease,
    or holding the number through a rate-limit backoff.

    RabbitMQ's single active consumer already serializes a number, but this is
    the rule itself, in the source of truth: it also holds for a reconnecting
    consumer whose old send is still running, or a job
    that reached the wrong process. NULL numbers (pre-snapshot rows) never
    match, so those are not serialized.
    """
    other = aliased(Broadcast)
    return ~exists().where(
        other.phone_number_id == Broadcast.phone_number_id,
        other.id != Broadcast.id,
        or_(
            and_(other.status == "SENDING", other.updated_at >= now - LEASE),
            # Backing off from a rate limit keeps the number: the limit is the
            # number's, and the throttled broadcast resumes before anything
            # queued behind it starts.
            and_(other.status == "QUEUED", other.sender_hold),
        ),
    )


def _is_transient(error: "whatsapp.MetaApiError") -> bool:
    """Explicit throttling: the only failure safe to retry automatically."""
    return error.code in _TRANSIENT_CODES or error.status_code in _TRANSIENT_HTTP


def _is_unknown_outcome(error: "whatsapp.MetaApiError") -> bool:
    return error.code is None or error.status_code in _UNKNOWN_OUTCOME_HTTP


async def _send_one(
    recipient: BroadcastRecipient,
    *,
    template: Template,
    variables: dict,
    contact: Contact | None,
    marketing: bool,
    phone_number_id: str,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    started: set[int],
) -> bool:
    """Send to one recipient and record the outcome on the row.

    Returns True on a transient failure so the caller stops the fan-out.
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
        # From here Meta may have it; before here, nothing left this process.
        started.add(recipient.id)
        try:
            response = await whatsapp.send_template_message(
                to=recipient.phone,
                name=template.name,
                language=template.language,
                components=components,
                marketing=marketing,
                phone_number_id=phone_number_id,
                client=client,
                timeout=_SEND_TIMEOUT,
            )
        except whatsapp.MetaApiError as error:
            transient = _is_transient(error)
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

    # Read defensively: raising here would discard an already-billed send.
    messages = response.get("messages") if isinstance(response, dict) else None
    message_id = None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        message_id = messages[0].get("id")

    # SENT = accepted by Meta. Delivery and reads are Meta's statuses, kept
    # only in ClickHouse; the send list never moves past this.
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


async def _record(rows: list[dict], *, patience: timedelta = CLICKHOUSE_RETRY) -> bool:
    """Insert into ClickHouse, retrying with backoff for up to `patience`.

    Repeats are harmless: a duplicate event never changes a status.
    """
    deadline = utcnow() + patience
    delay = 1.0
    while True:
        try:
            await clickhouse.insert("message_events", rows)
            return True
        except (httpx.HTTPError, RuntimeError) as error:
            if utcnow() + timedelta(seconds=delay) > deadline:
                logger.error("Send outcomes not recorded in ClickHouse: %s", error)
                return False
            logger.warning("ClickHouse insert failed, retrying in %.0fs: %s", delay, error)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def _attach_early_statuses(recipients: list[BroadcastRecipient]) -> None:
    """Attach Meta statuses that arrived before these wamids were saved.

    The webhook attaches the rest itself; see modules/analytics/history.py.
    Best effort: if this fails, those statuses stay in message_statuses but
    the report shows the recipient as SENT.
    """
    wamids = [r.message_id for r in recipients if r.message_id]
    try:
        await clickhouse.insert("message_events", await history.attach(await history.stored_statuses(wamids)))
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("Early delivery statuses not attached: %s", error)


async def _persist_outcomes(session: AsyncSession, recipients: list[BroadcastRecipient]) -> None:
    """Write the chunk's outcomes to the send list."""
    for recipient in sorted(recipients, key=lambda row: row.id):
        await session.execute(
            update(BroadcastRecipient)
            .where(BroadcastRecipient.id == recipient.id, BroadcastRecipient.status == "IN_FLIGHT")
            .values(
                status=recipient.status, message_id=recipient.message_id,
                error=recipient.error, error_code=recipient.error_code,
                updated_at=recipient.updated_at,
            )
            .execution_options(synchronize_session=False)
        )


async def _heartbeat(broadcast_id: int) -> None:
    """Keep the lease fresh while a broadcast is ours, even mid-chunk."""
    while True:
        await asyncio.sleep(HEARTBEAT.total_seconds())
        try:
            async with AsyncSession(engine) as session:
                await session.execute(
                    update(Broadcast)
                    .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING")
                    .values(updated_at=utcnow())
                )
                await session.commit()
        except Exception:
            # A missed beat is fine; LEASE outlasts several.
            logger.warning("Heartbeat for broadcast %s failed", broadcast_id, exc_info=True)


async def _hand_back(broadcast: Broadcast, chunk: list[BroadcastRecipient], started: set[int]) -> None:
    """On shutdown, record what the interrupted chunk did and requeue now.

    Without this a deploy left the broadcast SENDING until the lease ran
    out, with the whole chunk marked unknown. Now: sends that came back keep
    their result, sends that never started go back to PENDING, and only
    sends cut off mid-request stay IN_FLIGHT, because Meta may have them.
    """
    for recipient in chunk:
        if recipient.status == "IN_FLIGHT" and recipient.id not in started:
            recipient.status = "PENDING"
            recipient.updated_at = utcnow()
    # One quick try: shutdown can't wait. If it fails, the sends that came
    # back are still on the send list; their events are what is lost.
    await _record(history.sender_events(broadcast, chunk), patience=timedelta(0))
    async with AsyncSession(engine, expire_on_commit=False) as session:
        if chunk:
            await _persist_outcomes(session, chunk)
        await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast.id, Broadcast.status == "SENDING")
            .values(status="QUEUED", run_after=utcnow(), updated_at=utcnow())
        )
        await session.commit()
    await _attach_early_statuses(chunk)


async def backfill_sender_numbers(session: AsyncSession) -> None:
    """Give unfinished pre-snapshot broadcasts the connected number.

    Without a number they are not serialized (sender_free never matches
    NULL) and have no queue of their own. Called at startup.
    """
    if not settings.meta_phone_number_id:
        return
    await session.execute(
        update(Broadcast)
        .where(
            Broadcast.phone_number_id.is_(None),
            Broadcast.waba_id == settings.meta_waba_id,
            Broadcast.status.in_(("QUEUED", "SENDING", "PAUSED")),
        )
        .values(phone_number_id=settings.meta_phone_number_id)
    )
    await session.commit()


async def run_broadcast(broadcast_id: int) -> bool:
    """Send every PENDING recipient of a broadcast.

    Idempotent by recipient status, so a re-run after a crash picks up where
    it stopped rather than double-charging for everyone already sent.
    Returns False when the broadcast could not be claimed: not due, held by
    another worker, or its number busy.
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
        # The number's advisory lock makes "is anyone else sending on this
        # number?" and "then I am" one step: without it, two broadcasts on
        # one number could each see the other still QUEUED and both claim.
        # Held until the commit below. hashtext collisions only make two
        # numbers' claims wait on each other for a moment.
        await session.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtext('broadcast-sender:' || phone_number_id)) "
                "FROM broadcasts WHERE id = :id"
            ),
            {"id": broadcast_id},
        )
        now = utcnow()
        claimed = await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, claimable(now), sender_free(now))
            .values(status="SENDING", error=None, sender_hold=False, updated_at=utcnow())
        )
        await session.commit()
        if not claimed.rowcount:
            logger.info("Broadcast %s is not due, already held, or its number is busy", broadcast_id)
            return False

        heartbeat = asyncio.create_task(_heartbeat(broadcast_id))
        try:
            await _run_claimed(session, broadcast_id)
        finally:
            heartbeat.cancel()
        return True


async def _run_claimed(session: AsyncSession, broadcast_id: int) -> None:
    """The send itself, once run_broadcast holds the broadcast."""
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
    config_error = configuration_error()
    if config_error or not settings.meta_sending_configured:
        await _finish(
            session,
            broadcast_id,
            status="FAILED",
            completed_at=utcnow(),
            error=config_error or "WhatsApp sending is not configured. Reconnect, then press Resume.",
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

    # Sent from the number it was queued for, never whichever number is
    # connected now. The connected one is known good; any other must
    # still belong to the WABA, checked once here rather than letting
    # every recipient fail on it.
    phone_number_id = broadcast.phone_number_id or settings.meta_phone_number_id
    if phone_number_id != settings.meta_phone_number_id:
        try:
            await whatsapp_connection.validate_credentials(
                access_token=settings.meta_access_token,
                waba_id=broadcast.waba_id,
                phone_number_id=phone_number_id,
            )
        except whatsapp.MetaApiError as error:
            await _finish(
                session, broadcast_id, status="FAILED", completed_at=utcnow(),
                error=f"Cannot send from number {phone_number_id}: {error.message}",
            )
            return

    # Nothing is sent that ClickHouse can't record. Also creates its tables
    # if the API started while it was down.
    if not await clickhouse.init_clickhouse():
        retry_at = utcnow() + CLICKHOUSE_BACKOFF
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
            error=f"ClickHouse is unavailable; sending resumes automatically at {retry_at:%H:%M} UTC.",
        )
        return

    marketing = broadcast.category == "MARKETING"
    variables = broadcast.variables or {}
    semaphore = asyncio.Semaphore(max(1, settings.broadcast_concurrency))

    rate_limited = False
    # The chunk between its claim and its persist, and which of its sends
    # reached the network, for _hand_back.
    chunk: list[BroadcastRecipient] = []
    started: set[int] = set()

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
                started = set()

                chunk = (
                    await session.exec(
                        select(BroadcastRecipient)
                        .where(BroadcastRecipient.id.in_(claimed_ids))
                        .order_by(BroadcastRecipient.id)
                    )
                ).all()
                # Detached: _persist_outcomes writes conditionally, so an
                # ORM autoflush can't clobber an operator's concurrent change.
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
                            phone_number_id=phone_number_id,
                            client=client,
                            semaphore=semaphore,
                            started=started,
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
                    # A bug, not a rejection: outcome unknown, so IN_FLIGHT
                    # (never PENDING) to avoid billing twice on Resume.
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

                # ClickHouse first: a crash between the two leaves the send
                # list IN_FLIGHT (never resent) with the outcome recorded.
                recorded = await _record(history.sender_events(broadcast, list(chunk)))
                await _persist_outcomes(session, list(chunk))
                await session.commit()
                await _attach_early_statuses(list(chunk))
                chunk = []
                if not recorded:
                    await _finish(
                        session, broadcast_id, status="FAILED", completed_at=utcnow(),
                        error="ClickHouse is unavailable, so send results could not be recorded. "
                        "Press Resume once it is back.",
                    )
                    return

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
    except asyncio.CancelledError:
        # Shutdown, not a failure: hand the broadcast to the next worker
        # now. Shielded so the cleanup itself is not cancelled.
        await asyncio.shield(_hand_back(broadcast, list(chunk), started))
        raise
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
            sender_hold=True,
            error=(
                "Meta rate-limited the send. The recipients still pending "
                f"will be retried automatically at {retry_at:%H:%M} UTC."
            ),
        )
    else:
        await _finish(session, broadcast_id, status="COMPLETED", completed_at=utcnow())
