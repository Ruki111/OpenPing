"""ClickHouse over its HTTP interface. See docs/Messaging/clickhouse-decision.md."""

import json
import logging
from datetime import datetime, timezone

import httpx

from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

# Created by the container's CLICKHOUSE_DB; see docker-compose.yml.
DATABASE = "openping"

# Append-only events deduplicate by event identity, including message_id. STATE picks the strongest
# status so late or repeated events cannot regress delivery.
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
    # The text a broadcast actually sent, on the sender's own row, so the inbox can show it.
    "ALTER TABLE message_events ADD COLUMN IF NOT EXISTS text Nullable(String)",
    # A customer quoting a broadcast is looked up by Meta ID, which isn't in the sort key.
    # ponytail: parts written before this index are scanned; MATERIALIZE INDEX if that gets slow.
    "ALTER TABLE message_events ADD INDEX IF NOT EXISTS ix_message_id message_id TYPE bloom_filter GRANULARITY 4",
)

# The inbox's message content and events, kept here with every other ClickHouse table.
_INBOX_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS inbox_template_usage (
        message_id String, waba_id String, phone_number_id String, contact_id Nullable(UInt64),
        destination String, created_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at) ORDER BY (waba_id, message_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    """CREATE TABLE IF NOT EXISTS inbox_content (
        waba_id String, phone_number_id String, conversation_id String, message_id String,
        created_at DateTime64(3, 'UTC'), payload String
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at)
    ORDER BY (waba_id, phone_number_id, conversation_id, message_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    """CREATE TABLE IF NOT EXISTS inbox_events (
        waba_id String, phone_number_id String, conversation_id String, message_id String,
        attempt_id String, event_id String, created_at DateTime64(3, 'UTC'), payload String
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at)
    ORDER BY (waba_id, phone_number_id, conversation_id, message_id, attempt_id, event_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    # Raw webhooks aren't kept any more.
    "DROP TABLE IF EXISTS webhook_archive",
)

# Retired send-list tables; message_events now carries each contact.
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
    """Run SQL with typed bound params; optional content supplies INSERT data."""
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
    """Append idempotent events, batching inserts server-side and waiting until stored."""
    if rows:
        await execute(
            f"INSERT INTO {table} SETTINGS async_insert = 1, wait_for_async_insert = 1 FORMAT JSONEachRow",
            content="\n".join(json.dumps(row, default=timestamp) for row in rows),
            timeout=timeout,
        )


async def init_clickhouse() -> bool:
    """Create missing tables; return False if unreachable. Writers retry initialization before
    inserting."""
    try:
        # The send-list message_events was keyed by recipient. Kept aside as
        # message_events_v1 rather than dropped; nothing reads it.
        found = await execute("SELECT name FROM system.columns WHERE database = currentDatabase() "
                              "AND table = 'message_events' AND name IN ('recipient_id', 'contact_id')")
        if found.split() == ["recipient_id"]:
            await execute("RENAME TABLE message_events TO message_events_v1")
        for table in _RETIRED:
            await execute(f"DROP TABLE IF EXISTS {table}")
        for statement in (*_SCHEMA, *_INBOX_SCHEMA):
            await execute(statement)
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse schema not created: %s", error)
        return False
    return True
