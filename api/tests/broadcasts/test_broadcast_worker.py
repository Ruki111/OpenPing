"""End-to-end checks of broadcasts as Temporal workflows, against a local Temporal dev server and
real Postgres, Redis and ClickHouse, with only the Graph send stubbed.

Covers: two broadcasts on one number never send at the same moment; two numbers send in parallel;
starting a broadcast twice sends once; a scheduled broadcast waits and can be cancelled; a rate limit
backs off as WAITING and resumes; pause and resume; a broadcast paused by Meta's template pause
(132015) resumes on the REINSTATED webhook, while one paused by hand stays paused; a worker killed with SIGKILL mid-send is
recovered without resending anyone; a worker stopped with SIGTERM hands its chunk back; unreadable
inbox-reply jobs are dead-lettered.

    docker compose up -d db rabbitmq redis clickhouse
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python -m tests.broadcasts.test_broadcast_worker

Refuses any database but openping_tests: its workers run every broadcast they are given. The first
run downloads Temporal's dev server. Rows and queues it creates are removed at the end.
"""

import asyncio
import base64
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from datetime import timedelta
from uuid import uuid4

from unittest.mock import AsyncMock

import aio_pika
from sqlalchemy import text as sql_text
from sqlmodel.ext.asyncio.session import AsyncSession

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from app.core import clickhouse
from app.repositories import reports
from app.core.security import hash_password
from app.workers import broadcast_consumer as consumer, broadcast_sender as sender
from app.temporal import broadcasts as queue
from app.core import queue as send_queue
from app.temporal import client as temporal_client
from app.temporal.activities.broadcast import ACTIVITIES
from app.temporal.workflows.broadcast_workflow import BroadcastWorkflow
from app.models.broadcasts import Broadcast
from app.core import audience
from app.models.uploads import Upload
from app.core.settings import settings
from app.models.templates import Template, utcnow
from app.models.users import User
from app.core import whatsapp_client as whatsapp
from app.core import whatsapp_connection

RUN = os.environ.get("CONSUMER_TEST_RUN") or uuid4().hex[:8]
# Phone prefixes must be digits: numbers are stored as digits, and unique.
RUN_N = f"{int(RUN, 16) % 10**6:06d}"
NUMBER_A = f"pnid-a-{RUN}"
NUMBER_B = f"pnid-b-{RUN}"
# Sends take long enough that overlapping broadcasts would be visible.
SEND_SECONDS = 0.03
RECIPIENTS = 120  # three chunks of 50 (sender._CHUNK is set to 50 below)
QUEUE = temporal_client.FLOW_TASK_QUEUE

COMPONENTS = {
    "type": "STANDARD", "header": None,
    "body": {"text": "Hi {{1}}, take {{2}} off.", "examples": ["Ada", "50%"]},
    "footer": None, "buttons": [], "authentication": None, "carousel": [],
    "limited_time_offer": None,
}
VARIABLES = {"header": {}, "body": {"1": "Ada", "2": "50%"}, "buttons": {}}

failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


