"""ClickHouse over its HTTP interface. See docs/Messaging/clickhouse-decision.md."""

import json
import logging
from datetime import datetime, timezone

import httpx

from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

# Created by the container's CLICKHOUSE_DB; see docker-compose.yml.
DATABASE = "openping"

# Append-only: rows are never updated. One row per thing that happened to a
# message: the sender's outcome or a Meta status. A contact's status in a
# broadcast is its strongest row (STATE below), so repeated and late rows
# can't move it backwards. The sort key is the event's identity, so a row
# written twice collapses on merge; message_id is in it so two messages that
# share broadcast 0 (no callback data) stay two rows. IF NOT EXISTS keeps this safe on every
# start. See docs/Messaging/upload-based-sending.md.
_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS message_events (
        broadcast_id     UInt64,
        contact_id       UInt64,
        message_id       Nullable(String),
        status           LowCardinality(String),
        status_rank      UInt8,
        source           LowCardinality(String),
        phone_number_id  LowCardinality(String),
        event_ts         DateTime64(3, 'UTC'),
        received_ts      DateTime64(3, 'UTC'),
        error_code       Nullable(UInt32),
        error            Nullable(String),
        pricing_category LowCardinality(Nullable(String))
    ) ENGINE = ReplacingMergeTree
    PARTITION BY toYYYYMM(received_ts)
    ORDER BY (broadcast_id, contact_id, status, event_ts, ifNull(message_id, ''))
    TTL toDateTime(received_ts) + INTERVAL 13 MONTH
    """,
)

# Tables of the send-list design: recipient_state was a pre-counted copy for
# speed, message_statuses Meta's statuses before they were matched to a
# recipient. Neither is needed once every row carries its contact.
_RETIRED = ("recipient_state_mv", "recipient_state", "message_statuses")

# A row's strength, max()-able: rank * 4 keeps SENT < FAILED < DELIVERED <
# READ, and the rank-0 statuses sit below all of them.
STATE = "multiIf(status_rank > 0, status_rank * 4, status = 'SKIPPED', 2, status = 'UNKNOWN', 1, 0)"
# STATE -> the status names of GET /broadcasts/{id}. IN_FLIGHT is UNKNOWN:
# taken by a worker that died, so Meta may or may not have it.
STATES = {0: "PENDING", 1: "IN_FLIGHT", 2: "SKIPPED", 4: "SENT", 8: "FAILED", 12: "DELIVERED", 16: "READ"}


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
    """Append rows. Safe to repeat: a duplicate never changes a status.

    async_insert lets ClickHouse batch many small inserts (one per webhook)
    into few parts; wait_for_async_insert keeps "returned" meaning "stored".
    """
    if rows:
        await execute(
            f"INSERT INTO {table} SETTINGS async_insert = 1, wait_for_async_insert = 1 FORMAT JSONEachRow",
            content="\n".join(json.dumps(row, default=timestamp) for row in rows),
            timeout=timeout,
        )


async def init_clickhouse() -> bool:
    """Create missing tables. False if ClickHouse is unreachable.

    Not fatal: sending must not depend on analytics. Whatever writes to
    ClickHouse calls this again before its first insert.
    """
    try:
        # The send-list message_events was keyed by recipient. Kept aside as
        # message_events_v1 rather than dropped; nothing reads it.
        found = await execute("SELECT name FROM system.columns WHERE database = currentDatabase() "
                              "AND table = 'message_events' AND name IN ('recipient_id', 'contact_id')")
        if found.split() == ["recipient_id"]:
            await execute("RENAME TABLE message_events TO message_events_v1")
        for table in _RETIRED:
            await execute(f"DROP TABLE IF EXISTS {table}")
        from modules.inbox.storage import SCHEMA as INBOX_SCHEMA
        for statement in (*_SCHEMA, *INBOX_SCHEMA):
            await execute(statement)
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse schema not created: %s", error)
        return False
    return True
