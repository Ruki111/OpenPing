"""Send an upload with bounded concurrency and ClickHouse outcomes. BroadcastWorkflow decides when
each step runs; compare-and-set progress makes a retried step safe."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse, reports
from modules.analytics.model import RANKS
from modules.broadcasts import allowance, pacing
from modules.broadcasts.model import Broadcast, OptOut, blocks
from modules.broadcasts.payload import MissingValue, build_components, phone_digits, render_text
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox.model import Conversation
from modules.templates.model import Template, utcnow
from modules.uploads import audience
from modules.whatsapp import client as whatsapp
from modules.whatsapp import connection as whatsapp_connection
from modules.whatsapp.connection import configuration_error

logger = logging.getLogger(__name__)

# Chunk size balances bookkeeping against pause latency and the number of UNKNOWN outcomes a crash
# can leave.
_CHUNK = settings.broadcast_chunk_size
# Retry recording outcomes already sent for up to this long before the step fails.
CLICKHOUSE_RETRY = timedelta(minutes=5)
# A reminder broadcast starts this long after its parent completes, so everyone has had at least
# this long to reply.
REMINDER_DELAY = timedelta(hours=24)
# A single send is one small POST; the 30s default is for template CRUD.
_SEND_TIMEOUT = httpx.Timeout(15.0)

# Why a marketing broadcast skips someone who stopped marketing messages in WhatsApp.
_STOPPED_MARKETING = "Stopped marketing messages from you in WhatsApp"

# Explicit throttles are retried. Timeouts/5xx may already be accepted by
# Meta, so they are UNKNOWN rather than risk a double bill.
_TRANSIENT_HTTP = {429}
_UNKNOWN_OUTCOME_HTTP = {408, 500, 502, 503, 504}
_TRANSIENT_CODES = {
    4,       # application request limit reached
    80007,   # rate limit issues
    130429,  # Cloud API throughput limit
    131056,  # pair rate limit (too many messages to one recipient)
    131057,  # the number is being upgraded to higher throughput (up to a minute)
    133016,  # temporary account restriction
}
# Account/template errors pause the broadcast; unsent contacts can retry on Resume.
_ACCOUNT_CODES = {
    10,      # permission denied
    190,     # access token expired or invalid
    368,     # temporarily blocked for policy violations
    131031,  # business account locked
    131042,  # payment problem
    132001,  # template doesn't exist in this language, or isn't approved
    132015,  # template paused for low quality
    132016,  # template disabled for low quality
}


@dataclass
class _Target:
    """One contact of the upload, with what the file said about them."""

    contact: Contact
    fields: dict
    phone: str
    # Set by _send_one: the message_events row, or a reason to retry.
    row: dict | None = None
    retry: str | None = None  # "throttled" or "account"
    error: str | None = None


@dataclass
class _Run:
    broadcast: Broadcast
    template: Template
    phone_number_id: str
    client: httpx.AsyncClient
    semaphore: asyncio.Semaphore
    limiter: pacing.RateLimiter
    # Contacts whose request reached the network: Meta may have them.
    started: set[int] = field(default_factory=set)


def _marketing(run: _Run) -> bool:
    """Marketing opt-outs apply if the broadcast was created as marketing, or Meta has since
    recategorized its template as marketing."""
    return "MARKETING" in (run.broadcast.category, run.template.category)


def _is_transient(error: "whatsapp.MetaApiError") -> bool:
    """Explicit throttling: the only failure safe to retry automatically."""
    return error.code in _TRANSIENT_CODES or error.status_code in _TRANSIENT_HTTP


def _is_unknown_outcome(error: "whatsapp.MetaApiError") -> bool:
    return error.code is None or error.status_code in _UNKNOWN_OUTCOME_HTTP


def _event(broadcast: Broadcast, contact_id: int, status: str, *, message_id=None,
           error_code=None, error=None, text=None) -> dict:
    """A message_events row for something the sender did."""
    now = utcnow()
    return {
        "broadcast_id": broadcast.id, "contact_id": contact_id, "message_id": message_id,
        "status": status, "status_rank": RANKS.get(status, 0), "source": "api",
        "phone_number_id": broadcast.phone_number_id or "",
        "event_ts": now, "received_ts": now,
        "error_code": error_code, "error": error, "pricing_category": None, "text": text,
    }


async def _send_one(run: _Run, target: _Target) -> None:
    """Send to one contact; set target.row, or target.retry if Meta refused
    it without sending."""
    broadcast, contact_id = run.broadcast, target.contact.id
    try:
        components = build_components(run.template.components, broadcast.variables or {}, target.contact, target.fields)
    except MissingValue as error:
        # Caught before the call: Meta would refuse it anyway, and this way
        # the row says which variable was empty.
        target.row = _event(broadcast, contact_id, "FAILED", error=str(error))
        return
    except Exception:
        # A stored component this cannot read. Nothing has been sent.
        logger.exception("Could not build the payload for contact %s", contact_id)
        target.row = _event(broadcast, contact_id, "FAILED",
                            error="This template could not be filled in for this contact")
        return
    try:
        text = render_text(run.template.components, components)
    except Exception:
        # Only for the inbox's view of the thread; never worth blocking a send.
        logger.exception("Could not render the sent text for contact %s", contact_id)
        text = None

    async with run.semaphore:
        await run.limiter.acquire()
        async with AsyncSession(engine) as check_session:
            suppressed = (await check_session.exec(select(OptOut.suppressed).where(OptOut.waba_id == broadcast.waba_id, OptOut.phone == target.phone,
                blocks(_marketing(run))))).first()
            if suppressed is not None:
                target.row = _event(broadcast, contact_id, "SKIPPED", error="Opted out before dispatch" if suppressed else _STOPPED_MARKETING)
                return
        # From here Meta may have it; before here, nothing left this process.
        run.started.add(contact_id)
        try:
            response = await whatsapp.send_template_message(
                to=target.phone,
                name=run.template.name,
                language=run.template.language,
                components=components,
                marketing=broadcast.category == "MARKETING",
                phone_number_id=run.phone_number_id,
                client=run.client,
                timeout=_SEND_TIMEOUT,
                callback_data=f"{broadcast.id}:{contact_id}",
            )
        except whatsapp.MetaApiError as error:
            if _is_transient(error):
                target.retry, target.error = "throttled", error.message
            elif error.code in _ACCOUNT_CODES:
                target.retry, target.error = "account", error.message
            elif _is_unknown_outcome(error):
                target.row = _event(broadcast, contact_id, "UNKNOWN", error_code=error.code, text=text,
                                    error=f"Send outcome unknown: {error.message}. Check before resending.")
            else:
                target.row = _event(broadcast, contact_id, "FAILED", error_code=error.code, error=error.message)
            return

    # Read defensively: raising here would discard an already-billed send.
    messages = response.get("messages") if isinstance(response, dict) else None
    message_id = None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        message_id = messages[0].get("id")
    target.row = (
        _event(broadcast, contact_id, "ACCEPTED", message_id=str(message_id), text=text)
        if message_id
        else _event(broadcast, contact_id, "UNKNOWN", text=text,
                    error="Meta returned no message ID; send outcome unknown. Check before resending.")
    )


async def _queue_reminder(session: AsyncSession, parent_id: int) -> None:
    """Queue the parent's reminder as its own broadcast, REMINDER_DELAY from now, to the same
    upload. Its sender skips whoever replied or never got the first message."""
    parent = (await session.exec(
        select(Broadcast).where(Broadcast.id == parent_id).execution_options(populate_existing=True))).one()
    if parent.reminder_template_id is None:
        return
    # Re-sending UNKNOWN contacts completes the parent again. Keep one reminder, but push it back if
    # it hasn't started, so the newly sent also get their full REMINDER_DELAY to reply.
    if (await session.exec(select(Broadcast.id).where(Broadcast.reminder_of == parent_id))).first():
        await session.execute(
            update(Broadcast)
            .where(Broadcast.reminder_of == parent_id, Broadcast.status == "QUEUED",
                   Broadcast.taken_through == 0, Broadcast.retry == [])
            .values(run_after=utcnow() + REMINDER_DELAY, updated_at=utcnow())
        )
        return
    template = await session.get(Template, parent.reminder_template_id)
    if template is None:
        logger.warning("Broadcast %s: its reminder template was deleted; no reminder sent", parent_id)
        return
    session.add(Broadcast(
        owner_id=parent.owner_id,
        waba_id=parent.waba_id,
        phone_number_id=parent.phone_number_id,
        name=f"{parent.name} (reminder)",
        template_id=template.id,
        template_name=template.name,
        language=template.language,
        category=template.category,
        upload_id=parent.upload_id,
        variables=parent.reminder_variables or {},
        run_after=utcnow() + REMINDER_DELAY,
        on_limit=parent.on_limit,
        total=parent.total,
        reminder_of=parent_id,
    ))


def reminder_skip(first: dict | None, replied_at: datetime | None) -> str | None:
    """Why a reminder isn't sent to a contact, given their parent-broadcast state and their last
    inbound message; None sends it."""
    if first is None or first["status"] not in ("SENT", "DELIVERED", "READ"):
        return "Not sent: the first message didn't reach them"
    sent_at = datetime.fromisoformat(first["sent_at"]).replace(tzinfo=timezone.utc)
    if replied_at is not None and replied_at >= sent_at:
        return "Not sent: they replied to the first message"
    return None


async def _skip_answered(session: AsyncSession, broadcast: Broadcast, targets: list["_Target"]) -> None:
    """For a reminder broadcast, mark SKIPPED whoever replied to the parent or never got it.
    Raises if ClickHouse is unavailable."""
    open_targets = [t for t in targets if t.row is None]
    if not open_targets:
        return
    first = await reports.states(broadcast.reminder_of, [t.contact.id for t in open_targets])
    replied = dict((await session.exec(
        select(Conversation.phone, Conversation.last_inbound_at).where(
            Conversation.waba_id == broadcast.waba_id,
            Conversation.phone_number_id == broadcast.phone_number_id,
            Conversation.phone.in_([t.phone for t in open_targets]),
        )
    )).all())
    for target in open_targets:
        if why := reminder_skip(first.get(target.contact.id), replied.get(target.phone)):
            target.row = _event(broadcast, target.contact.id, "SKIPPED", error=why)


async def _record(rows: list[dict], *, patience: timedelta | None = None) -> bool:
    """Idempotently insert events with backoff up to patience (defaults to CLICKHOUSE_RETRY at
    call time)."""
    deadline = utcnow() + (CLICKHOUSE_RETRY if patience is None else patience)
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


async def _cas(session: AsyncSession, sql: str, **params) -> bool:
    """One compare-and-set on the broadcast row. False if it didn't match."""
    params = {k: json.dumps(v) if isinstance(v, list) else v for k, v in params.items()}
    result = await session.execute(text(sql), params)
    await session.commit()
    return bool(result.rowcount)


