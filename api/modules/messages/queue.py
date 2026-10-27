"""Durable single-active-consumer queue per sending number for inbox-reply jobs, and the shared
RabbitMQ channel."""

import json
import logging

import aio_pika

from modules.environment_variable_settings import settings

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


async def close() -> None:
    global _connection, _channel
    if _connection is not None:
        await _connection.close()
    _connection = _channel = None