class SendStub:
    """Records every Graph call with its timing."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, float, float]] = []  # (phone, start, end)
        self.ok: list[str] = []  # phones Meta "accepted"
        self.sent_from: dict[str, str] = {}  # phone -> sending number
        self.rate_limit_once: set[str] = set()
        self.template_paused = False  # every send fails with 132015 while set

    async def send(self, *, to, phone_number_id=None, **_):
        start = time.monotonic()
        await asyncio.sleep(SEND_SECONDS)
        self.calls.append((to, start, time.monotonic()))
        self.sent_from[to] = phone_number_id
        if self.template_paused:
            raise whatsapp.MetaApiError(400, {"error": {"code": 132015, "message": "Template is paused"}})
        if to in self.rate_limit_once:
            self.rate_limit_once.discard(to)
            raise whatsapp.MetaApiError(429, {"error": {"code": 130429, "message": "Rate limit hit"}})
        self.ok.append(to)
        return {"messages": [{"id": f"wamid.{RUN}.{uuid4().hex}"}]}

    def window(self, prefix: str) -> tuple[float, float]:
        times = [(s, e) for phone, s, e in self.calls if phone.startswith(prefix)]
        return min(s for s, _ in times), max(e for _, e in times)


CH_DB = "openping_tests_consumer"


def configure() -> None:
    if not settings.database_url.endswith(("/openping_tests", "/openping_tests_inbox_consumer")):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    # Never let the developer .env's environment credentials replace the stubs.
    from app.core import whatsapp_connection as connections
    connections._configured.meta_credentials_source = "database"
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = NUMBER_A
    # The sender records outcomes in ClickHouse; never into the dev database.
    # Set here so the crash-test child process writes to it too.
    clickhouse.DATABASE = CH_DB
    # Small chunks, so these broadcasts cross chunk boundaries.
    sender._CHUNK = 50
    # Meta isn't asked for the number's limits; ten sends at a time, as these
    # timings assume.
    whatsapp.get_sending_limits = AsyncMock(return_value={
        "throughput": "STANDARD", "is_on_biz_app": False, "messaging_limit": "TIER_UNLIMITED"})
    settings.broadcast_concurrency = 10


async def seed() -> tuple[int, int]:
    from app.core.db import engine

    async with AsyncSession(engine) as session:
        user = User(
            first_name="Consumer", last_name="Tester",
            phone={"country_code": "+91", "number": "9999999999"},
            org_name="OpenPing Tests",
            address={"country": "IN", "postal_code": "560001", "address_line_1": "1 Test St"},
            email=f"consumer-tests-{RUN}@openping.local",
            password=hash_password(secrets.token_urlsafe(16)),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        # Captured now: a commit expires attributes, and reading them after
        # is a lazy load asyncpg cannot do.
        user_id = user.id
        template = Template(
            owner_id=user_id, channel="whatsapp", name=f"c{RUN}_sale", category="MARKETING",
            language="en_US", components=COMPONENTS, status="APPROVED",
            meta_template_id=f"meta-c-{RUN}", waba_id=settings.meta_waba_id,
        )
        session.add(template)
        await session.commit()
        await session.refresh(template)
        return user_id, template.id


async def make_broadcast(user_id: int, template_id: int, number: str, prefix: str,
                         count: int = RECIPIENTS, run_after=None) -> int:
    """A QUEUED broadcast to an upload whose phones all start with `prefix`."""
    from app.core.db import engine

    async with AsyncSession(engine) as session:
        upload = Upload(file_name=prefix, uploaded_by=user_id, status="DONE", rows_done=count, contacts=count)
        session.add(upload)
        await session.flush()
        upload_id = upload.id
        made = (await session.execute(sql_text("""
            INSERT INTO contacts (name, phone, created_by)
            SELECT 'Person ' || i, jsonb_build_object('country_code', '', 'number', :prefix || lpad(i::text, 4, '0')), :u
            FROM generate_series(0, :n - 1) i
            RETURNING id::text
        """), {"prefix": prefix, "u": user_id, "n": count})).scalars().all()
        await audience.add(upload_id, [(contact_id, {}) for contact_id in made])
        broadcast = Broadcast(
            owner_id=user_id, waba_id=settings.meta_waba_id, phone_number_id=number,
            name=prefix, template_id=template_id, template_name=f"c{RUN}_sale",
            language="en_US", category="MARKETING", variables=VARIABLES,
            status="QUEUED", run_after=run_after or utcnow(), total=count, upload_id=upload_id,
        )
        session.add(broadcast)
        await session.flush()
        broadcast_id = broadcast.id
        await session.commit()
        return broadcast_id


async def state(broadcast_id: int) -> tuple[Broadcast, dict[str, int]]:
    """The broadcast row, and its counts as the dashboard shows them."""
    from app.core.db import engine

    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
    found = (await reports.counts([broadcast_id])).get(broadcast_id, {})
    return broadcast, reports.with_pending(found, broadcast.total)


async def reached(broadcast_id: int) -> set[str]:
    """Phones a worker may have sent to: any with a row in ClickHouse, and
    the chunk in flight."""
    from app.core.db import engine

    broadcast, _ = await state(broadcast_id)
    async with engine.connect() as conn:
        ids = await audience.page(broadcast.upload_id, limit=10**6)
        recorded = set(await reports.states(broadcast_id, ids)) | set(broadcast.in_flight)
        return {r[0] for r in (await conn.execute(sql_text(
            "SELECT phone_digits FROM contacts WHERE id = ANY(:ids)"), {"ids": list(recorded)})).all()}


async def wait_for(broadcast_ids, status="COMPLETED", seconds=60) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if all([(await state(b))[0].status == status for b in broadcast_ids]):
            return True
        await asyncio.sleep(0.1)
    return False


def worker_here() -> Worker:
    """A broadcast worker in this process (stub sends)."""
    return Worker(temporal_client._client, task_queue=QUEUE, workflows=[BroadcastWorkflow], activities=ACTIVITIES)


def overlapping(stub: "SendStub", first: str, second: str) -> bool:
    """Whether any send of one broadcast was in flight at the same moment as one of the other's."""
    a = [(s, e) for p, s, e in stub.calls if p.startswith(first)]
    b = [(s, e) for p, s, e in stub.calls if p.startswith(second)]
    return any(s1 < e2 and s2 < e1 for s1, e1 in a for s2, e2 in b)