_TAKE_NEXT = """
    UPDATE broadcasts SET taken_through = :new, in_flight = CAST(:ids AS jsonb), updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND taken_through = :old AND in_flight = '[]'::jsonb
"""
_TAKE_RETRY = """
    UPDATE broadcasts SET retry = '[]'::jsonb, in_flight = CAST(:ids AS jsonb), updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND retry = CAST(:ids AS jsonb) AND in_flight = '[]'::jsonb
"""
# Recorded: the contacts leave in_flight; those Meta refused without sending
# join retry.
_RECORDED = """
    UPDATE broadcasts SET in_flight = '[]'::jsonb, retry = retry || CAST(:again AS jsonb), updated_at = now()
    WHERE id = :id AND in_flight = CAST(:ids AS jsonb)
"""


async def _load(session: AsyncSession, upload_id: int, *, after: int = 0, ids: list[int] | None = None, limit: int = _CHUNK):
    """Load the next limit contacts after after, or exact ids, joining Redis upload fields with
    PostgreSQL contacts."""
    if ids is None:
        ids = await audience.page(upload_id, after=after, limit=limit)
    values = await audience.fields(upload_id, ids)
    if not ids:
        return []
    contacts = (await session.exec(select(Contact).where(Contact.id.in_(ids)).order_by(Contact.id))).all()
    return [_Target(contact=c, fields=values.get(c.id, {}), phone=phone_digits(c.phone)) for c in contacts]


