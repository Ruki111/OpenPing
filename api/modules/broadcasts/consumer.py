"""Consume one number's inbox-reply jobs at a time using single-active-consumer queues and
prefetch 1. Broadcasts run as Temporal workflows (modules/temporal/workflows/broadcast_workflow.py)."""

import asyncio
import json
import logging

import aio_pika
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast
from modules.broadcasts.queue import declare_send_queue
from modules.db.session import engine
from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

# How often new numbers to consume are looked for.
POLL_SECONDS = 1


async def _on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    try:
        number = json.loads(message.body)["inbox_replies"]
    except (ValueError, KeyError, TypeError):
        # Includes broadcast jobs left from before broadcasts moved to Temporal.
        logger.error("Unreadable send job %r; dead-lettering it", message.body[:200])
        await message.reject()
        return
    from modules.inbox.sender import send_replies
    try:
        await send_replies(str(number))
    except Exception:
        # Unsent replies stay waiting in Redis; maintenance publishes another job.
        logger.exception("Inbox replies for %s failed", number)
    try:
        await message.ack()
    except Exception:
        logger.warning("Could not ack inbox reply job for %s", number)


async def consume(
    connection: aio_pika.abc.AbstractRobustConnection, phone_number_id: str
) -> aio_pika.abc.AbstractChannel:
    """Start consuming one number's queue. Close the channel to stop."""
    channel = await connection.channel()
    # One unacked job per consumer: the number's next job is not even
    # delivered until the current one is acked.
    await channel.set_qos(prefetch_count=1)
    queue = await declare_send_queue(channel, phone_number_id)
    await queue.consume(_on_message)
    return channel


async def _numbers_to_consume() -> set[str]:
    """The connected number, plus any number an unfinished broadcast sends from: replies to it
    come back on that number, and their jobs must not wait on a queue nobody reads."""
    async with AsyncSession(engine) as session:
        numbers = set(
            (
                await session.exec(
                    select(Broadcast.phone_number_id)
                    .where(
                        Broadcast.status.in_(("QUEUED", "SENDING", "WAITING")),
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
    """Consume active numbers; consumers remain until process exit."""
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
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Send queue consumer iteration failed")
            await asyncio.sleep(POLL_SECONDS)
    finally:
        if connection is not None:
            await connection.close()