async def sql(statement: str, **params) -> None:
    from app.core.db import engine

    async with engine.begin() as conn:
        await conn.execute(sql_text(statement), params)


def sent_once(stub: SendStub, prefix: str, count: int = RECIPIENTS) -> bool:
    phones = [p for p in stub.ok if p.startswith(prefix)]
    return len(phones) == count and len(set(phones)) == count


async def test_same_number(user_id, template_id, stub) -> None:
    x = await make_broadcast(user_id, template_id, NUMBER_A, f"1{RUN_N}1")
    y = await make_broadcast(user_id, template_id, NUMBER_A, f"1{RUN_N}2")
    async with worker_here():
        await queue.start_broadcast(x)
        await queue.start_broadcast(y)
        check("same number: both broadcasts complete", await wait_for([x, y]))
    check("same number: sends never in flight at the same moment", not overlapping(stub, f"1{RUN_N}1", f"1{RUN_N}2"))
    check("same number: every recipient sent exactly once",
          sent_once(stub, f"1{RUN_N}1") and sent_once(stub, f"1{RUN_N}2"))


async def test_different_numbers(user_id, template_id, stub) -> None:
    # NUMBER_A is connected; NUMBER_B is another number in the same WABA.
    a = await make_broadcast(user_id, template_id, NUMBER_A, f"3{RUN_N}1")
    b = await make_broadcast(user_id, template_id, NUMBER_B, f"3{RUN_N}2")
    stranger = await make_broadcast(user_id, template_id, f"pnid-x-{RUN}", f"3{RUN_N}3", count=5)
    async with worker_here():
        for broadcast_id in (a, b, stranger):
            await queue.start_broadcast(broadcast_id)
        check("different numbers: both complete", await wait_for([a, b]))
        check("number outside the WABA: fails without sending", await wait_for([stranger], "FAILED", 10))
    check("different numbers: sends overlap in time", overlapping(stub, f"3{RUN_N}1", f"3{RUN_N}2"))
    check("different numbers: each sent from its own number",
          {stub.sent_from[p] for p in stub.ok if p.startswith(f"3{RUN_N}1")} == {NUMBER_A}
          and {stub.sent_from[p] for p in stub.ok if p.startswith(f"3{RUN_N}2")} == {NUMBER_B})
    check("number outside the WABA: nobody messaged", not any(p.startswith(f"3{RUN_N}3") for p, _, _ in stub.calls))


