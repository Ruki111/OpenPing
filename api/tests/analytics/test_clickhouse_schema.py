"""Check schema persistence and idempotency; drops/recreates its own openping_tests ClickHouse
database. Run: .venv/bin/python -m tests.analytics.test_clickhouse_schema."""

import asyncio

from app.core import clickhouse
from app.repositories import reports
from app.core.settings import settings

# IDs: a broadcast and its contacts.
B, C3, C4, C5 = (f"00000000-0000-7000-8000-{n:012d}" for n in (2, 3, 4, 5))

ROW = {
    "broadcast_id": B, "contact_id": C3, "phone_number_id": "pnid",
    "message_id": "wamid.test", "status": "DELIVERED", "status_rank": 3, "source": "webhook",
    "event_ts": "2026-10-19 10:00:00.000", "received_ts": "2026-10-19 10:00:01.000",
    "error_code": None, "error": None, "pricing_category": None,
}


async def scalar(sql: str) -> str:
    return (await clickhouse.execute(sql)).strip()


async def main() -> None:
    clickhouse.DATABASE = "default"
    await clickhouse.execute("DROP DATABASE IF EXISTS openping_tests")
    await clickhouse.execute("CREATE DATABASE openping_tests")
    clickhouse.DATABASE = "openping_tests"

    # A database from the send-list design: its tables are retired, and its
    # recipient-keyed message_events is kept aside, not dropped.
    await clickhouse.execute("CREATE TABLE message_events (recipient_id UInt64) ENGINE = MergeTree ORDER BY recipient_id")
    await clickhouse.execute("INSERT INTO message_events VALUES (7)")
    await clickhouse.execute("CREATE TABLE message_statuses (message_id String) ENGINE = MergeTree ORDER BY message_id")
    await clickhouse.execute("CREATE TABLE recipient_state (recipient_id UInt64) ENGINE = MergeTree ORDER BY recipient_id")
    assert await clickhouse.init_clickhouse() is True
    tables = (await scalar("SELECT groupArray(name) FROM (SELECT name FROM system.tables "
                           "WHERE database = 'openping_tests' ORDER BY name)"))
    assert tables == "['inbox_content','inbox_events','inbox_template_usage','message_events','message_events_v1']", tables
    assert await scalar("SELECT count() FROM message_events_v1") == "1"

    engine, sorting_key = (
        await scalar(
            "SELECT engine, sorting_key FROM system.tables "
            "WHERE database = 'openping_tests' AND name = 'message_events'"
        )
    ).replace("\\'", "'").split("\t")  # TSV escapes the quotes
    assert engine == "ReplacingMergeTree", engine
    assert sorting_key == "broadcast_id, contact_id, status, event_ts, ifNull(message_id, '')", sorting_key
    ddl = await scalar("SHOW CREATE TABLE message_events")
    assert "TTL toDateTime(received_ts) + toIntervalMonth(13)" in ddl, ddl

    # The same event written twice, as a Meta duplicate would.
    await clickhouse.insert("message_events", [ROW, ROW])

    # Restart: schema creation runs again and must keep the data.
    assert await clickhouse.init_clickhouse() is True
    assert await clickhouse.init_clickhouse() is True
    assert await scalar("SELECT count() FROM message_events FINAL") == "1"

    # Later and earlier statuses: the strongest wins, in whatever order.
    later = {**ROW, "status": "READ", "status_rank": 4, "event_ts": "2026-10-19 10:05:00.000"}
    late_sent = {**ROW, "status": "SENT", "status_rank": 1, "event_ts": "2026-10-19 09:59:00.000"}
    await clickhouse.insert("message_events", [later, late_sent])
    assert await reports.counts([B]) == {B: {"READ": 1}}
    # An UNKNOWN never outranks anything, and is counted when it's all there is.
    unknown = {**ROW, "contact_id": C4, "status": "UNKNOWN", "status_rank": 0, "message_id": None}
    await clickhouse.insert("message_events", [unknown, {**ROW, "status": "UNKNOWN", "status_rank": 0}])
    assert await reports.counts([B]) == {B: {"READ": 1, "IN_FLIGHT": 1}}
    assert await reports.unknown_contacts(B, limit=10) == [C4]
    # An ancient Meta timestamp must not expire the row: retention is by
    # receive time.
    await clickhouse.insert("message_events", [{**ROW, "contact_id": C5, "event_ts": "1970-01-01 00:00:01.000"}])
    assert await scalar(f"SELECT count() FROM message_events WHERE contact_id = '{C5}'") == "1"

    # Statuses without callback data share broadcast "": different messages
    # with the same status and time must stay apart.
    stray = {**ROW, "broadcast_id": "", "contact_id": ""}
    await clickhouse.insert("message_events", [stray, {**stray, "message_id": "wamid.other"}])
    await clickhouse.execute("OPTIMIZE TABLE message_events FINAL")
    assert await scalar("SELECT count() FROM message_events WHERE broadcast_id = ''") == "2"

    # ClickHouse down must not stop the API from starting.
    real_url = settings.clickhouse_url
    settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
    try:
        assert await clickhouse.init_clickhouse() is False
    finally:
        settings.clickhouse_url = real_url

    clickhouse.DATABASE = "default"
    await clickhouse.execute("DROP DATABASE openping_tests")
    print("clickhouse schema: all checks passed")


if __name__ == "__main__":
    asyncio.run(main())