# While a chunk sends, its results go to ClickHouse in batches of this many as
# they come back, so a crash leaves UNKNOWN only what wasn't recorded yet.
_FLUSH = 100


async def _send_and_record(run: _Run, targets: list[_Target]) -> bool:
    """Send unrecorded targets and retry failed event batches through CLICKHOUSE_RETRY; False if
    recording fails."""
    broadcast = run.broadcast
    unrecorded = [t.row for t in targets if t.row]  # opted out, no number

    async def one(target: _Target) -> _Target:
        try:
            await _send_one(run, target)
        except Exception as error:
            # A bug, not a rejection: outcome unknown, so never resent.
            logger.error("Unexpected error sending to contact %s: %r", target.contact.id, error)
            target.row = _event(broadcast, target.contact.id, "UNKNOWN",
                                error="The send failed unexpectedly; check before resending")
        return target

    tasks = [asyncio.ensure_future(one(t)) for t in targets if t.row is None]
    try:
        for finished in asyncio.as_completed(tasks):
            target = await finished
            if target.row:
                unrecorded.append(target.row)
            if len(unrecorded) >= _FLUSH and await _record(unrecorded, patience=timedelta(0)):
                unrecorded = []
    finally:
        # Shutdown cancels this; sends not yet answered are cancelled too, and
        # _hand_back records them as cut off.
        for task in tasks:
            task.cancel()
    return await _record(unrecorded)


