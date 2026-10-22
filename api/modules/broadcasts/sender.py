"""Send an upload with bounded concurrency and ClickHouse outcomes. Compare-and-set progress and
leases prevent duplicate sends; see docs/Messaging/upload-based-sending.md."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import and_, exists, or_, text, update
from sqlalchemy.orm import aliased
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse, reports
from modules.analytics.model import RANKS
from modules.broadcasts import allowance, pacing
from modules.broadcasts.model import Broadcast, OptOut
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
# Reclaim SENDING broadcasts after missed heartbeats; the lease outlasts several beats, including
# mid-chunk.
LEASE = timedelta(seconds=60)
HEARTBEAT = timedelta(seconds=15)
# Fixed backoff also applies to daily caps, so these may retry for hours.
RATE_LIMIT_BACKOFF = timedelta(minutes=2)
# Wait while ClickHouse is unavailable; retry outcomes already sent for up to CLICKHOUSE_RETRY
# before stopping.
CLICKHOUSE_BACKOFF = timedelta(minutes=1)
CLICKHOUSE_RETRY = timedelta(minutes=5)
# A reminder broadcast starts this long after its parent completes, so everyone has had at least
# this long to reply.
REMINDER_DELAY = timedelta(hours=24)
# A single send is one small POST; the 30s default is for template CRUD.
_SEND_TIMEOUT = httpx.Timeout(15.0)

# How often a broadcast waiting for Meta's daily limit checks again.
ALLOWANCE_RECHECK = timedelta(hours=1)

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


def claimable(now: datetime):
    """Due to run, or abandoned by a worker that stopped heartbeating."""
    return or_(
        and_(Broadcast.status == "QUEUED", Broadcast.run_after <= now),
        and_(Broadcast.status == "SENDING", Broadcast.updated_at < now - LEASE),
    )


def sender_free(now: datetime):
    """Enforce per-number exclusion in PostgreSQL, including rate-limit holds; legacy NULL
    numbers do not match."""
    other = aliased(Broadcast)
    return ~exists().where(
        other.phone_number_id == Broadcast.phone_number_id,
        other.id != Broadcast.id,
        or_(
            and_(other.status == "SENDING", other.updated_at >= now - LEASE),
            # Backoffs and daily-limit waits retain the number so this broadcast resumes before queued
            # campaigns.
            and_(other.status == "QUEUED", other.sender_hold),
        ),
    )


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
    generation: int = 0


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
        # Fence a worker that lost its lease before allowing another network call.
        async with AsyncSession(engine) as check_session:
            current = (await check_session.exec(select(Broadcast.status, Broadcast.lease_generation)
                .where(Broadcast.id == broadcast.id))).first()
            suppressed = (await check_session.exec(select(OptOut.id).where(OptOut.waba_id == broadcast.waba_id, OptOut.phone == target.phone, OptOut.suppressed))).first()
            if suppressed:
                target.row = _event(broadcast, contact_id, "SKIPPED", error="Opted out before dispatch")
                return
            if current != ("SENDING", run.generation):
                # Paused/cancelled/lease lost before this left the process: nothing
                # was sent, so Resume must send it. UNKNOWN would skip it forever.
                target.retry, target.error = "stopped", "Stopped before dispatch"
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


async def _finish(session: AsyncSession, broadcast_id: int, reason: str | None = None, **values) -> None:
    """Write the end state only while held and SENDING, preserving concurrent operator
    Pause/Cancel actions. The reason goes to the log, not the row."""
    if reason:
        logger.warning("Broadcast %s -> %s: %s", broadcast_id, values.get("status"), reason)
    finished = await session.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING",
               Broadcast.lease_generation == session.info.get("broadcast_generation", Broadcast.lease_generation))
        .values(updated_at=utcnow(), **values)
        .returning(Broadcast.id)
    )
    if values.get("status") == "COMPLETED" and finished.first():
        # Same transaction: a completed broadcast always has its reminder queued.
        await _queue_reminder(session, broadcast_id)
    await session.commit()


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
            from modules.inbox.model import ProviderRoute
            from modules.inbox.service import stable
            from sqlalchemy.dialects.postgresql import insert
            routed = [r for r in rows if r.get("message_id") and r.get("broadcast_id")]
            if routed:
                async with AsyncSession(engine) as session:
                    owners = dict((await session.exec(select(Broadcast.id, Broadcast.waba_id).where(
                        Broadcast.id.in_({r["broadcast_id"] for r in routed})))).all())
                    values = [{"id": stable("route", owners[r["broadcast_id"]], r["phone_number_id"], r["message_id"]),
                        "waba_id": owners[r["broadcast_id"]] or "", "phone_number_id": r["phone_number_id"],
                        "wamid": r["message_id"], "broadcast_id": r["broadcast_id"], "contact_id": r["contact_id"],
                        "created_at": r["received_ts"]} for r in routed if r["broadcast_id"] in owners]
                    if values:
                        await session.execute(insert(ProviderRoute).values(values).on_conflict_do_nothing())
                        await session.commit()
            return True
        except (httpx.HTTPError, RuntimeError) as error:
            if utcnow() + timedelta(seconds=delay) > deadline:
                logger.error("Send outcomes not recorded in ClickHouse: %s", error)
                return False
            logger.warning("ClickHouse insert failed, retrying in %.0fs: %s", delay, error)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def _heartbeat(broadcast_id: int, generation: int) -> None:
    """Keep the lease fresh while a broadcast is ours, even mid-chunk."""
    while True:
        await asyncio.sleep(HEARTBEAT.total_seconds())
        try:
            async with AsyncSession(engine) as session:
                await session.execute(
                    update(Broadcast)
                    .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING", Broadcast.lease_generation == generation)
                    .values(updated_at=utcnow())
                )
                await session.commit()
        except Exception:
            # A missed beat is fine; LEASE outlasts several.
            logger.warning("Heartbeat for broadcast %s failed", broadcast_id, exc_info=True)


async def _cas(session: AsyncSession, sql: str, **params) -> bool:
    """One compare-and-set on the broadcast row. False if it didn't match."""
    params = {k: json.dumps(v) if isinstance(v, list) else v for k, v in params.items()}
    if "broadcast_generation" in session.info:
        sql += " AND lease_generation = :generation"
        params["generation"] = session.info["broadcast_generation"]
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
    """Requeue on shutdown: retain known results, retry unstarted sends, and mark interrupted
    requests UNKNOWN."""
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
        session.info["broadcast_generation"] = broadcast.lease_generation
        # One quick try: shutdown can't wait. If it fails, in_flight stays set
        # and the next run recovers the chunk as a crash.
        if ids and await _record(rows, patience=timedelta(0)):
            await _cas(session, _RECORDED, id=broadcast.id, ids=ids, again=again)
        await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast.id, Broadcast.status == "SENDING", Broadcast.lease_generation == broadcast.lease_generation)
            .values(status="QUEUED", run_after=utcnow(), updated_at=utcnow())
        )
        await session.commit()


