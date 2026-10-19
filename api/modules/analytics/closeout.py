"""Hand finished broadcasts to ClickHouse, then delete their PostgreSQL rows.

For each broadcast finished more than CLOSE_AFTER ago:
1. wait until no outbox row still refers to it;
2. snapshot every recipient's final status into ClickHouse;
3. reconcile per-status counts against PostgreSQL, and stop on any mismatch;
4. set closed_out_at, after which reads go to ClickHouse;
5. delete recipients and their receipts in batches, skipping any with an
   event still in the outbox, so a late webhook isn't orphaned mid-prune.
See docs/Messaging/clickhouse-decision.md.
"""

import asyncio
import json
import logging
from datetime import timedelta

import httpx
from sqlalchemy import text

from modules.analytics import clickhouse, reports
from modules.analytics.relay import _event
from modules.db.session import engine
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

CLOSE_AFTER = timedelta(days=30)
INTERVAL = 3600  # seconds between runs
SNAPSHOT_BATCH = 50_000
PRUNE_BATCH = 10_000
_FINISHED = ("COMPLETED", "FAILED", "CANCELLED")
# Only one API instance closes out at a time.
_LOCK = 711946206

_CANDIDATES = text("""
    SELECT id FROM broadcasts
    WHERE status IN ('COMPLETED', 'FAILED', 'CANCELLED')
      AND completed_at < :cutoff
      AND closed_out_at IS NULL
      AND history_backfilled
      AND waba_id IS NOT NULL
    ORDER BY completed_at
    LIMIT 20
""")

_WAITING = text("""
    SELECT EXISTS (
        SELECT 1 FROM analytics_outbox o
        JOIN broadcast_recipients r
          ON r.id = o.recipient_id OR (o.recipient_id IS NULL AND r.message_id = o.message_id)
        WHERE r.broadcast_id = :b
    )
""")

_SNAPSHOT = text("""
    SELECT r.id AS recipient_id, r.phone, r.name, r.message_id, r.error_code, r.error,
           CASE r.status WHEN 'IN_FLIGHT' THEN 'UNKNOWN' ELSE r.status END AS status,
           b.id AS broadcast_id, b.owner_id, b.phone_number_id, b.template_name,
           b.completed_at AS event_ts
    FROM broadcast_recipients r JOIN broadcasts b ON b.id = r.broadcast_id
    WHERE r.broadcast_id = :b AND r.id > :after
    ORDER BY r.id
    LIMIT :limit
""")

_POSTGRES_COUNTS = text(
    "SELECT status, count(*) FROM broadcast_recipients WHERE broadcast_id = :b GROUP BY status"
)

_MARK = text("""
    UPDATE broadcasts SET closed_out_at = now()
    WHERE id = :b AND closed_out_at IS NULL
      AND status IN ('COMPLETED', 'FAILED', 'CANCELLED') AND completed_at < :cutoff
""")

# Receipts first: they are found through the recipients' wamids.
_PRUNE = text("""
    WITH doomed AS (
        SELECT r.id, r.message_id FROM broadcast_recipients r
        JOIN broadcasts b ON b.id = r.broadcast_id
        WHERE b.closed_out_at IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM analytics_outbox o
              WHERE o.recipient_id = r.id OR (o.recipient_id IS NULL AND o.message_id = r.message_id)
          )
        LIMIT :limit
    ), receipts AS (
        DELETE FROM delivery_receipts d USING doomed WHERE d.message_id = doomed.message_id
    )
    DELETE FROM broadcast_recipients r USING doomed WHERE r.id = doomed.id
""")


async def close_out(broadcast_id: int) -> str:
    """Returns 'closed', 'waiting' (events still in the outbox) or 'mismatch'."""
    async with engine.connect() as conn:
        if (await conn.execute(_WAITING, {"b": broadcast_id})).scalar():
            return "waiting"

        after, total = 0, 0
        while True:
            rows = [dict(r) for r in (await conn.execute(
                _SNAPSHOT, {"b": broadcast_id, "after": after, "limit": SNAPSHOT_BATCH}
            )).mappings()]
            if not rows:
                break
            body = "\n".join(
                json.dumps(_event({**row, "source": "closeout", "received_ts": utcnow()})) for row in rows
            )
            await clickhouse.execute(
                "INSERT INTO message_events FORMAT JSONEachRow", content=body, timeout=120
            )
            after, total = rows[-1]["recipient_id"], total + len(rows)

        postgres = {s: c for s, c in (await conn.execute(_POSTGRES_COUNTS, {"b": broadcast_id})).all()}
        owner_id = (await conn.execute(
            text("SELECT owner_id FROM broadcasts WHERE id = :b"), {"b": broadcast_id}
        )).scalar_one()
    found = (await reports.counts(owner_id, [broadcast_id])).get(broadcast_id, {})
    if found != postgres:
        logger.warning(
            "Close-out of broadcast %s stopped: ClickHouse %s != PostgreSQL %s; rows kept",
            broadcast_id, found, postgres,
        )
        return "mismatch"

    async with engine.begin() as conn:
        marked = (await conn.execute(_MARK, {"b": broadcast_id, "cutoff": utcnow() - CLOSE_AFTER})).rowcount
    if not marked:
        return "waiting"  # resumed or already closed meanwhile
    logger.info("Closed out broadcast %s (%d recipients)", broadcast_id, total)
    return "closed"


async def prune_once(limit: int = PRUNE_BATCH) -> int:
    """Delete one batch of closed-out recipients. Returns how many."""
    async with engine.begin() as conn:
        return (await conn.execute(_PRUNE, {"limit": limit})).rowcount


async def run_once() -> dict[str, int]:
    """One full pass, under a lock so only one instance does it."""
    results: dict[str, int] = {"closed": 0, "waiting": 0, "mismatch": 0, "pruned": 0}
    async with engine.connect() as lock:
        if not (await lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LOCK})).scalar():
            return results
        try:
            async with engine.connect() as conn:
                ids = [r[0] for r in await conn.execute(_CANDIDATES, {"cutoff": utcnow() - CLOSE_AFTER})]
            for broadcast_id in ids:
                results[await close_out(broadcast_id)] += 1
            while pruned := await prune_once():
                results["pruned"] += pruned
        finally:
            await lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK})
    return results


async def run_forever() -> None:
    while True:
        try:
            results = await run_once()
            if any(results.values()):
                logger.info("Close-out: %s", results)
        except asyncio.CancelledError:
            raise
        except (httpx.HTTPError, RuntimeError) as error:
            logger.warning("Close-out skipped, ClickHouse unavailable: %s", error)
        except Exception:
            logger.exception("Close-out failed")
        await asyncio.sleep(INTERVAL)