_SKIP_RETRY = """
    UPDATE broadcasts SET retry = '[]'::jsonb, updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND retry = CAST(:ids AS jsonb) AND in_flight = '[]'::jsonb
"""
_SKIP_NEXT = """
    UPDATE broadcasts SET taken_through = :new, updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND taken_through = :old AND in_flight = '[]'::jsonb
"""


async def _skip_rest(session: AsyncSession, broadcast: Broadcast) -> bool:
    """Record everyone not yet sent as SKIPPED: over Meta's daily limit. False if ClickHouse
    fails; stops quietly if the broadcast was paused or cancelled."""
    def skipped(ids: list[int]) -> list[dict]:
        return [_event(broadcast, i, "SKIPPED", error="Not sent: over Meta's daily messaging limit") for i in ids]

    if ids := list(broadcast.retry):
        if not await _record(skipped(ids)):
            return False
        if not await _cas(session, _SKIP_RETRY, id=broadcast.id, ids=ids):
            return True
    while ids := await audience.page(broadcast.upload_id, after=broadcast.taken_through, limit=_CHUNK):
        if not await _record(skipped(ids)):
            return False
        if not await _cas(session, _SKIP_NEXT, id=broadcast.id, old=broadcast.taken_through, new=ids[-1]):
            return True
        broadcast.taken_through = ids[-1]
    return True


async def _recover(session: AsyncSession, broadcast: Broadcast) -> bool:
    """Recover in-flight contacts without events as UNKNOWN; later provider receipts outrank it.
    False if ClickHouse fails."""
    ids = list(broadcast.in_flight)
    try:
        recorded = await reports.states(broadcast.id, ids)
    except (httpx.HTTPError, RuntimeError) as error:
        logger.error("Broadcast %s: could not read in-flight contacts: %s", broadcast.id, error)
        return False
    rows = [
        _event(broadcast, contact_id, "UNKNOWN",
               error="The send was interrupted; Meta may or may not have this message. Check before resending.")
        for contact_id in ids if contact_id not in recorded
    ]
    if not await _record(rows):
        return False
    await _cas(session, _RECORDED, id=broadcast.id, ids=ids, again=[])
    logger.warning("Broadcast %s: recovered %d in-flight contacts, %d UNKNOWN", broadcast.id, len(ids), len(rows))
    return True


async def _hand_back(broadcast: Broadcast, targets: list[_Target], ids: list[int], started: set[int]) -> None:
    """A chunk cut off by shutdown: keep known results, retry unstarted sends, and mark interrupted
    requests UNKNOWN. The step is retried on the next worker."""
    rows, again = [], []
    for target in targets:
        if target.row:
            rows.append(target.row)
        elif target.retry or target.contact.id not in started:
            again.append(target.contact.id)
        else:
            rows.append(_event(broadcast, target.contact.id, "UNKNOWN",
                               error="The send was interrupted; Meta may or may not have this message."))
    async with AsyncSession(engine) as session:
        # One quick try: shutdown can't wait. If it fails, in_flight stays set
        # and the next attempt recovers the chunk as a crash.
        if ids and await _record(rows, patience=timedelta(0)):
            await _cas(session, _RECORDED, id=broadcast.id, ids=ids, again=again)


