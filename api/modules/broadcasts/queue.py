"""Hands broadcasts to RabbitMQ. See docs/Messaging/queue-decision.md.

One durable queue per sending number, `send.<phone_number_id>`, with single
active consumer: however many workers run, only one sends for a number at a
time. Different numbers have different queues, so they run side by side.

A job carries only the broadcast id. PostgreSQL stays the record of what was
sent, so a job delivered twice re-runs an idempotent send, not a double bill.
"""

import json
import logging

import aio_pika
from sqlalchemy import or_, update
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)

# Jobs a consumer rejects as unreadable, kept for a human to look at.
DEAD_LETTER_QUEUE = "send.dead"

# Publisher and consumer must declare with identical arguments, or RabbitMQ
# refuses the second declare with PRECONDITION_FAILED.
QUEUE_ARGUMENTS = {
    "x-queue-type": "quorum",
    "x-single-active-consumer": True,
    "x-dead-letter-exchange": "",
    "x-dead-letter-routing-key": DEAD_LETTER_QUEUE,
}

_connection: aio_pika.abc.AbstractRobustConnection | None = None
_channel: aio_pika.abc.AbstractChannel | None = None


def queue_name(phone_number_id: str) -> str:
    return f"send.{phone_number_id}"


async def declare_send_queue(channel: aio_pika.abc.AbstractChannel, phone_number_id: str):
    await channel.declare_queue(DEAD_LETTER_QUEUE, durable=True)
    return await channel.declare_queue(
        queue_name(phone_number_id), durable=True, arguments=QUEUE_ARGUMENTS
    )


async def _get_channel() -> aio_pika.abc.AbstractChannel:
    global _connection, _channel
    if _connection is None or _connection.is_closed:
        _connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        _channel = None
    if _channel is None or _channel.is_closed:
        # Publisher confirms (aio-pika's default) make publish() wait until
        # the broker has the message, so "published" means stored.
        _channel = await _connection.channel()
    return _channel


async def publish_broadcast(broadcast_id: int, phone_number_id: str | None) -> bool:
    """Queue a broadcast to send now. Call only after its rows are committed.

    Never raises: the broadcast is already saved as QUEUED, so a broker that
    is down must not turn a successful create into a 500. Anything not
    confirmed here is republished by the scheduler (consumer.py).
    """
    if settings.broadcast_queue != "rabbitmq":
        return False
    if not phone_number_id:
        logger.warning("Broadcast %s not published: no sending number", broadcast_id)
        return False
    # Taken before publishing: a consumer may finish and re-queue the
    # broadcast before the UPDATE below, and that later run_after must still
    # read as "due again since the last publish".
    published_at = utcnow()
    try:
        channel = await _get_channel()
        await declare_send_queue(channel, phone_number_id)
        await channel.default_exchange.publish(
            aio_pika.Message(
                json.dumps({"broadcast_id": broadcast_id}).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=f"broadcast-{broadcast_id}",
            ),
            routing_key=queue_name(phone_number_id),
        )
        async with AsyncSession(engine) as session:
            await session.execute(
                update(Broadcast)
                .where(
                    Broadcast.id == broadcast_id,
                    or_(Broadcast.published_at.is_(None), Broadcast.published_at < published_at),
                )
                .values(published_at=published_at)
            )
            await session.commit()
        return True
    except Exception:
        logger.exception("Could not publish broadcast %s to RabbitMQ", broadcast_id)
        return False


async def close() -> None:
    global _connection, _channel
    if _connection is not None:
        await _connection.close()
    _connection = _channel = None