async def test_duplicate_starts(user_id, template_id, stub) -> None:
    x = await make_broadcast(user_id, template_id, NUMBER_A, f"4{RUN_N}1")
    async with worker_here():
        for _ in range(3):
            await queue.start_broadcast(x)
        check("duplicate starts: broadcast completes", await wait_for([x]))
        await queue.start_broadcast(x)  # a late one, after completion
        await asyncio.sleep(2)
    check("duplicate starts: every recipient sent exactly once", sent_once(stub, f"4{RUN_N}1"))


async def test_schedule_backoff_pause(user_id, template_id, stub) -> None:
    later = await make_broadcast(user_id, template_id, NUMBER_A, f"5{RUN_N}1", count=5,
                                 run_after=utcnow() + timedelta(hours=1))
    limited = await make_broadcast(user_id, template_id, NUMBER_B, f"5{RUN_N}2", count=5)
    stub.rate_limit_once.add(f"5{RUN_N}20002")
    paused = await make_broadcast(user_id, template_id, NUMBER_A, f"5{RUN_N}3")
    async with worker_here():
        for broadcast_id in (later, limited, paused):
            await queue.start_broadcast(broadcast_id)
        # Rate-limited: WAITING, retried two minutes later; Resume retries now.
        check("rate limit: backs off as WAITING", await wait_for([limited], "WAITING", 20))
        check("rate limit: retry is minutes away", (await state(limited))[0].run_after > utcnow() + timedelta(minutes=1))
        await sql("UPDATE broadcasts SET status = 'QUEUED', run_after = now() WHERE id = :b", b=limited)
        await queue.start_broadcast(limited, resume=True)
        check("rate limit: Resume finishes it", await wait_for([limited], seconds=20))
        check("rate limit: the throttled contact is sent once, later",
              stub.ok.count(f"5{RUN_N}20002") == 1 and sent_once(stub, f"5{RUN_N}2", 5))

        # Pause mid-send, as the controller does: the row first, then the signal.
        deadline = time.monotonic() + 20
        while not any(p.startswith(f"5{RUN_N}3") for p in stub.ok) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        await sql("UPDATE broadcasts SET status = 'PAUSED' WHERE id = :b", b=paused)
        await queue.signal_broadcast(paused, "pause")
        await asyncio.sleep(2)
        sent_while_paused = sum(p.startswith(f"5{RUN_N}3") for p in stub.ok)
        await asyncio.sleep(1)
        check("pause: stays PAUSED and stops sending", (await state(paused))[0].status == "PAUSED"
              and sum(p.startswith(f"5{RUN_N}3") for p in stub.ok) == sent_while_paused < RECIPIENTS)
        await sql("UPDATE broadcasts SET status = 'QUEUED', run_after = now() WHERE id = :b", b=paused)
        await queue.start_broadcast(paused, resume=True)
        check("resume: finishes", await wait_for([paused], seconds=30))
        check("resume: every recipient sent exactly once", sent_once(stub, f"5{RUN_N}3"))

        # Scheduled an hour out: nothing sent; cancelling ends it at once.
        check("schedule: still QUEUED, nothing sent", (await state(later))[0].status == "QUEUED"
              and not any(p.startswith(f"5{RUN_N}1") for p in stub.ok))
        await sql("UPDATE broadcasts SET status = 'CANCELLED' WHERE id = :b", b=later)
        await queue.signal_broadcast(later, "cancel")
        handle = temporal_client._client.get_workflow_handle(f"broadcast-{later}")
        await asyncio.wait_for(handle.result(), timeout=10)
        check("schedule: cancelled before its time, nobody messaged",
              (await state(later))[0].status == "CANCELLED" and not any(p.startswith(f"5{RUN_N}1") for p, _, _ in stub.calls))