# The steps BroadcastWorkflow runs as activities (modules/temporal/activities/broadcast.py).

_TERMINAL = ("COMPLETED", "FAILED", "CANCELLED")


async def _load_connection(session: AsyncSession) -> None:
    """The worker is a separate process: read the current WhatsApp connection on every step."""
    from modules.whatsapp.connection import get_connection, load_into_settings, uses_environment
    if await get_connection(session) is not None or uses_environment() or settings.app_env == "production":
        await load_into_settings(session)


async def due_in(broadcast_id: int) -> float:
    """Seconds until the broadcast may start (its schedule, or a reminder's delay); 0 if due."""
    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
    return max(0.0, (broadcast.run_after - utcnow()).total_seconds()) if broadcast else 0.0


async def prepare(broadcast_id: int) -> str | None:
    """Why the broadcast can't send, or None. Checked on every (re)start, not only at create: a
    scheduled broadcast can outlive its template's approval or the connection. Raises while
    ClickHouse or Redis is down, so Temporal retries."""
    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
        if broadcast is None:
            return "The broadcast was deleted"
        template = await session.get(Template, broadcast.template_id)
        if broadcast.upload_id is None:
            return "This broadcast is from before uploads and can't be resumed; create a new one."
        await _load_connection(session)
    if template is None:
        return "The template was deleted before the broadcast started"
    if template.status != "APPROVED":
        return f"The template is {template.status.lower()} at Meta, so nothing was sent"
    if config_error := configuration_error():
        return config_error
    if not settings.meta_sending_configured:
        return "WhatsApp sending is not configured. Reconnect, then press Resume."
    if broadcast.waba_id != settings.meta_waba_id or (
        template.waba_id is not None and template.waba_id != broadcast.waba_id
    ):
        return "The active WhatsApp Business Account changed. Reconnect the original account before resuming this broadcast."
    # Verify a snapshotted number still belongs to the WABA if it isn't the connected one.
    phone_number_id = broadcast.phone_number_id or settings.meta_phone_number_id
    if phone_number_id != settings.meta_phone_number_id:
        try:
            await whatsapp_connection.validate_credentials(
                access_token=settings.meta_access_token, waba_id=broadcast.waba_id, phone_number_id=phone_number_id,
            )
        except whatsapp.MetaApiError as error:
            return f"Cannot send from number {phone_number_id}: {error.message}"
    # Nothing is sent that ClickHouse can't record. Also creates its tables if it was down.
    if not await clickhouse.init_clickhouse():
        raise RuntimeError("ClickHouse is unavailable")
    # A missing DONE audience is data loss, never an empty successful send.
    if not await audience.exists(broadcast.upload_id):
        return ("This broadcast's contact list is missing (cleared, or lost from Redis). "
                "Upload the file again and create a new broadcast.")
    return None


async def check_allowance(broadcast_id: int) -> tuple[str, int | None]:
    """("ok", budget) to send, budget None meaning no cap; ("wait", None) until today's allowance
    has room; ("over", None) if the broadcast exceeds Meta's full daily limit."""
    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
        await _load_connection(session)
    number = broadcast.phone_number_id or settings.meta_phone_number_id
    remaining = len(broadcast.retry) + await audience.count_after(broadcast.upload_id, broadcast.taken_through)
    room = await allowance.check(number, remaining)
    # ponytail: checked per (re)start; broadcasts on other numbers of the WABA can overshoot it
    # in between. Recheck every N chunks if Meta starts refusing.
    if room.status in ("over", "wait") and broadcast.on_limit == "skip":
        logger.info("Broadcast %s: %s Sending to %d, skipping the rest.", broadcast_id, room.message, room.available)
        return "ok", room.available
    if room.status in ("over", "wait"):
        logger.warning("Broadcast %s: %s", broadcast_id, room.message)
        return room.status, None
    if room.status == "unknown":
        logger.warning("Broadcast %s: %s Sending anyway.", broadcast_id, room.message)
    return "ok", None


