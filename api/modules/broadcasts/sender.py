"""Fan one broadcast out to everyone in its upload.

Meta has no bulk send, so this is the loop that makes a broadcast a broadcast:
one Graph call per contact, bounded concurrency, and every outcome written to
ClickHouse's message_events.

There is no send list. Progress lives on the broadcast row and only moves by
compare-and-set (see docs/Messaging/upload-based-sending.md):

- taken_through: contacts are taken from the upload in id order, 500 at a
  time, by moving this past them before anything is sent. A contact is taken
  once, so it is sent at most once automatically.
- in_flight: the contacts taken and not yet recorded. Cleared once their
  results are in ClickHouse. Non-empty when a run starts means the last
  worker died mid-send: those with no row are written UNKNOWN, never resent.
- retry: contacts Meta refused with a rate limit or an account-wide error.
  Not sent, so sent again first on the next run.

Nothing calls this from a request. A RabbitMQ consumer (consumer.py) runs a
broadcast that is due, and the lease below means a broadcast whose process
died mid-send is picked up again rather than left SENDING forever.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx
from sqlalchemy import and_, exists, or_, text, update
from sqlalchemy.orm import aliased
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse, reports
from modules.analytics.model import RANKS
from modules.broadcasts import allowance, pacing
from modules.broadcasts.model import Broadcast, OptOut
from modules.broadcasts.payload import MissingValue, build_components, phone_digits
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import Template, utcnow
from modules.uploads import audience
from modules.whatsapp import client as whatsapp
from modules.whatsapp import connection as whatsapp_connection
from modules.whatsapp.connection import configuration_error

logger = logging.getLogger(__name__)

# Contacts taken per pass: one compare-and-set to take them and one to clear
# them, so bigger chunks mean less bookkeeping per message (at 1,000 messages
# a second, chunks of 50 would be 20 round trips a second). Also how far a
# send runs on after Pause or Cancel (about 6 s at 80 a second), and the most
# a crash can leave UNKNOWN.
_CHUNK = 500
# A SENDING broadcast whose heartbeat is older than this belongs to a process
# that died. A background task beats every HEARTBEAT however long a chunk
# takes, so the lease only has to outlast a few missed beats — it is how long
# a crashed worker's broadcast waits before another worker takes it over.
LEASE = timedelta(seconds=60)
HEARTBEAT = timedelta(seconds=15)
# ponytail: fixed backoff. Against a 24h messaging cap this retries every two
# minutes for hours — each attempt a few unbilled refusals. Make it
# exponential if that noise starts to matter.
RATE_LIMIT_BACKOFF = timedelta(minutes=2)
# ClickHouse is where every send outcome is recorded, so nothing is sent
# while it is down: a run that finds it unreachable waits this long. Outcomes
# of a chunk already sent are retried for up to CLICKHOUSE_RETRY before the
# broadcast stops.
CLICKHOUSE_BACKOFF = timedelta(minutes=1)
CLICKHOUSE_RETRY = timedelta(minutes=5)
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
# Errors about the account or template, not the contact: every remaining send
# would fail the same way, so the broadcast pauses instead of writing
# millions of failures. The contact wasn't sent; it is retried on Resume.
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
           error_code=None, error=None) -> dict:
    """A message_events row for something the sender did."""
    now = utcnow()
    return {
        "broadcast_id": broadcast.id, "contact_id": contact_id, "message_id": message_id,
        "status": status, "status_rank": RANKS.get(status, 0), "source": "api",
        "phone_number_id": broadcast.phone_number_id or "",
        "event_ts": now, "received_ts": now,
        "error_code": error_code, "error": error, "pricing_category": None,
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

    async with run.semaphore:
        await run.limiter.acquire()
        # Fence a worker that lost its lease before allowing another network call.
        async with AsyncSession(engine) as check_session:
            current = (await check_session.exec(select(Broadcast.status, Broadcast.lease_generation)
                .where(Broadcast.id == broadcast.id))).first()
            suppressed = (await check_session.exec(select(OptOut.id).where(OptOut.waba_id == broadcast.waba_id, OptOut.phone == target.phone))).first()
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
                target.row = _event(broadcast, contact_id, "UNKNOWN", error_code=error.code,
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
        _event(broadcast, contact_id, "ACCEPTED", message_id=str(message_id))
        if message_id
        else _event(broadcast, contact_id, "UNKNOWN",
                    error="Meta returned no message ID; send outcome unknown. Check before resending.")
    )


async def _finish(session: AsyncSession, broadcast_id: int, **values) -> None:
    """Write the end state — but only if we still hold the broadcast.

    Conditional on SENDING so an operator's Pause or Cancel, pressed while the
    last chunk was in flight, is not overwritten with COMPLETED.
    """
    await session.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status == "SENDING",
               Broadcast.lease_generation == session.info.get("broadcast_generation", Broadcast.lease_generation))
        .values(updated_at=utcnow(), **values)
    )
    await session.commit()


async def _record(rows: list[dict], *, patience: timedelta | None = None) -> bool:
    """Insert into ClickHouse, retrying with backoff for up to `patience`
    (CLICKHOUSE_RETRY by default, read at call time).

    Repeats are harmless: a duplicate event never changes a status.
    """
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
    """Contacts of the upload with their fields: the next `limit` after
    `after`, or exactly `ids`. The list and fields come from Redis, the
    contacts from Postgres."""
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
    """Send to every target without a row yet, recording results as they
    come back. False if some results couldn't be recorded.

    A batch that fails to record is kept and tried again with the next one;
    whatever is left is retried for CLICKHOUSE_RETRY at the end. Repeats are
    harmless, so a batch recorded twice changes nothing.
    """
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


async def _recover(session: AsyncSession, broadcast: Broadcast) -> bool:
    """A worker died with contacts in flight: record UNKNOWN for each that has
    no row yet, and clear them. Any that reached Meta get a `sent` webhook
    carrying their callback data, which outranks UNKNOWN. False if ClickHouse
    couldn't be read or written."""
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
    """On shutdown, record what the interrupted chunk did and requeue now.

    Sends that came back keep their result, sends that never started go to
    retry, and only sends cut off mid-request are UNKNOWN, because Meta may
    have them.
    """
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
    """Send to everyone in a broadcast's upload not yet taken.

    A re-run after a crash picks up where it stopped: taken contacts are
    never taken again.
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
            .values(status="SENDING", error=None, sender_hold=False, updated_at=utcnow(), lease_generation=Broadcast.lease_generation + 1)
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
            error="This broadcast is from before uploads and can't be resumed; create a new one.",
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

    # Meta's daily messaging limit, checked before anything is sent: a
    # broadcast that can't fit at all is paused; one that fits the limit but
    # not what's left of it today waits and checks again.
    # The upload's audience, from Redis. Gone while the upload is DONE means
    # Redis lost it: never read as "nobody left", which would complete the
    # broadcast without sending.
    try:
        kept = await audience.exists(broadcast.upload_id)
        remaining = len(broadcast.retry) + (
            await audience.count_after(broadcast.upload_id, broadcast.taken_through) if kept else 0)
    except audience.RedisError as error:
        retry_at = utcnow() + CLICKHOUSE_BACKOFF
        logger.warning("Broadcast %s: Redis unavailable: %s", broadcast_id, error)
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
            error=f"The contact list store (Redis) is unavailable; sending resumes automatically at {retry_at:%H:%M} UTC.",
        )
        return
    if not kept:
        await _finish(
            session, broadcast_id, status="FAILED", completed_at=utcnow(),
            error="This broadcast's contact list is missing (cleared, or lost from Redis). "
            "Upload the file again and create a new broadcast.",
        )
        return
    room = await allowance.check(phone_number_id, remaining)
    if room.status == "over":
        await _finish(session, broadcast_id, status="PAUSED", error=room.message)
        return
    if room.status == "wait":
        retry_at = utcnow() + ALLOWANCE_RECHECK
        await _finish(
            session, broadcast_id, status="QUEUED", run_after=retry_at,
            error=f"Waiting for Meta's daily limit. {room.message} Checking again at {retry_at:%H:%M} UTC.",
        )
        return
    if room.status == "unknown":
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
                            error="ClickHouse is unavailable, so an interrupted send couldn't be checked. "
                            "Press Resume once it is back.",
                        )
                        return
                    continue

                # Take the next contacts before sending them. Retries first:
                # they were due before anyone after taken_through.
                if broadcast.retry:
                    # Compared as stored: a JSON array's order matters.
                    ids = list(broadcast.retry)
                    # Loaded before they're taken: a Redis error here leaves
                    # nothing in flight.
                    targets = await _load(session, broadcast.upload_id, ids=ids)
                    taken = await _cas(session, _TAKE_RETRY, id=broadcast_id, ids=ids)
                else:
                    targets = await _load(session, broadcast.upload_id, after=broadcast.taken_through,
                                          limit=min(_CHUNK, max(1, int(speed.rate * settings.inbox_broadcast_slice_seconds))) if sliced else _CHUNK)
                    if not targets:
                        await _finish(session, broadcast_id, status="COMPLETED", completed_at=utcnow(), error=None)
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
                        )
                    )).all()
                )
                for target in targets:
                    if target.phone in opted_out:
                        target.row = _event(broadcast, target.contact.id, "SKIPPED", error="Opted out of broadcasts")
                    elif not target.phone:
                        target.row = _event(broadcast, target.contact.id, "FAILED", error="No usable phone number")
                if not await _send_and_record(run, targets):
                    # in_flight stays set: Resume recovers this chunk, and
                    # Meta's webhooks still record what was sent.
                    await _finish(
                        session, broadcast_id, status="FAILED", completed_at=utcnow(),
                        error="ClickHouse is unavailable, so send results could not be recorded. "
                        "Press Resume once it is back.",
                    )
                    return
                again = [t.contact.id for t in targets if t.retry]
                await _cas(session, _RECORDED, id=broadcast_id, ids=ids, again=again)
                account = next((t for t in targets if t.retry == "account"), None)
                throttled = [t for t in targets if t.retry == "throttled"]
                targets, ids = [], []
                if account:
                    await _finish(
                        session, broadcast_id, status="PAUSED",
                        error=f"Meta refused the send: {account.error}. Fix it, then press Resume.",
                    )
                    return
                if throttled:  # "stopped" ones: the loop's status check returns
                    pacing.forget(phone_number_id)  # Meta's level may have changed
                    retry_at = utcnow() + RATE_LIMIT_BACKOFF
                    logger.warning("Broadcast %s backing off: Meta rate-limited the send", broadcast_id)
                    await _finish(
                        session, broadcast_id, status="QUEUED", run_after=retry_at, sender_hold=True,
                        error=(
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
            error="The send stopped part way through. Nobody was messaged twice — press Resume to continue.",
        )