async def template_event(event: str) -> None:
    """A message_template_status_update webhook for the seeded template, through the webhook worker."""
    from app.workers import webhook_worker

    raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": settings.meta_waba_id, "changes": [{
        "field": "message_template_status_update",
        "value": {"event": event, "message_template_id": f"meta-c-{RUN}", "reason": "NONE"}}]}]}).encode()
    envelope = {"id": str(uuid4()), "received_at": utcnow().isoformat(), "digest": hashlib.sha256(raw).hexdigest(),
                "body": base64.b64encode(raw).decode(), "waba": settings.meta_waba_id, "number": NUMBER_A}
    assert not await webhook_worker.process_batch([envelope])


async def test_template_reinstated(user_id, template_id, stub) -> None:
    prefix = f"8{RUN_N}1"
    paused = await make_broadcast(user_id, template_id, NUMBER_A, prefix)
    by_hand = await make_broadcast(user_id, template_id, NUMBER_B, f"8{RUN_N}2", count=5)
    await sql("UPDATE broadcasts SET status = 'PAUSED' WHERE id = :b", b=by_hand)
    async with worker_here():
        await queue.start_broadcast(paused)
        deadline = time.monotonic() + 20
        while not any(p.startswith(prefix) for p in stub.ok) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        stub.template_paused = True
        await template_event("PAUSED")
        check("template paused: broadcast PAUSED on 132015", await wait_for([paused], "PAUSED", 20))
        row = (await state(paused))[0]
        sent_before = sum(p.startswith(prefix) for p in stub.ok)
        check("template paused: records the code and says it resumes by itself",
              row.pause_code == 132015 and "resumes by itself" in (row.status_reason or "")
              and 0 < sent_before < RECIPIENTS)

        stub.template_paused = False
        await template_event("REINSTATED")
        check("template reinstated: the broadcast resumes and completes", await wait_for([paused], seconds=30))
        check("template reinstated: every recipient sent exactly once", sent_once(stub, prefix))
        by_hand_row = (await state(by_hand))[0]
        check("template reinstated: a broadcast paused by hand stays paused",
              by_hand_row.status == "PAUSED" and not any(p.startswith(f"8{RUN_N}2") for p, _, _ in stub.calls))

        # A 132015 pause landing just after an operator's pause doesn't turn theirs into one that resumes.
        await sender.save_status(by_hand, "PAUSED", "Meta paused this template", None, 132015)
        check("operator pause: a later 132015 pause leaves it alone", (await state(by_hand))[0].pause_code is None)
        check("12 hour limit: an operator's pause is never failed",
              not await sender.fail_template_paused(by_hand, "x") and (await state(by_hand))[0].status == "PAUSED")
        await sql("UPDATE broadcasts SET pause_code = 132015 WHERE id = :b", b=by_hand)
        failed = await sender.fail_template_paused(by_hand, "x")
        row = (await state(by_hand))[0]
        check("12 hour limit: the workflow's own 132015 pause is FAILED",
              failed and row.status == "FAILED" and row.pause_code is None and row.completed_at is not None)

        # The worker dies between committing the re-queue and waking the workflow: the sweep wakes it.
        from app.temporal.workers import flow_worker
        from app.workers import webhook_worker

        missed_prefix = f"8{RUN_N}3"
        missed = await make_broadcast(user_id, template_id, NUMBER_A, missed_prefix)
        await queue.start_broadcast(missed)
        deadline = time.monotonic() + 20
        while not any(p.startswith(missed_prefix) for p in stub.ok) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        stub.template_paused = True
        check("missed wake: PAUSED on 132015", await wait_for([missed], "PAUSED", 20))
        stub.template_paused = False
        wake, webhook_worker.start_broadcast = webhook_worker.start_broadcast, AsyncMock(return_value=True)
        try:
            await template_event("REINSTATED")
        finally:
            webhook_worker.start_broadcast = wake
        sent_before = sum(p.startswith(missed_prefix) for p in stub.ok)
        await asyncio.sleep(2)
        check("missed wake: re-queued but not sending without its signal",
              (await state(missed))[0].status == "QUEUED"
              and sum(p.startswith(missed_prefix) for p in stub.ok) == sent_before)
        await sql("UPDATE broadcasts SET run_after = now() - interval '2 minutes' WHERE id = :b", b=missed)
        await flow_worker.start_unfinished_broadcasts()
        check("missed wake: the sweep resumes it", await wait_for([missed], seconds=30))
        check("missed wake: every recipient sent exactly once", sent_once(stub, missed_prefix))