async def send_chunk(broadcast_id: int, budget: int | None) -> tuple[str, int]:
    """Send the next chunk under the number's sender turn. Returns (outcome, counted): outcome is
    "more", "done", "busy" (the number is held), "throttled", "account", or "paused"/"cancelled"
    when the row says an operator stopped it; counted is what Meta may
    count against the daily limit. Raises if ClickHouse or Redis fails, so Temporal retries; the
    retry recovers whatever this attempt left in flight."""
    from modules.inbox.coordinator import sender_turn
    from modules.inbox.sender import drain
    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
    number = broadcast.phone_number_id or settings.meta_phone_number_id
    async with sender_turn(number) as held:
        if not held:
            return "busy", 0
        # Waiting inbox replies go before each chunk, but can never stall it.
        try:
            await drain(number)
        except Exception:
            logger.exception("Inbox replies before broadcast %s failed; they stay waiting", broadcast_id)
        # Retain loaded rows across per-step commits; expired attributes would trigger async lazy
        # loads and MissingGreenlet.
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await _load_connection(session)
            return await _send_chunk(session, broadcast_id, number, budget)


async def _send_chunk(session: AsyncSession, broadcast_id: int, number: str, budget: int | None) -> tuple[str, int]:
    broadcast = await session.get(Broadcast, broadcast_id)
    if broadcast.in_flight:
        # A previous attempt died mid-chunk: whatever it didn't record becomes UNKNOWN, never resent.
        if not await _recover(session, broadcast):
            raise RuntimeError("ClickHouse is unavailable, so an interrupted send couldn't be checked")
        await session.refresh(broadcast)
    if budget is not None and budget <= 0:
        if not await _skip_rest(session, broadcast):
            raise RuntimeError("ClickHouse is unavailable, so skipped contacts could not be recorded")
        if stopped := await _stopped(session, broadcast):
            return stopped, 0
        logger.info("Broadcast %s: Meta's daily limit was reached; the remaining contacts were skipped", broadcast_id)
        return "done", 0

    template = await session.get(Template, broadcast.template_id)
    speed = await pacing.pace(number)
    run = _Run(
        broadcast=broadcast, template=template, phone_number_id=number, client=None,
        semaphore=asyncio.Semaphore(speed.concurrency), limiter=speed.limiter,
    )
    # Take the contacts before sending them. Retries first: they were due before anyone after
    # taken_through.
    # ponytail: retries are taken whole, so they can overshoot a budget; they only exist after a
    # throttle, and the next check counts them.
    if broadcast.retry:
        # Compared as stored: a JSON array's order matters.
        ids = list(broadcast.retry)
        # Loaded before they're taken: a Redis error here leaves nothing in flight.
        targets = await _load(session, broadcast.upload_id, ids=ids)
        taken = await _cas(session, _TAKE_RETRY, id=broadcast_id, ids=ids)
    else:
        # About a second of sending per chunk, so waiting inbox replies go out between chunks.
        limit = min(_CHUNK, max(1, int(speed.rate * settings.inbox_broadcast_slice_seconds)))
        targets = await _load(session, broadcast.upload_id, after=broadcast.taken_through,
                              limit=limit if budget is None else min(limit, budget))
        if not targets:
            return "done", 0
        ids = [t.contact.id for t in targets]
        taken = await _cas(session, _TAKE_NEXT, id=broadcast_id, old=broadcast.taken_through, new=ids[-1], ids=ids)
    if not taken:
        # Paused or cancelled meanwhile (the row is written before the signal), or an earlier
        # attempt still finishing: wait a moment rather than spin.
        logger.info("Broadcast %s: contacts already taken or the broadcast stopped", broadcast_id)
        return await _stopped(session, broadcast) or "busy", 0
    try:
        return await _send_taken(session, run, targets, ids, number)
    except asyncio.CancelledError:
        # Worker shutdown, at any point after the take. Shielded so the cleanup itself is not
        # cancelled.
        await asyncio.shield(_hand_back(broadcast, targets, ids, run.started))
        raise