async def backfill_sender_numbers(session: AsyncSession) -> None:
    """Assign the connected number to unfinished legacy broadcasts at startup so exclusion and
    queue routing apply."""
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


async def run_broadcast(broadcast_id: int, *, sliced: bool = False) -> bool:
    from modules.inbox.coordinator import sender_turn
    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
        if broadcast is None:
            return False
        number = broadcast.phone_number_id or settings.meta_phone_number_id
    async with sender_turn(number) as held:
        if not held:
            return False
        if sliced:
            from modules.inbox.sender import service_interactive
            await service_interactive(number)
        return await _run_broadcast(broadcast_id, sliced=sliced)


async def _run_broadcast(broadcast_id: int, *, sliced: bool = False) -> bool:
    """Send retries and untaken contacts without repeating taken ones; False if due/lease/number
    checks prevent a claim."""
    # Retain loaded rows across per-chunk commits; expired attributes would trigger async lazy loads
    # and MissingGreenlet.
    async with AsyncSession(engine, expire_on_commit=False) as session:
        # Claim with a conditional UPDATE under the number's transaction advisory lock. This
        # serializes the free-number check and claim across competing broadcasts/workers.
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
            .values(status="SENDING", sender_hold=False, updated_at=utcnow(), lease_generation=Broadcast.lease_generation + 1)
            .returning(Broadcast.lease_generation)
        )
        generation = claimed.scalar_one_or_none()
        await session.commit()
        if generation is None:
            logger.info("Broadcast %s is not due, already held, or its number is busy", broadcast_id)
            return False

        session.info["broadcast_generation"] = generation
        heartbeat = asyncio.create_task(_heartbeat(broadcast_id, generation))
        try:
            await _run_claimed(session, broadcast_id, sliced=sliced)
        finally:
            heartbeat.cancel()
        return True