async def start_worker() -> subprocess.Popen:
    """A separate worker process with slow sends."""
    child = subprocess.Popen(
        [sys.executable, "-m", "tests.broadcasts.test_broadcast_worker", "worker"],
        env={**os.environ, "CONSUMER_TEST_RUN": RUN, "TEMPORAL_ADDRESS": settings.temporal_address},
    )
    await asyncio.sleep(3)  # let it connect and poll
    return child


async def until_mid_chunk(broadcast_id: int) -> None:
    """Wait until the worker has sent a chunk and is part-way into the next."""
    deadline = time.monotonic() + 30
    while (await state(broadcast_id))[1].get("SENT", 0) < 50 and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    while not (await state(broadcast_id))[0].in_flight and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.6)  # some of the chunk's sends have come back


async def test_crash_recovery(user_id, template_id, stub) -> None:
    prefix = f"6{RUN_N}1"
    x = await make_broadcast(user_id, template_id, NUMBER_A, prefix)
    child = await start_worker()
    try:
        await queue.start_broadcast(x)
        await until_mid_chunk(x)
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait()
    killed_at = time.monotonic()

    broadcast, counts = await state(x)
    killed_mid_chunk = len(broadcast.in_flight)
    reached_by_dead_worker = await reached(x)
    check("crash: worker killed mid-send leaves it SENDING", broadcast.status == "SENDING")
    check("crash: the taken chunk is left in flight", killed_mid_chunk > 0)

    async with worker_here():
        check("crash: another worker finishes it", await wait_for([x], seconds=90))
    recovered_after = time.monotonic() - killed_at
    check(f"crash: resumed after {recovered_after:.0f}s (heartbeat timeout 30s)", recovered_after < 50)
    resent = [p for p in stub.ok if p.startswith(prefix)]
    check("crash: nobody the dead worker sent or claimed was sent again",
          not set(resent) & reached_by_dead_worker
          and len(set(resent)) == len(resent) == RECIPIENTS - len(reached_by_dead_worker))
    check("crash: the dead worker's chunk is recorded UNKNOWN for an operator",
          (await state(x))[1].get("IN_FLIGHT", 0) == killed_mid_chunk and not (await state(x))[0].in_flight)


async def test_graceful_shutdown(user_id, template_id, stub) -> None:
    prefix = f"7{RUN_N}1"
    x = await make_broadcast(user_id, template_id, NUMBER_A, prefix)
    child = await start_worker()
    try:
        await queue.start_broadcast(x)
        await until_mid_chunk(x)
    finally:
        child.send_signal(signal.SIGTERM)
        child.wait(timeout=30)

    broadcast, counts = await state(x)
    check("shutdown: the cut-off chunk is handed back, not left in flight", not broadcast.in_flight)
    check("shutdown: only sends cut off mid-request are UNKNOWN",
          counts.get("SENT", 0) >= 50 and counts.get("IN_FLIGHT", 0) <= settings.broadcast_concurrency)
    reached_by_old_worker = await reached(x)
    started = time.monotonic()
    async with worker_here():
        check("shutdown: next worker finishes it without waiting for a timeout",
              await wait_for([x], seconds=20) and time.monotonic() - started < 20)
    resent = [p for p in stub.ok if p.startswith(prefix)]
    check("shutdown: nobody the old worker sent or claimed was sent again",
          not set(resent) & reached_by_old_worker and len(set(resent)) == len(resent))