async def _send_taken(session: AsyncSession, run: _Run, targets: list[_Target], ids: list[int], number: str) -> tuple[str, int]:
    broadcast, broadcast_id = run.broadcast, run.broadcast.id
    # Checked per chunk, not only at create: a scheduled broadcast can sit for days, and a STOP in
    # that time still counts.
    opted_out = dict((await session.exec(
        select(OptOut.phone, OptOut.suppressed).where(
            OptOut.waba_id == broadcast.waba_id,
            OptOut.phone.in_([t.phone for t in targets]),
            blocks(_marketing(run)),
        )
    )).all())
    for target in targets:
        if target.phone in opted_out:
            target.row = _event(broadcast, target.contact.id, "SKIPPED",
                                error="Opted out of broadcasts" if opted_out[target.phone] else _STOPPED_MARKETING)
        elif not target.phone:
            target.row = _event(broadcast, target.contact.id, "FAILED", error="No usable phone number")
    if broadcast.reminder_of:
        try:
            await _skip_answered(session, broadcast, targets)
        except (httpx.HTTPError, RuntimeError):
            # Nothing sent yet: hand the chunk back as retries, so recovery doesn't mark them UNKNOWN.
            await _cas(session, _RECORDED, id=broadcast_id, ids=ids, again=ids)
            raise

    async with httpx.AsyncClient(timeout=_SEND_TIMEOUT) as client:
        run.client = client
        recorded = await _send_and_record(run, targets)
    if not recorded:
        # in_flight stays set: the retry recovers this chunk, and Meta's webhooks still record
        # what was sent.
        raise RuntimeError("ClickHouse is unavailable, so send results could not be recorded")
    again = [t.contact.id for t in targets if t.retry]
    await _cas(session, _RECORDED, id=broadcast_id, ids=ids, again=again)
    # What Meta may have counted: opted out, failed and throttled weren't sent.
    counted = sum(t.row is not None and t.row["status"] in ("ACCEPTED", "UNKNOWN") for t in targets)
    # An operator's pause or cancel wins over whatever this chunk ran into.
    if stopped := await _stopped(session, broadcast):
        return stopped, counted
    if account := next((t for t in targets if t.retry == "account"), None):
        logger.warning("Broadcast %s paused: Meta refused the send: %s. Fix it, then press Resume.",
                       broadcast_id, account.error)
        return "account", counted
    if any(t.retry == "throttled" for t in targets):
        pacing.forget(number)  # Meta's level may have changed
        logger.warning("Broadcast %s backing off: Meta rate-limited the send; %d contacts will be retried",
                       broadcast_id, len(again))
        return "throttled", counted
    return "more", counted


async def _stopped(session: AsyncSession, broadcast: Broadcast) -> str | None:
    """"paused" or "cancelled" if an operator stopped the broadcast, even if their signal was lost."""
    await session.refresh(broadcast)
    return broadcast.status.lower() if broadcast.status in ("PAUSED", "CANCELLED") else None


async def save_status(broadcast_id: int, status: str, reason: str | None = None, wait: float | None = None) -> None:
    """The workflow's status, for the UI. wait: seconds until a WAITING broadcast retries. The reason
    goes to the log, not the row. A cancelled broadcast stays cancelled, and an in-progress status
    never replaces a pause: Resume sets QUEUED before it wakes the workflow."""
    if reason:
        logger.warning("Broadcast %s -> %s: %s", broadcast_id, status, reason)
    values = {"status": status, "updated_at": utcnow()}
    if wait is not None:
        values["run_after"] = utcnow() + timedelta(seconds=wait)
    if status in _TERMINAL:
        values["completed_at"] = utcnow()
    keep = ("CANCELLED", "PAUSED") if status in ("QUEUED", "SENDING", "WAITING") else ("CANCELLED",)
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status.not_in(keep)).values(**values)
        )
        await session.commit()


async def complete(broadcast_id: int) -> int | None:
    """Mark the broadcast COMPLETED and queue its reminder in the same transaction. Returns the
    reminder's id while it is still waiting to start, for its workflow."""
    async with AsyncSession(engine) as session:
        finished = await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, Broadcast.status != "CANCELLED")
            .values(status="COMPLETED", completed_at=utcnow(), updated_at=utcnow())
            .returning(Broadcast.id)
        )
        if finished.first():
            await _queue_reminder(session, broadcast_id)
        await session.commit()
        return (await session.exec(select(Broadcast.id).where(
            Broadcast.reminder_of == broadcast_id, Broadcast.status == "QUEUED"))).first()
