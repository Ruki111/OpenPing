"""RabbitMQ consumers for the sending number, plus the scheduler that feeds them.

Each number's queue has single active consumer and this consumes with
prefetch 1, so one number sends one broadcast at a time across every process,
and different numbers send in parallel. sender_free() enforces the same rule
in PostgreSQL, which stays the source of truth.

Acks: a job is acked once run_broadcast returns, whatever happened, because
run_broadcast records every outcome in PostgreSQL itself. A job for a
broadcast that is done, paused or held by a live lease is a no-op. A job
that was due but could not run (its number busy, or an error before the
claim) is acked and marked for the scheduler to republish on its next tick.
Redelivery is never a resend: run_broadcast only sends PENDING recipients.

Crashes and shutdowns: a graceful shutdown cancels the running job, which
hands its broadcast back as QUEUED at once (sender._hand_back). A worker that
dies outright never acks; RabbitMQ redelivers, the redelivery finds the lease
still held and no-ops, and the scheduler republishes once the lease (60s)
expires.

The scheduler is the only time-based part: RabbitMQ cannot hold a job for
days, so scheduled broadcasts and rate-limit backoffs wait in PostgreSQL as
QUEUED with a future run_after, and get published once due.
"""

import asyncio
import json
import logging
from datetime import timedelta

import aio_pika
from sqlalchemy import func, or_, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast
from modules.broadcasts.queue import declare_send_queue, publish_broadcast
from modules.broadcasts.sender import claimable, run_broadcast
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

SCHEDULER_SECONDS = 1
# Last-resort safety net for a job that was published but never ran and
# could not even be marked for republishing: a job lost by the broker, or a
# consumer that failed while the database was down. Republishing is harmless
# (a duplicate job is a no-op), so this only bounds how long one can sit.
REPUBLISH_AFTER = timedelta(minutes=15)
# Per tick. Anything beyond waits for the next tick.
_SCHEDULER_BATCH = 500


# Jobs running in this process, so shutdown can cancel them into a hand-back.
_running: set[asyncio.Task] = set()


async def _republish_soon(broadcast_id: int) -> None:
    """Let the scheduler's next tick republish a due broadcast whose job did
    not run it, instead of waiting out REPUBLISH_AFTER."""
    try:
        async with AsyncSession(engine) as session:
            await session.execute(
                update(Broadcast)
                .where(Broadcast.id == broadcast_id, claimable(utcnow()))
                .values(published_at=None)
            )
            await session.commit()
    except Exception:
        logger.warning("Could not mark broadcast %s for republishing", broadcast_id, exc_info=True)


async def _on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    try:
        broadcast_id = int(json.loads(message.body)["broadcast_id"])
    except (ValueError, KeyError, TypeError):
        logger.error("Unreadable broadcast job %r; dead-lettering it", message.body[:200])
        await message.reject()
        return
    task = asyncio.current_task()
    _running.add(task)
    try:
        if not await run_broadcast(broadcast_id, sliced=True):
            # Not claimed. If it is still due, its number was busy (another
            # broadcast sending or in a rate-limit hold): try again shortly.
            await _republish_soon(broadcast_id)
    except asyncio.CancelledError:
        # Shutdown. run_broadcast has handed the broadcast back; no ack, so
        # RabbitMQ gives the job to the next consumer straight away.
        raise
    except Exception:
        # run_broadcast records its own failures; reaching here means it broke
        # before or around the claim (database down, say). Nothing unrecorded
        # was sent.
        logger.exception("Broadcast job %s failed", broadcast_id)
        await _republish_soon(broadcast_id)
    finally:
        _running.discard(task)
    try:
        await message.ack()
    except Exception:
        # The channel dropped while sending. RabbitMQ redelivers the job,
        # which is a no-op now that the broadcast is no longer claimable.
        logger.warning("Could not ack broadcast job %s; it will be redelivered", broadcast_id)


async def consume(
    connection: aio_pika.abc.AbstractRobustConnection, phone_number_id: str
) -> aio_pika.abc.AbstractChannel:
    """Start consuming one number's queue. Close the channel to stop."""
    channel = await connection.channel()
    # One unacked job per consumer: the number's next broadcast is not even
    # delivered until the current one is acked.
    await channel.set_qos(prefetch_count=1)
    queue = await declare_send_queue(channel, phone_number_id)
    await queue.consume(_on_message)
    return channel


async def publish_due() -> int:
    """Publish every due broadcast RabbitMQ does not already hold a job for."""
    now = utcnow()
    async with AsyncSession(engine) as session:
        rows = (
            await session.exec(
                select(Broadcast.id, Broadcast.phone_number_id)
                .where(
                    claimable(now),
                    or_(
                        Broadcast.published_at.is_(None),
                        # Due again since the last publish: a schedule or
                        # backoff that has passed, a resume, or a lease that
                        # stopped heartbeating after the job was taken.
                        Broadcast.published_at
                        < func.greatest(Broadcast.run_after, Broadcast.updated_at),
                        Broadcast.published_at < now - REPUBLISH_AFTER,
                    ),
                )
                .order_by(Broadcast.run_after)
                .limit(_SCHEDULER_BATCH)
            )
        ).all()
    published = 0
    for broadcast_id, phone_number_id in rows:
        # Pre-snapshot rows have no number; they send from the connected one.
        if await publish_broadcast(broadcast_id, phone_number_id or settings.meta_phone_number_id):
            published += 1
    return published


async def _numbers_to_consume() -> set[str]:
    """The connected number, plus any number an unfinished broadcast was
    queued for — so a broadcast never waits on a queue nobody reads."""
    async with AsyncSession(engine) as session:
        numbers = set(
            (
                await session.exec(
                    select(Broadcast.phone_number_id)
                    .where(
                        Broadcast.status.in_(("QUEUED", "SENDING")),
                        Broadcast.phone_number_id.is_not(None),
                    )
                    .distinct()
                )
            ).all()
        )
    if settings.meta_phone_number_id:
        numbers.add(settings.meta_phone_number_id)
    return numbers


async def run_forever() -> None:
    """Consume every active number's queue and run the scheduler.

    ponytail: consumers are only ever added, for the life of the process.
    A WABA has a handful of numbers, so an idle consumer costs nothing.
    """
    connection = None
    consuming: set[str] = set()
    try:
        while True:
            try:
                if connection is None:
                    # Robust: reconnects and restores the consumers by itself
                    # after this first connect succeeds.
                    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
                for number in await _numbers_to_consume() - consuming:
                    await consume(connection, number)
                    consuming.add(number)
                await publish_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Broadcast consumer/scheduler iteration failed")
            await asyncio.sleep(SCHEDULER_SECONDS)
    finally:
        # Graceful shutdown: running jobs hand their broadcasts back before
        # the connection closes, so the next process starts them at once.
        for task in list(_running):
            task.cancel()
        await asyncio.gather(*_running, return_exceptions=True)
        if connection is not None:
            await connection.close()
