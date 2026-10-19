"""Copy broadcasts that predate the analytics outbox into ClickHouse, once.

Each recipient's current PostgreSQL status becomes one outbox row, so the
backfill goes through the same relay, retries and duplicate handling as
live events. Later webhooks for those recipients outrank it as usual.
"""

import logging

from sqlalchemy import text

from modules.db.session import engine

logger = logging.getLogger(__name__)

_PICK = text("""
    SELECT id, waba_id FROM broadcasts
    WHERE NOT history_backfilled
    ORDER BY id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
""")

# event_ts is the recipient's last change, so re-running a broadcast writes
# the same rows, which collapse in message_events.
_COPY = text("""
    INSERT INTO analytics_outbox
        (recipient_id, message_id, waba_id, status, source, event_ts, received_ts, error_code, error)
    SELECT id, message_id, :waba,
           CASE status WHEN 'IN_FLIGHT' THEN 'UNKNOWN' ELSE status END,
           'backfill', updated_at, now(), error_code, error
    FROM broadcast_recipients
    WHERE broadcast_id = :broadcast
""")


async def backfill_once() -> bool:
    """Backfill one broadcast. False when none are left."""
    async with engine.begin() as conn:
        picked = (await conn.execute(_PICK)).first()
        if picked is None:
            return False
        broadcast_id, waba_id = picked
        if waba_id:
            copied = (await conn.execute(_COPY, {"waba": waba_id, "broadcast": broadcast_id})).rowcount
            logger.info("Backfilled %d recipient(s) of broadcast %s into analytics", copied, broadcast_id)
        else:
            # Rows from before WABA scoping; the relay can't attribute them.
            logger.warning("Broadcast %s has no WABA; skipped by the analytics backfill", broadcast_id)
        await conn.execute(
            text("UPDATE broadcasts SET history_backfilled = TRUE WHERE id = :id"), {"id": broadcast_id}
        )
    return True
