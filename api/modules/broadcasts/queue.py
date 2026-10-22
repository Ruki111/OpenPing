"""Durable single-active-consumer queue per sending number. Jobs carry IDs; PostgreSQL progress
makes duplicate delivery safe. See docs/Messaging/queue-decision.md."""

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


async def get_channel() -> aio_pika.abc.AbstractChannel:
    global _connection, _channel
    if _connection is None or _connection.is_closed:
        _connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        _channel = None
    if _channel is None or _channel.is_closed:
        # Publisher confirms (aio-pika's default) make publish() wait until
        # the broker has the message, so "published" means stored.
        _channel = await _connection.channel(publisher_confirms=True, on_return_raises=True)
    return _channel


async def publish_replies(phone_number_id: str) -> bool:
    """Ask the number's consumer to send its waiting inbox replies. Never raises: inbox
    maintenance publishes again while replies are waiting."""
    try:
        channel = await get_channel()
        await declare_send_queue(channel, phone_number_id)
        await channel.default_exchange.publish(
            aio_pika.Message(
                json.dumps({"inbox_replies": phone_number_id}).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=queue_name(phone_number_id),
        )
        return True
    except Exception:
        logger.warning("Inbox reply job for %s not published", phone_number_id, exc_info=True)
        return False


async def publish_broadcast(broadcast_id: int, phone_number_id: str | None) -> bool:
    """Publish only after commit; never raise on broker failure, since the scheduler republishes
    unconfirmed jobs."""
    if not phone_number_id:
        logger.warning("Broadcast %s not published: no sending number", broadcast_id)
        return False
    # Capture publish time before a consumer can requeue; later run_after values must remain
    # eligible for republishing.
    published_at = utcnow()
    try:
        channel = await get_channel()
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
