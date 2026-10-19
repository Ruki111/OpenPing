"""Copy analytics_outbox rows into ClickHouse, then delete them.

Delete only after ClickHouse accepted the batch. A crash in between sends the
batch again; the same rows collapse in message_events, and reports reduce
per recipient anyway. See docs/Messaging/clickhouse-decision.md.
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import text

from modules.analytics import backfill, clickhouse
from modules.analytics.model import RANKS
from modules.db.session import engine
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

BATCH = 5000
IDLE = 1.0  # seconds between passes when the outbox is drained
MAX_BACKOFF = 60.0
# Webhooks for messages OpenPing didn't send, or for recipients already
# closed out, never resolve. They are dropped after this.
UNRESOLVED_TTL = timedelta(days=7)
PURGE_EVERY = timedelta(minutes=10)

# A row resolves through its recipient_id (sender) or its wamid (webhook),
# and only to a broadcast on the WABA the event came from.
_CLAIM = text("""
    SELECT o.id, o.status, o.source, o.message_id, o.event_ts, o.received_ts,
           o.error_code, o.error, o.pricing_category,
           r.id AS recipient_id, r.phone, r.name,
           b.id AS broadcast_id, b.owner_id, b.phone_number_id, b.template_name
    FROM analytics_outbox o
    JOIN broadcast_recipients r
      ON (o.recipient_id IS NOT NULL AND r.id = o.recipient_id)
      OR (o.recipient_id IS NULL AND r.message_id = o.message_id)
    JOIN broadcasts b ON b.id = r.broadcast_id AND b.waba_id = o.waba_id
    ORDER BY o.id
    LIMIT :limit
    FOR UPDATE OF o SKIP LOCKED
""")

_PURGE = text("""
    DELETE FROM analytics_outbox o
    WHERE o.recipient_id IS NULL AND o.received_ts < :cutoff
      AND NOT EXISTS (
          SELECT 1 FROM broadcast_recipients r JOIN broadcasts b ON b.id = r.broadcast_id
          WHERE r.message_id = o.message_id AND b.waba_id = o.waba_id
      )
""")

# Read by /health. Ages, not booleans: the API stays healthy while
# ClickHouse is down, and the outbox growing is how that shows.
state: dict = {"last_success": None, "oldest_pending": None, "last_error": None}


def _timestamp(value: datetime) -> str:
    # The column is DateTime64(3, 'UTC'); send UTC, millisecond precision.
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _event(row: dict) -> dict:
    return {
        "owner_id": row["owner_id"],
        "broadcast_id": row["broadcast_id"],
        "recipient_id": row["recipient_id"],
        "phone_number_id": row["phone_number_id"] or "",
        "template_name": row["template_name"],
        "phone": row["phone"],
        "name": row["name"] or "",
        "message_id": row["message_id"],
        "status": row["status"],
        "status_rank": RANKS.get(row["status"], 0),
        "source": row["source"],
        "event_ts": _timestamp(row["event_ts"]),
        "received_ts": _timestamp(row["received_ts"]),
        "error_code": row["error_code"],
        "error": row["error"],
        "pricing_category": row.get("pricing_category"),
    }


async def relay_once(limit: int = BATCH) -> int:
    """Move one batch. Returns how many rows ClickHouse accepted."""
    async with engine.connect() as conn:
        async with conn.begin():
            rows = [dict(row) for row in (await conn.execute(_CLAIM, {"limit": limit})).mappings()]
            state["oldest_pending"] = min((r["received_ts"] for r in rows), default=None)
            if not rows:
                return 0
            body = "\n".join(json.dumps(_event(row)) for row in rows)
            # The outbox rows stay locked until ClickHouse answers; if it
            # fails, the rollback leaves them for the next pass.
            await clickhouse.execute(
                "INSERT INTO message_events FORMAT JSONEachRow", content=body, timeout=30
            )
            await conn.execute(
                text("DELETE FROM analytics_outbox WHERE id = ANY(:ids)"),
                {"ids": [row["id"] for row in rows]},
            )
    return len(rows)


async def purge_unresolved() -> int:
    async with engine.begin() as conn:
        result = await conn.execute(_PURGE, {"cutoff": utcnow() - UNRESOLVED_TTL})
    if result.rowcount:
        logger.warning("Dropped %d analytics event(s) that never matched a recipient", result.rowcount)
    return result.rowcount


async def run_forever() -> None:
    schema_ready = False
    backoff = IDLE
    next_purge = utcnow()
    while True:
        try:
            if not schema_ready:
                schema_ready = await clickhouse.init_clickhouse()
                if not schema_ready:
                    raise RuntimeError("ClickHouse schema not ready")
            if utcnow() >= next_purge:
                await purge_unresolved()
                next_purge = utcnow() + PURGE_EVERY
            # One old broadcast per pass, so a large one can't stall live events.
            backfilled = await backfill.backfill_once()
            moved = await relay_once()
            state["last_success"] = utcnow()
            state["last_error"] = None
            backoff = IDLE
            if moved == BATCH or backfilled:
                continue  # more waiting; don't sleep
        except asyncio.CancelledError:
            raise
        except (httpx.HTTPError, RuntimeError) as error:
            state["last_error"] = str(error)[:300]
            logger.warning("Analytics relay failed, retrying in %.0fs: %s", backoff, error)
            backoff = min(backoff * 2, MAX_BACKOFF)
        except Exception as error:
            state["last_error"] = repr(error)[:300]
            logger.exception("Analytics relay error, retrying in %.0fs", backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)
        await asyncio.sleep(backoff)
