"""ClickHouse over its HTTP interface. See docs/Messaging/clickhouse-decision.md."""

import logging

import httpx

from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

# Created by the container's CLICKHOUSE_DB; see docker-compose.yml.
DATABASE = "openping"

# Append-only: rows are never updated. A recipient's status is its highest
# status_rank, with the same ranks as modules/broadcasts/delivery.py. The sort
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
    TTL toDateTime(event_ts) + INTERVAL 13 MONTH
    """,
)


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


async def init_clickhouse() -> bool:
    """Create missing tables. False if ClickHouse is unreachable.

    Not fatal: sending must not depend on analytics. Whatever writes to
    ClickHouse calls this again before its first insert.
    """
    try:
        for statement in _SCHEMA:
            await execute(statement)
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse schema not created: %s", error)
        return False
    return True
