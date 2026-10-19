"""ClickHouse over its HTTP interface. See docs/Messaging/clickhouse-decision.md."""

import json
import logging
from datetime import datetime, timezone

import httpx

from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

# Created by the container's CLICKHOUSE_DB; see docker-compose.yml.
DATABASE = "openping"

# Append-only: rows are never updated. A recipient's status is its highest
# status_rank (modules/analytics/model.py RANKS). The sort
# key is the event's identity, so a row written twice collapses on merge.
# IF NOT EXISTS keeps this safe on every start; schema changes must be
# additive ALTERs, never a drop and recreate.
_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS message_events (
        owner_id         UInt64,
        broadcast_id     UInt64,
        recipient_id     UInt64,
        phone_number_id  LowCardinality(String),
        template_name    LowCardinality(String),
        phone            String,
        message_id       Nullable(String),
        status           LowCardinality(String),
        status_rank      UInt8,
        source           LowCardinality(String),
        event_ts         DateTime64(3, 'UTC'),
        received_ts      DateTime64(3, 'UTC'),
        error_code       Nullable(UInt32),
        error            Nullable(String),
        pricing_category LowCardinality(Nullable(String))
    ) ENGINE = ReplacingMergeTree
    PARTITION BY toYYYYMM(event_ts)
    ORDER BY (owner_id, broadcast_id, recipient_id, status, event_ts)
    TTL toDateTime(received_ts) + INTERVAL 13 MONTH
    """,
    # The recipient's name as the broadcast recorded it, so lists and exports
    # still read correctly once close-out deletes the PostgreSQL rows.
    "ALTER TABLE message_events ADD COLUMN IF NOT EXISTS name String DEFAULT '' AFTER phone",
    # last_event_ts is when the newest event was received (it only drives
    # the TTL). One row per recipient after merges, so a campaign's counts read
    # thousands of times fewer rows than reducing message_events. `state` is
    # max()-able: rank * 4 keeps delivery.py's order, and the rank-0 statuses
    # get their own values. max() is order- and duplicate-insensitive, so
    # late and repeated events can't move it backwards.
    """
    CREATE TABLE IF NOT EXISTS recipient_state (
        owner_id      UInt64,
        broadcast_id  UInt64,
        recipient_id  UInt64,
        state         SimpleAggregateFunction(max, UInt8),
        last_event_ts SimpleAggregateFunction(max, DateTime64(3, 'UTC'))
    ) ENGINE = AggregatingMergeTree
    ORDER BY (owner_id, broadcast_id, recipient_id)
    TTL toDateTime(last_event_ts) + INTERVAL 13 MONTH
    """,
    """
    CREATE MATERIALIZED VIEW IF NOT EXISTS recipient_state_mv TO recipient_state AS
    SELECT owner_id, broadcast_id, recipient_id,
           multiIf(status_rank > 0, status_rank * 4,
                   status = 'SKIPPED', 2, status = 'UNKNOWN', 1, 0) AS state,
           received_ts AS last_event_ts
    FROM message_events
    """,
    # Every Meta status webhook as received, keyed by wamid. A status is also
    # written to message_events once its recipient is known, which is what
    # reports read; this table is the record of what Meta sent, and where the
    # sender finds statuses that beat it to the wamid. Retention follows our
    # receive time: a bad or ancient Meta timestamp must not expire a row the
    # moment it is inserted. See docs/Messaging/clickhouse-only-messages.md.
    """
    CREATE TABLE IF NOT EXISTS message_statuses (
        waba_id          LowCardinality(String),
        phone_number_id  LowCardinality(String),
        message_id       String,
        status           LowCardinality(String),
        status_rank      UInt8,
        event_ts         DateTime64(3, 'UTC'),
        received_ts      DateTime64(3, 'UTC'),
        error_code       Nullable(UInt32),
        error            Nullable(String),
        pricing_category LowCardinality(Nullable(String))
    ) ENGINE = ReplacingMergeTree
    PARTITION BY toYYYYMM(received_ts)
    ORDER BY (message_id, status, event_ts)
    TTL toDateTime(received_ts) + INTERVAL 13 MONTH
    """,
)

# recipient_state.state -> the recipient status names of GET /broadcasts/{id}.
STATES = {0: "PENDING", 1: "IN_FLIGHT", 2: "SKIPPED", 4: "SENT", 8: "FAILED", 12: "DELIVERED", 16: "READ"}

# The view only sees inserts made after it exists. Fill it from history once;
# re-running is harmless because state is a max().
_POPULATE = """
    INSERT INTO recipient_state
    SELECT owner_id, broadcast_id, recipient_id,
           multiIf(status_rank > 0, status_rank * 4,
                   status = 'SKIPPED', 2, status = 'UNKNOWN', 1, 0),
           received_ts
    FROM message_events
"""


async def execute(
    sql: str, *, content: str | None = None, timeout: float = 10, params: dict | None = None
) -> str:
    """Run one statement. `content`, if given, is sent after it (INSERT data).

    `params` fill typed placeholders such as {owner:UInt64}; values never
    go into the SQL text.
    """
    params = {"database": DATABASE, **{f"param_{k}": v for k, v in (params or {}).items()}}
    if content is None:
        body = sql
    else:
        params["query"] = sql
        body = content
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(settings.clickhouse_url, params=params, content=body)
    if response.status_code != 200:
        raise RuntimeError(f"ClickHouse {response.status_code}: {response.text.strip()[:500]}")
    return response.text


def timestamp(value: datetime) -> str:
    """DateTime64(3, 'UTC') text: UTC, millisecond precision."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


async def insert(table: str, rows: list[dict], *, timeout: float = 10) -> None:
    """Append rows. Safe to repeat: a duplicate never changes a status."""
    if rows:
        await execute(
            f"INSERT INTO {table} FORMAT JSONEachRow",
            content="\n".join(json.dumps(row, default=timestamp) for row in rows),
            timeout=timeout,
        )


async def init_clickhouse() -> bool:
    """Create missing tables. False if ClickHouse is unreachable.

    Not fatal: sending must not depend on analytics. Whatever writes to
    ClickHouse calls this again before its first insert.
    """
    try:
        for statement in _SCHEMA:
            await execute(statement)
        # Expire by our receive time, as message_statuses does: Meta's
        # timestamp can be anything. Checked first, since MODIFY TTL rewrites
        # every part.
        ddl = await execute("SHOW CREATE TABLE message_events")
        if "TTL toDateTime(received_ts)" not in ddl:
            await execute("ALTER TABLE message_events MODIFY TTL toDateTime(received_ts) + INTERVAL 13 MONTH", timeout=600)
        empty = (await execute("SELECT count() FROM recipient_state")).strip() == "0"
        if empty and (await execute("SELECT count() FROM message_events")).strip() != "0":
            await execute(_POPULATE, timeout=600)
            logger.info("Filled recipient_state from existing message_events")
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse schema not created: %s", error)
        return False
    return True
