"""message_events is created at startup and survives restarts.

Runs against the ClickHouse from docker-compose.yml, in its own
openping_tests database, which it drops and recreates.

    cd api && .venv/bin/python test_clickhouse_schema.py
"""

import asyncio
import json

from modules.analytics import clickhouse
from modules.environment_variable_settings import settings

ROW = {
    "owner_id": 1, "broadcast_id": 2, "recipient_id": 3,
    "phone_number_id": "pnid", "template_name": "hello_world", "phone": "910000000000",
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

    # First start creates the table with the agreed engine, key and TTL.
    assert await clickhouse.init_clickhouse() is True
    engine, sorting_key = (
        await scalar(
            "SELECT engine, sorting_key FROM system.tables "
            "WHERE database = 'openping_tests' AND name = 'message_events'"
        )
    ).split("\t")
    assert engine == "ReplacingMergeTree", engine
    assert sorting_key == "owner_id, broadcast_id, recipient_id, status, event_ts", sorting_key
    ddl = await scalar("SHOW CREATE TABLE message_events")
    assert "TTL toDateTime(received_ts) + toIntervalMonth(13)" in ddl, ddl

    # The same event written twice, as a relay replay or Meta duplicate would.
    rows = "\n".join([json.dumps(ROW)] * 2)
    await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=rows)

    # Restart: schema creation runs again and must keep the data.
    assert await clickhouse.init_clickhouse() is True
    assert await clickhouse.init_clickhouse() is True
    assert await scalar("SELECT count() FROM message_events FINAL") == "1"

    # A later status for the same recipient is a new row, not a duplicate.
    later = {**ROW, "status": "READ", "status_rank": 4, "event_ts": "2026-10-19 10:05:00.000"}
    await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=json.dumps(later))
    await clickhouse.execute("OPTIMIZE TABLE message_events FINAL")
    assert await scalar("SELECT count() FROM message_events") == "2"
    assert await scalar(
        "SELECT argMax(status, status_rank) FROM message_events GROUP BY recipient_id"
    ) == "READ"

    # Meta statuses as received, keyed by wamid; an ancient Meta timestamp
    # must not expire the row on insert (retention is by receive time).
    assert await scalar(
        "SELECT sorting_key FROM system.tables WHERE database = 'openping_tests' AND name = 'message_statuses'"
    ) == "message_id, status, event_ts"
    status = {
        "waba_id": "waba", "phone_number_id": "pnid", "message_id": "wamid.status",
        "status": "DELIVERED", "status_rank": 3, "event_ts": "1970-01-01 00:00:01.000",
        "received_ts": "2026-10-19 10:00:01.000", "error_code": None, "error": None, "pricing_category": None,
    }
    await clickhouse.insert("message_statuses", [status, status])
    await clickhouse.execute("OPTIMIZE TABLE message_statuses FINAL")
    assert await scalar("SELECT count() FROM message_statuses WHERE message_id = 'wamid.status'") == "1"

    # An existing message_events still expiring by event_ts is switched over.
    await clickhouse.execute("ALTER TABLE message_events MODIFY TTL toDateTime(event_ts) + INTERVAL 13 MONTH")
    assert await clickhouse.init_clickhouse() is True
    assert "TTL toDateTime(received_ts)" in await scalar("SHOW CREATE TABLE message_events")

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