async def _run_claimed(session: AsyncSession, broadcast_id: int, *, sliced: bool = False) -> None:
    """The send itself, once run_broadcast holds the broadcast."""
    broadcast = await session.get(Broadcast, broadcast_id)
    template = await session.get(Template, broadcast.template_id)
    if broadcast.upload_id is None:
        await _finish(
            session, broadcast_id, status="FAILED", completed_at=utcnow(),
            reason="This broadcast is from before uploads and can't be resumed; create a new one.",
        )
        return
    from modules.whatsapp.connection import get_connection, load_into_settings, uses_environment
    current_connection = await get_connection(session)
    if current_connection is not None or uses_environment() or settings.app_env == "production":
        await load_into_settings(session)
    # Checked when the send starts, not only at create: a scheduled
    # broadcast can outlive its template's approval or the connection.
    if template is None or template.status != "APPROVED":
        await _finish(
            session,
            broadcast_id,
            status="FAILED",
            completed_at=utcnow(),
            reason=(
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
            reason=config_error or "WhatsApp sending is not configured. Reconnect, then press Resume.",
        )
        return

    if broadcast.waba_id != settings.meta_waba_id or (
        template.waba_id is not None and template.waba_id != broadcast.waba_id
    ):
        await _finish(
            session, broadcast_id, status="FAILED", completed_at=utcnow(),
            reason="The active WhatsApp Business Account changed. Reconnect the original account before resuming this broadcast.",
        )
        return

    # Use the snapshotted number; verify it still belongs to the WABA if it differs from the
    # connected number.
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
                reason=f"Cannot send from number {phone_number_id}: {error.message}",
            )
            return

    # Nothing is sent that ClickHouse can't record. Also creates its tables
    # if the API started while it was down.
    if not await clickhouse.init_clickhouse():
        retry_at = utcnow() + CLICKHOUSE_BACKOFF
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
            reason=f"ClickHouse is unavailable; sending resumes automatically at {retry_at:%H:%M} UTC.",
        )
        return

    # Pause if the full daily limit is exceeded; wait if today's allowance is exhausted. A missing
    # DONE audience is data loss, never an empty successful send.
    try:
        kept = await audience.exists(broadcast.upload_id)
        remaining = len(broadcast.retry) + (
            await audience.count_after(broadcast.upload_id, broadcast.taken_through) if kept else 0)
    except audience.RedisError as error:
        retry_at = utcnow() + CLICKHOUSE_BACKOFF
        logger.warning("Broadcast %s: Redis unavailable: %s", broadcast_id, error)
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
            reason=f"The contact list store (Redis) is unavailable; sending resumes automatically at {retry_at:%H:%M} UTC.",
        )
        return
    if not kept:
        await _finish(
            session, broadcast_id, status="FAILED", completed_at=utcnow(),
            reason="This broadcast's contact list is missing (cleared, or lost from Redis). "
            "Upload the file again and create a new broadcast.",
        )
        return
    room = await allowance.check(phone_number_id, remaining)
    # How many more may be sent this run; None: no cap. Each run checks again, so a requeued
    # broadcast's budget already counts what it sent.
    budget = None
    if room.status in ("over", "wait") and broadcast.on_limit == "skip":
        budget = room.available
        logger.info("Broadcast %s: %s Sending to %d, skipping the rest.", broadcast_id, room.message, budget)
    elif room.status == "over":
        await _finish(session, broadcast_id, status="PAUSED", reason=room.message)
        return
    elif room.status == "wait":
        retry_at = utcnow() + ALLOWANCE_RECHECK
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
            reason=f"Waiting for Meta's daily limit. {room.message} Checking again at {retry_at:%H:%M} UTC.",
        )
        return
    elif room.status == "unknown":
        logger.warning("Broadcast %s: %s Sending anyway.", broadcast_id, room.message)

    # Meta's limit for this number, asked now, decides the speed.
    speed = await pacing.pace(phone_number_id)
    logger.info(
        "Broadcast %s: number %s %s; sending %.0f a second, %d at a time",
        broadcast_id, phone_number_id, speed.limits or "limits unknown", speed.rate, speed.concurrency,
    )
    run = _Run(
        broadcast=broadcast,
        template=template,
        phone_number_id=phone_number_id,
        client=None,
        semaphore=asyncio.Semaphore(speed.concurrency),
        limiter=speed.limiter,
        generation=broadcast.lease_generation,
    )
    # The chunk in flight, as stored in in_flight, for _hand_back.
    targets: list[_Target] = []
    ids: list[int] = []
    try:
        async with httpx.AsyncClient(timeout=_SEND_TIMEOUT) as client:
            run.client = client
            while True:
                await session.refresh(broadcast)
                if broadcast.status != "SENDING" or broadcast.lease_generation != session.info.get("broadcast_generation") :
                    logger.info("Broadcast %s stopped by an operator", broadcast_id)
                    return
                if broadcast.in_flight:
                    if not await _recover(session, broadcast):
                        await _finish(
                            session, broadcast_id, status="FAILED", completed_at=utcnow(),
                            reason="ClickHouse is unavailable, so an interrupted send couldn't be checked. "
                            "Press Resume once it is back.",
                        )
                        return
                    continue

                if budget is not None and budget <= 0:
                    if not await _skip_rest(session, broadcast):
                        await _finish(
                            session, broadcast_id, status="FAILED", completed_at=utcnow(),
                            reason="ClickHouse is unavailable, so skipped contacts could not be recorded. "
                            "Press Resume once it is back.",
                        )
                        return
                    await _finish(session, broadcast_id, status="COMPLETED", completed_at=utcnow(),
                                  reason="Meta's daily limit was reached; the remaining contacts were skipped.")
                    return

                # Take the next contacts before sending them. Retries first:
                # they were due before anyone after taken_through.
                # ponytail: retries are taken whole, so they can overshoot a budget; they only exist
                # after a throttle, and the next run's budget counts them.
                if broadcast.retry:
                    # Compared as stored: a JSON array's order matters.
                    ids = list(broadcast.retry)
                    # Loaded before they're taken: a Redis error here leaves
                    # nothing in flight.
                    targets = await _load(session, broadcast.upload_id, ids=ids)
                    taken = await _cas(session, _TAKE_RETRY, id=broadcast_id, ids=ids)
                else:
                    limit = min(_CHUNK, max(1, int(speed.rate * settings.inbox_broadcast_slice_seconds))) if sliced else _CHUNK
                    targets = await _load(session, broadcast.upload_id, after=broadcast.taken_through,
                                          limit=limit if budget is None else min(limit, budget))
                    if not targets:
                        await _finish(session, broadcast_id, status="COMPLETED", completed_at=utcnow())
                        return
                    ids = [t.contact.id for t in targets]
                    taken = await _cas(session, _TAKE_NEXT, id=broadcast_id, old=broadcast.taken_through,
                                       new=ids[-1], ids=ids)
                if not taken:
                    targets, ids = [], []
                    # Paused, cancelled, or another worker moved first.
                    logger.info("Broadcast %s: contacts already taken or the broadcast stopped", broadcast_id)
                    return

                # Checked per chunk, not only at create: a scheduled broadcast
                # can sit for days, and a STOP in that time still counts.
                opted_out = set(
                    (await session.exec(
                        select(OptOut.phone).where(
                            OptOut.waba_id == broadcast.waba_id,
                            OptOut.phone.in_([t.phone for t in targets]),
                            OptOut.suppressed,
                        )
                    )).all()
                )
                for target in targets:
                    if target.phone in opted_out:
                        target.row = _event(broadcast, target.contact.id, "SKIPPED", error="Opted out of broadcasts")
                    elif not target.phone:
                        target.row = _event(broadcast, target.contact.id, "FAILED", error="No usable phone number")
                if broadcast.reminder_of:
                    try:
                        await _skip_answered(session, broadcast, targets)
                    except (httpx.HTTPError, RuntimeError) as error:
                        # Nothing sent yet: hand the chunk back as retries and wait, so recovery
                        # doesn't mark them UNKNOWN.
                        await _cas(session, _RECORDED, id=broadcast_id, ids=ids, again=ids)
                        targets, ids = [], []
                        retry_at = utcnow() + CLICKHOUSE_BACKOFF
                        await _finish(
                            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
                            reason=f"ClickHouse is unavailable, so replies to the first message couldn't be "
                            f"checked ({error}); retrying at {retry_at:%H:%M} UTC.",
                        )
                        return
                if not await _send_and_record(run, targets):
                    # in_flight stays set: Resume recovers this chunk, and
                    # Meta's webhooks still record what was sent.
                    await _finish(
                        session, broadcast_id, status="FAILED", completed_at=utcnow(),
                        reason="ClickHouse is unavailable, so send results could not be recorded. "
                        "Press Resume once it is back.",
                    )
                    return
                again = [t.contact.id for t in targets if t.retry]
                await _cas(session, _RECORDED, id=broadcast_id, ids=ids, again=again)
                if budget is not None:
                    # What Meta may have counted: opted out, failed and throttled weren't sent.
                    budget -= sum(t.row is not None and t.row["status"] in ("ACCEPTED", "UNKNOWN") for t in targets)
                account = next((t for t in targets if t.retry == "account"), None)
                throttled = [t for t in targets if t.retry == "throttled"]
                targets, ids = [], []
                if account:
                    await _finish(
                        session, broadcast_id, status="PAUSED",
                        reason=f"Meta refused the send: {account.error}. Fix it, then press Resume.",
                    )
                    return
                if throttled:  # "stopped" ones: the loop's status check returns
                    pacing.forget(phone_number_id)  # Meta's level may have changed
                    retry_at = utcnow() + RATE_LIMIT_BACKOFF
                    logger.warning("Broadcast %s backing off: Meta rate-limited the send", broadcast_id)
                    await _finish(
                        session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
                        reason=(
                            f"Meta rate-limited the send. {len(again)} contacts will be retried "
                            f"automatically at {retry_at:%H:%M} UTC."
                        ),
                    )
                    return
                if sliced:
                    # Keep this campaign's place, release the number for interactive work.
                    await _finish(session, broadcast_id, status="QUEUED", run_after=utcnow(), sender_hold=True, published_at=None)
                    return
    except asyncio.CancelledError:
        # Shutdown, not a failure: hand the broadcast to the next worker
        # now. Shielded so the cleanup itself is not cancelled.
        await asyncio.shield(_hand_back(broadcast, list(targets), list(ids), run.started))
        raise
    except Exception:
        logger.exception("Broadcast %s failed mid-send", broadcast_id)
        await session.rollback()
        await _finish(
            session, broadcast_id, status="FAILED", completed_at=utcnow(),
            reason="The send stopped part way through. Nobody was messaged twice — press Resume to continue.",
        )
