"""Prune the send list of broadcasts finished more than CLOSE_AFTER ago.

Message history is written to ClickHouse as it happens, so there is nothing
to copy or reconcile first: set closed_out_at (reads then rebuild recipients
from ClickHouse, and Resume is refused), then delete the send list in
batches. See docs/Messaging/clickhouse-only-messages.md.
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import text

from modules.db.session import engine
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

CLOSE_AFTER = timedelta(days=30)
INTERVAL = 3600  # seconds between runs
PRUNE_BATCH = 10_000
# Only one API instance prunes at a time.
_LOCK = 711946206

_MARK = text("""
    UPDATE broadcasts SET closed_out_at = now()
    WHERE status IN ('COMPLETED', 'FAILED', 'CANCELLED')
      AND completed_at < :cutoff
      AND closed_out_at IS NULL
""")

_PRUNE = text("""
    DELETE FROM broadcast_recipients WHERE id IN (
        SELECT r.id FROM broadcast_recipients r
        JOIN broadcasts b ON b.id = r.broadcast_id
        WHERE b.closed_out_at IS NOT NULL
        LIMIT :limit
    )
""")


async def prune_once(limit: int = PRUNE_BATCH) -> int:
    """Delete one batch of closed-out send-list rows. Returns how many."""
    async with engine.begin() as conn:
        return (await conn.execute(_PRUNE, {"limit": limit})).rowcount


async def run_once() -> dict[str, int]:
    """One full pass, under a lock so only one instance does it."""
    results = {"closed": 0, "pruned": 0}
    async with engine.connect() as lock:
        if not (await lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LOCK})).scalar():
            return results
        try:
            async with engine.begin() as conn:
                results["closed"] = (await conn.execute(_MARK, {"cutoff": utcnow() - CLOSE_AFTER})).rowcount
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
        except Exception:
            logger.exception("Close-out failed")
        await asyncio.sleep(INTERVAL)
