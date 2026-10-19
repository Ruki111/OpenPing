"""The polling loop that starts broadcasts when BROADCAST_QUEUE=polling.

Kept as the rollback path for the RabbitMQ consumers (consumer.py) until
RabbitMQ runs in every deployment.

Requests never send. They only write a QUEUED row with a run_after, and this
picks up whatever is due — so a deploy or a crash mid-send costs at most one
lease of delay, not a stranded broadcast someone has to notice.

ponytail: runs inside the API process, started from the lifespan in main.py.
Claims are atomic, so several API replicas polling at once is safe. Move it to
its own process when sends must not share one with requests — that process
also has to load the WhatsApp connection the way main.py's lifespan does.

One broadcast at a time per process, on purpose: every broadcast on a number
shares that number's Meta throughput, so running two at once would not finish
either sooner.
"""

import asyncio
import logging

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast
from modules.broadcasts.sender import claimable, run_broadcast, sender_free
from modules.db.session import engine
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

POLL_SECONDS = 5


async def run_due() -> int | None:
    """Run the next due broadcast to its end. Returns its id, or None if idle."""
    async with AsyncSession(engine) as session:
        broadcast_id = (
            await session.exec(
                select(Broadcast.id)
                # sender_free: a broadcast waiting on a busy number would
                # fail its claim and be picked again at once, spinning.
                .where(claimable(utcnow()), sender_free(utcnow()))
                .order_by(Broadcast.run_after)
                .limit(1)
            )
        ).first()
    if broadcast_id is None:
        return None
    await run_broadcast(broadcast_id)
    return broadcast_id


async def run_forever() -> None:
    while True:
        try:
            if await run_due() is None:
                await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            # Shutdown mid-send leaves the broadcast SENDING; the lease hands
            # it to the next process that starts.
            raise
        except Exception:
            logger.exception("Broadcast worker iteration failed")
            await asyncio.sleep(POLL_SECONDS)
