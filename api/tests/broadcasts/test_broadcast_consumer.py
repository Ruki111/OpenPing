"""End-to-end checks of the RabbitMQ broadcast path, against real Postgres and
RabbitMQ, with only the Graph send stubbed.

Covers: two broadcasts on one number never send at the same time (through
RabbitMQ with two competing workers, and through the PostgreSQL claim alone);
two numbers send in parallel; duplicate jobs never resend; a worker killed
with SIGKILL mid-send is recovered without resending anyone; scheduled
broadcasts and rate-limit backoffs go through the scheduler; unreadable jobs
are dead-lettered; a dead broker does not fail publishing loudly.

    docker compose up -d db rabbitmq
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python -m tests.broadcasts.test_broadcast_consumer

Refuses any database but openping_tests: its worker process runs the real
consume loop, which would pick up any unfinished broadcast it finds.

Rows and queues it creates are removed at the end.
"""

import asyncio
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

from modules.analytics import clickhouse_service as clickhouse, reports_service as reports
from modules.auth.security_utility import hash_password
from modules.broadcasts import consumer_service as consumer, queue_service as queue, sender_service as sender
from modules.broadcasts.model import Broadcast
from modules.uploads import audience_service as audience
from modules.uploads.model import Upload
from modules.environment_variable_settings import settings
from modules.templates.model import Template, utcnow
from modules.user.model import User
from modules.user_roles.service import get_or_create_admin_role
from modules.whatsapp import client_service as whatsapp
from modules.whatsapp import connection_service as whatsapp_connection