async def test_dead_letter_and_temporal_down() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        channel = await connection.channel()
        dead = await channel.declare_queue(send_queue.DEAD_LETTER_QUEUE, durable=True)
        await dead.purge()
        await consumer.consume(connection, NUMBER_A)
        await send_queue.declare_send_queue(channel, NUMBER_A)
        for body in (b"not json", b'{"broadcast_id": 1}'):
            await channel.default_exchange.publish(aio_pika.Message(body), routing_key=send_queue.queue_name(NUMBER_A))
        await asyncio.sleep(1)
        bodies = []
        while message := await dead.get(timeout=5, fail=False):
            bodies.append(message.body)
            await message.ack()
        check("unreadable and stale broadcast jobs are dead-lettered", bodies == [b"not json", b'{"broadcast_id": 1}'])
    finally:
        await connection.close()

    client, temporal_client._client = temporal_client._client, None
    address, settings.temporal_address = settings.temporal_address, "localhost:1"
    check("Temporal down: start returns False instead of raising", not await queue.start_broadcast(1))
    temporal_client._client, settings.temporal_address = client, address


async def cleanup(user_id: int) -> None:
    await sql("DELETE FROM broadcasts WHERE owner_id = :u", u=user_id)
    from app.core.db import engine

    async with engine.connect() as conn:
        uploads = (await conn.execute(sql_text("SELECT id FROM uploads WHERE uploaded_by = :u"), {"u": user_id})).scalars().all()
    for upload_id in uploads:
        await audience.drop(upload_id)
    await sql("DELETE FROM uploads WHERE uploaded_by = :u", u=user_id)
    await sql("DELETE FROM contacts WHERE created_by = :u", u=user_id)
    await sql("DELETE FROM templates WHERE owner_id = :u", u=user_id)
    await sql("DELETE FROM users WHERE id = :u", u=user_id)
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    async with connection:
        channel = await connection.channel()
        for number in (NUMBER_A, NUMBER_B, f"pnid-x-{RUN}"):
            await channel.queue_delete(send_queue.queue_name(number))


async def worker() -> None:
    """The crash-test child: a real Temporal worker with slow sends, stopped by SIGKILL or
    (gracefully, as docker stop would) SIGTERM."""
    configure()

    async def slow_send(*, to, **_):
        await asyncio.sleep(0.5)
        return {"messages": [{"id": f"wamid.{RUN}.{uuid4().hex}"}]}

    whatsapp.send_template_message = slow_send
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    async with Worker(await temporal_client.get_client(), task_queue=QUEUE,
                      workflows=[BroadcastWorkflow], activities=ACTIVITIES):
        await stop.wait()


async def main() -> int:
    configure()
    from app.core.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db rabbitmq redis clickhouse")
        return 0
    env = await WorkflowEnvironment.start_local()
    temporal_client._client = env.client
    settings.temporal_address = env.client.service_client.config.target_host
    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    await clickhouse.execute(f"CREATE DATABASE {CH_DB}")
    clickhouse.DATABASE = CH_DB
    assert await clickhouse.init_clickhouse()
    user_id, template_id = await seed()
    stub = SendStub()
    original_send, whatsapp.send_template_message = whatsapp.send_template_message, stub.send

    # The WABA "contains" A and B; any other number is refused, as Meta would.
    async def validate(*, access_token, waba_id, phone_number_id):
        if phone_number_id not in (NUMBER_A, NUMBER_B):
            raise whatsapp.MetaApiError(400, {"error": {"code": 100, "message": "not in this WABA"}})
        return {"id": phone_number_id}

    whatsapp_connection.validate_credentials = validate
    try:
        await test_same_number(user_id, template_id, stub)
        await test_different_numbers(user_id, template_id, stub)
        await test_duplicate_starts(user_id, template_id, stub)
        await test_schedule_backoff_pause(user_id, template_id, stub)
        await test_template_reinstated(user_id, template_id, stub)
        await test_crash_recovery(user_id, template_id, stub)
        await test_graceful_shutdown(user_id, template_id, stub)
        await test_dead_letter_and_temporal_down()
    finally:
        whatsapp.send_template_message = original_send
        await send_queue.close()
        await env.shutdown()
        await cleanup(user_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    print(f"\nbroadcast worker: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    else:
        sys.exit(asyncio.run(main()))