RUN = os.environ.get("CONSUMER_TEST_RUN") or uuid4().hex[:8]
# Phone prefixes must be digits: numbers are stored as digits, and unique.
RUN_N = f"{int(RUN, 16) % 10**6:06d}"
NUMBER_A = f"pnid-a-{RUN}"
NUMBER_B = f"pnid-b-{RUN}"
# Sends take long enough that overlapping broadcasts would be visible.
SEND_SECONDS = 0.03
RECIPIENTS = 120  # three chunks of 50 (sender._CHUNK is set to 50 below)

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

    async def send(self, *, to, phone_number_id=None, **_):
        start = time.monotonic()
        await asyncio.sleep(SEND_SECONDS)
        self.calls.append((to, start, time.monotonic()))
        self.sent_from[to] = phone_number_id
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
    from modules.whatsapp import connection_service as connections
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
    from modules.db.session import engine

    async with AsyncSession(engine) as session:
        role = await get_or_create_admin_role(session)
        user = User(
            first_name="Consumer", last_name="Tester",
            phone={"country_code": "+91", "number": "9999999999"},
            org_name="OpenPing Tests",
            address={"country": "IN", "postal_code": "560001", "address_line_1": "1 Test St"},
            email=f"consumer-tests-{RUN}@openping.local",
            password=hash_password(secrets.token_urlsafe(16)), role_id=role.id,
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
    from modules.db.session import engine

    async with AsyncSession(engine) as session:
        upload = Upload(file_name=prefix, uploaded_by=user_id, status="DONE", rows_done=count, contacts=count)
        session.add(upload)
        await session.flush()
        upload_id = upload.id
        made = (await session.execute(sql_text("""
            INSERT INTO contacts (name, phone, created_by)
            SELECT 'Person ' || i, jsonb_build_object('country_code', '', 'number', :prefix || lpad(i::text, 4, '0')), :u
            FROM generate_series(0, :n - 1) i
            RETURNING id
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
    from modules.db.session import engine

    async with AsyncSession(engine) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
    found = (await reports.counts([broadcast_id])).get(broadcast_id, {})
    return broadcast, reports.with_pending(found, broadcast.total)


async def reached(broadcast_id: int) -> set[str]:
    """Phones a worker may have sent to: any with a row in ClickHouse, and
    the chunk in flight."""
    from modules.db.session import engine

    broadcast, _ = await state(broadcast_id)
    async with engine.connect() as conn:
        ids = await audience.page(broadcast.upload_id, limit=10**6)
        recorded = set(await reports.states(broadcast_id, ids)) | set(broadcast.in_flight)
        return {r[0] for r in (await conn.execute(sql_text(
            "SELECT phone_digits FROM contacts WHERE id = ANY(:ids)"), {"ids": list(recorded)})).all()}


async def wait_for(broadcast_ids, status="COMPLETED", seconds=60) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        rows = [(await state(b))[0] for b in broadcast_ids]
        if all(r.status == status for r in rows) and (status != "QUEUED" or all(r.run_after > utcnow() + timedelta(minutes=1) for r in rows)):
            return True
        await consumer.publish_due()  # bounded turns are republished by the production scheduler
        await asyncio.sleep(0.1)
    return False


async def tick_until(broadcast_ids, seconds=60) -> bool:
    """wait_for, while ticking the scheduler the way run_forever does."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if all([(await state(b))[0].status == "COMPLETED" for b in broadcast_ids]):
            return True
        await consumer.publish_due()
        await asyncio.sleep(0.5)
    return False


async def sql(statement: str, **params) -> None:
    from modules.db.session import engine

    async with engine.begin() as conn:
        await conn.execute(sql_text(statement), params)


def sent_once(stub: SendStub, prefix: str, count: int = RECIPIENTS) -> bool:
    phones = [p for p in stub.ok if p.startswith(prefix)]
    return len(phones) == count and len(set(phones)) == count


async def test_same_number(user_id, template_id, stub) -> None:
    # Two "processes": two connections competing for the same queue. Single
    # active consumer must give the queue to one of them only.
    x = await make_broadcast(user_id, template_id, NUMBER_A, f"1{RUN_N}1")
    y = await make_broadcast(user_id, template_id, NUMBER_A, f"1{RUN_N}2")
    workers = [await aio_pika.connect_robust(settings.rabbitmq_url) for _ in range(2)]
    try:
        for connection in workers:
            await consumer.consume(connection, NUMBER_A)
        await queue.publish_broadcast(x, NUMBER_A)
        await queue.publish_broadcast(y, NUMBER_A)
        check("same number: both broadcasts complete", await wait_for([x, y]))
    finally:
        for connection in workers:
            await connection.close()
    (xs, xe), (ys, ye) = stub.window(f"1{RUN_N}1"), stub.window(f"1{RUN_N}2")
    check("same number: sends never overlap", xe <= ys or ye <= xs)
    check("same number: every recipient sent exactly once",
          sent_once(stub, f"1{RUN_N}1") and sent_once(stub, f"1{RUN_N}2"))


async def test_same_number_postgres_only(user_id, template_id, stub) -> None:
    # Bypass RabbitMQ entirely: the PostgreSQL claim must still refuse the
    # second broadcast while the first holds the number.
    x = await make_broadcast(user_id, template_id, NUMBER_A, f"2{RUN_N}1")
    y = await make_broadcast(user_id, template_id, NUMBER_A, f"2{RUN_N}2")
    await asyncio.gather(sender.run_broadcast(x), sender.run_broadcast(y))
    statuses = sorted([(await state(x))[0].status, (await state(y))[0].status])
    check("postgres claim: one ran, the other stayed QUEUED", statuses == ["COMPLETED", "QUEUED"])
    loser = x if (await state(x))[0].status == "QUEUED" else y
    await sender.run_broadcast(loser)
    check("postgres claim: the waiting one runs once the number is free",
          (await state(loser))[0].status == "COMPLETED")


async def test_different_numbers(user_id, template_id, stub) -> None:
    # NUMBER_A is connected; NUMBER_B is another number in the same WABA.
    a = await make_broadcast(user_id, template_id, NUMBER_A, f"3{RUN_N}1")
    b = await make_broadcast(user_id, template_id, NUMBER_B, f"3{RUN_N}2")
    stranger = await make_broadcast(user_id, template_id, f"pnid-x-{RUN}", f"3{RUN_N}3", count=5)
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        for number in (NUMBER_A, NUMBER_B, f"pnid-x-{RUN}"):
            await consumer.consume(connection, number)
        for broadcast_id, number in ((a, NUMBER_A), (b, NUMBER_B), (stranger, f"pnid-x-{RUN}")):
            await queue.publish_broadcast(broadcast_id, number)
        check("different numbers: both complete", await wait_for([a, b]))
        check("number outside the WABA: fails without sending", await wait_for([stranger], "FAILED", 10))
    finally:
        await connection.close()
    (as_, ae), (bs, be) = stub.window(f"3{RUN_N}1"), stub.window(f"3{RUN_N}2")
    check("different numbers: sends overlap in time", as_ < be and bs < ae)
    check("different numbers: each sent from its own number",
          {stub.sent_from[p] for p in stub.ok if p.startswith(f"3{RUN_N}1")} == {NUMBER_A}
          and {stub.sent_from[p] for p in stub.ok if p.startswith(f"3{RUN_N}2")} == {NUMBER_B})
    check("number outside the WABA: nobody messaged", not any(p.startswith(f"3{RUN_N}3") for p, _, _ in stub.calls))

async def test_duplicate_jobs(user_id, template_id, stub) -> None:
    x = await make_broadcast(user_id, template_id, NUMBER_A, f"4{RUN_N}1")
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        await consumer.consume(connection, NUMBER_A)
        for _ in range(3):
            await queue.publish_broadcast(x, NUMBER_A)
        check("duplicate jobs: broadcast completes", await wait_for([x]))
        await asyncio.sleep(1)  # let the two extra jobs be consumed
        # Same again after completion: a late duplicate must also be a no-op.
        await queue.publish_broadcast(x, NUMBER_A)
        await asyncio.sleep(1)
        declared = await (await connection.channel()).declare_queue(
            queue.queue_name(NUMBER_A), durable=True, arguments=queue.QUEUE_ARGUMENTS
        )
        check("duplicate jobs: all consumed", declared.declaration_result.message_count == 0)
    finally:
        await connection.close()
    check("duplicate jobs: every recipient sent exactly once", sent_once(stub, f"4{RUN_N}1"))


async def test_scheduler(user_id, template_id, stub) -> None:
    later = await make_broadcast(user_id, template_id, NUMBER_A, f"5{RUN_N}1",
                                 count=5, run_after=utcnow() + timedelta(hours=1))
    limited = await make_broadcast(user_id, template_id, NUMBER_A, f"5{RUN_N}2", count=60)
    stub.rate_limit_once.add(f"5{RUN_N}2{55:04d}")  # in the second chunk
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        await consumer.consume(connection, NUMBER_A)

        await consumer.publish_due()
        check("scheduler: future broadcast not published", (await state(later))[0].published_at is None)
        check("scheduler: due broadcast published", (await state(limited))[0].published_at is not None)
        check("scheduler: rate limit puts it back to QUEUED", await wait_for([limited], "QUEUED", 30)
              and (await state(limited))[0].run_after > utcnow() + timedelta(minutes=1))
        check("rate limit: the number stays held", (await state(limited))[0].sender_hold)
        published = (await state(limited))[0].published_at
        await consumer.publish_due()
        check("scheduler: backoff not republished early", (await state(limited))[0].published_at == published)

        # A broadcast queued behind the throttled one must not start during
        # its backoff, and its no-op job is marked for a prompt republish.
        behind = await make_broadcast(user_id, template_id, NUMBER_A, f"5{RUN_N}3", count=20)
        await queue.publish_broadcast(behind, NUMBER_A)
        await asyncio.sleep(1.5)
        broadcast, counts = await state(behind)
        check("rate limit: the next broadcast waits during the backoff",
              broadcast.status == "QUEUED" and counts == {"PENDING": 20})
        check("busy number: skipped job is marked for the next tick", broadcast.published_at is None)

        # The backoff ends (time passes for the throttled one only).
        await sql("UPDATE broadcasts SET run_after = now() - interval '1 second' WHERE id IN (:a, :b)",
                  a=later, b=limited)
        await consumer.publish_due()
        check("scheduler: everything due completes", await tick_until([later, limited, behind]))
        published = (await state(limited))[0].published_at
        await consumer.publish_due()
        check("scheduler: completed broadcast not republished", (await state(limited))[0].published_at == published)
    finally:
        await connection.close()
    check("scheduler: rate-limited recipient sent once after backoff", sent_once(stub, f"5{RUN_N}2", 60))
    resumed_end = stub.window(f"5{RUN_N}2")[1]
    check("rate limit: the throttled broadcast finished before the next one started",
          resumed_end <= stub.window(f"5{RUN_N}3")[0])

async def start_worker() -> subprocess.Popen:
    """A separate worker process running the real consume + scheduler loop."""
    child = subprocess.Popen(
        [sys.executable, "-m", "tests.broadcasts.test_broadcast_consumer", "worker"],
        env={**os.environ, "CONSUMER_TEST_RUN": RUN},
    )
    await asyncio.sleep(3)  # let it connect and consume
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
        await queue.publish_broadcast(x, NUMBER_A)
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

    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        await consumer.consume(connection, NUMBER_A)
        await asyncio.sleep(2)  # the redelivered job arrives and no-ops
        check("crash: redelivery does not steal a live lease", (await state(x))[0].status == "SENDING")
        # Real time, no backdating: tick the scheduler like run_forever does.
        while (await state(x))[0].status != "COMPLETED" and time.monotonic() - killed_at < 120:
            await consumer.publish_due()
            await asyncio.sleep(1)
        recovered_after = time.monotonic() - killed_at
        check(f"crash: resumed by another worker after {recovered_after:.0f}s (lease 60s + one tick)",
              (await state(x))[0].status == "COMPLETED" and recovered_after < 60 + consumer.SCHEDULER_SECONDS + 10)
    finally:
        await connection.close()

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
        await queue.publish_broadcast(x, NUMBER_A)
        await until_mid_chunk(x)
    finally:
        child.send_signal(signal.SIGTERM)
        child.wait(timeout=30)

    broadcast, counts = await state(x)
    check("shutdown: broadcast handed back as QUEUED at once", broadcast.status == "QUEUED")
    check("shutdown: only sends cut off mid-request stay IN_FLIGHT",
          0 < counts.get("SENT", 0) and counts.get("IN_FLIGHT", 0) <= settings.broadcast_concurrency
          and counts.get("SENT", 0) >= 50)
    reached_by_old_worker = await reached(x)

    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    started = time.monotonic()
    try:
        await consumer.consume(connection, NUMBER_A)
        # The unacked job is redelivered on its own; no scheduler, no lease.
        check("shutdown: next worker finishes it without waiting for a lease", await wait_for([x], seconds=20)
              and time.monotonic() - started < 20)
    finally:
        await connection.close()
    resent = [p for p in stub.ok if p.startswith(prefix)]
    check("shutdown: nobody the old worker sent or claimed was sent again",
          not set(resent) & reached_by_old_worker and len(set(resent)) == len(resent))


async def test_backfill(user_id, template_id) -> None:
    legacy = await make_broadcast(user_id, template_id, None, f"8{RUN_N}1", count=1,
                                  run_after=utcnow() + timedelta(days=1))
    from modules.db.session import engine

    async with AsyncSession(engine) as session:
        await sender.backfill_sender_numbers(session)
    check("legacy broadcast gets the connected number", (await state(legacy))[0].phone_number_id == NUMBER_A)

async def test_dead_letter_and_broker_down() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        channel = await connection.channel()
        dead = await channel.declare_queue(queue.DEAD_LETTER_QUEUE, durable=True)
        await dead.purge()
        await consumer.consume(connection, NUMBER_A)
        await queue.declare_send_queue(channel, NUMBER_A)
        await channel.default_exchange.publish(
            aio_pika.Message(b"not json"), routing_key=queue.queue_name(NUMBER_A)
        )
        await asyncio.sleep(1)
        message = await dead.get(timeout=5, fail=False)
        check("unreadable job is dead-lettered", message is not None and message.body == b"not json")
        if message:
            await message.ack()
    finally:
        await connection.close()

    check("no sending number: not published", not await queue.publish_broadcast(1, ""))
    url, settings.rabbitmq_url = settings.rabbitmq_url, "amqp://openping:openping@localhost:1/"
    await queue.close()
    check("broker down: publish returns False instead of raising", not await queue.publish_broadcast(1, NUMBER_A))
    settings.rabbitmq_url = url
    await queue.close()


async def cleanup(user_id: int) -> None:
    await sql("DELETE FROM broadcasts WHERE owner_id = :u", u=user_id)
    from modules.db.session import engine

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
            await channel.queue_delete(queue.queue_name(number))


async def worker() -> None:
    """The crash-test child: the real run_forever loop with slow sends,
    stopped by SIGKILL or (gracefully, as uvicorn would) SIGTERM."""
    configure()

    async def slow_send(*, to, **_):
        await asyncio.sleep(0.5)
        return {"messages": [{"id": f"wamid.{RUN}.{uuid4().hex}"}]}

    whatsapp.send_template_message = slow_send
    task = asyncio.create_task(consumer.run_forever())
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass

async def main() -> int:
    configure()
    from modules.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db rabbitmq")
        return 0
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
        await test_same_number_postgres_only(user_id, template_id, stub)
        await test_different_numbers(user_id, template_id, stub)
        await test_duplicate_jobs(user_id, template_id, stub)
        await test_scheduler(user_id, template_id, stub)
        await test_crash_recovery(user_id, template_id, stub)
        await test_graceful_shutdown(user_id, template_id, stub)
        await test_backfill(user_id, template_id)
        await test_dead_letter_and_broker_down()
    finally:
        whatsapp.send_template_message = original_send
        await queue.close()
        await cleanup(user_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    print(f"\nbroadcast consumer: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    else:
        sys.exit(asyncio.run(main()))
