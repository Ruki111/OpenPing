"""Confirmed raw intake and idempotent element-level webhook processing: handlers key on Meta's
ids, so a retried or duplicate webhook changes nothing it already applied."""
import asyncio
import base64
import hashlib
import json
import logging
from datetime import datetime
from uuid import uuid4

import aio_pika
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse
from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.db import engine
from app.repositories.broadcasts import BroadcastRepository
from app.temporal.broadcasts import start_broadcast
from app.core.settings import settings
from app.workers.inbox_sender import apply_status
from app.services.inbox import inbound, provider_time
from app.core.queue import get_channel
from app.models.templates import utcnow
from app.services import webhooks as service

logger = logging.getLogger(__name__)
QUEUE = "webhook.ingress.v1"


async def declare(channel):
    return await channel.declare_queue(QUEUE, durable=True, arguments={
        "x-queue-type": "quorum", "x-overflow": "reject-publish",
        "x-max-length-bytes": settings.webhook_queue_max_bytes,
        # RabbitMQ doesn't count nack-requeues here; envelopes carry their own attempts.
        "x-delivery-limit": -1,
    })


async def publish(raw, *, receipt_id=None, received_at=None, waba=None, number=None):
    receipt_id = receipt_id or str(uuid4())
    envelope = {
        "id": receipt_id, "received_at": (received_at or utcnow()).isoformat(),
        "digest": hashlib.sha256(raw).hexdigest(), "body": base64.b64encode(raw).decode(),
        "app_ref": "meta-primary", "waba": settings.meta_waba_id if waba is None else waba, "number": settings.meta_phone_number_id if number is None else number,
    }
    await _send(envelope)
    return receipt_id


async def _send(envelope):
    channel = await get_channel()
    await declare(channel)
    confirmation = await channel.default_exchange.publish(aio_pika.Message(
        json.dumps(envelope).encode(), message_id=envelope["id"], content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT), routing_key=QUEUE, mandatory=True, timeout=10)
    # aio-pika raises on Nack/Reject/unroutable/timeout; disallow disabled confirms.
    from pamqp.commands import Basic
    if not isinstance(confirmation, Basic.Ack):
        raise RuntimeError("Webhook publication was not confirmed")


def elements(payload):
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        yield "envelope", "invalid", "", "", {}, {"reason": "Unsupported webhook envelope"}
        return
    entries = payload.get("entry")
    if not isinstance(entries, list):
        yield "entry", "invalid", "", "", {}, {"reason": "entry must be an array"}
        return
    for ei, entry in enumerate(entries):
        path = str(ei)
        if not isinstance(entry, dict) or not isinstance(entry.get("changes"), list):
            yield path, "invalid", "", "", {}, {"reason": "Malformed entry"}
            continue
        for ci, change in enumerate(entry["changes"]):
            path = f"{ei}/{ci}"
            if not isinstance(change, dict) or not isinstance(change.get("value"), dict):
                yield path, "invalid", "", "", {}, {"reason": "Malformed change"}
                continue
            value, field = change["value"], change.get("field")
            metadata = value.get("metadata")
            number = str(metadata.get("phone_number_id", "")) if isinstance(metadata, dict) else ""
            waba = str(entry.get("id", ""))
            if field != "messages":
                yield path, field, waba, number, value, value
                continue
            for family in ("messages", "statuses"):
                items = value.get(family, [])
                if not isinstance(items, list):
                    yield f"{path}/{family}", "invalid", waba, number, value, {"reason": f"{family} must be an array"}
                    continue
                for mi, item in enumerate(items):
                    yield f"{path}/{family}/{mi}", family, waba, number, value, item


async def consent(session, waba, message, received_at):
    words = service._reply_text(message)
    identity = message.get("from", "")
    if words not in service._OPT_IN_WORDS | service._OPT_OUT_WORDS or not isinstance(identity, str) or not identity.isascii() or not identity.isdigit():
        return
    await ContactService(ContactRepository(session)).apply_keyword(
        waba, identity, words in service._OPT_OUT_WORDS, provider_time(message.get("timestamp"), received_at), received_at)


async def marketing_preference(session, waba, phone, stop, when):
    """Meta's word that a person stopped (or resumed) marketing messages. Only marketing sends
    check it; a STOP keyword or manual opt-out is separate and untouched."""
    if not isinstance(phone, str) or not phone.isascii() or not phone.isdigit():
        # A username-only identity (BSUID, no wa_id) can't be matched to a contact's phone.
        logger.warning("Marketing preference for WABA %s skipped: no phone number", waba)
        return
    await ContactService(ContactRepository(session)).apply_marketing_preference(waba, phone, stop, when, utcnow())


def stopped_marketing(status):
    """True for a failed status saying the person stopped marketing messages (131050)."""
    errors = status.get("errors")
    return status.get("status") == "failed" and isinstance(errors, list) and any(
        isinstance(e, dict) and e.get("code") == 131050 for e in errors)


# Webhooks taken from the queue at a time. A batch is whatever is waiting,
# so a quiet queue still answers each webhook at once.
BATCH = settings.webhook_batch_size


async def process(envelope):
    """One webhook; raises if any part of it is to be retried."""
    if await process_batch([envelope]):
        raise RuntimeError("Webhook has parts to retry")


async def process_batch(envelopes):
    """Apply every element in one transaction, a savepoint each; return the ids of webhooks to
    retry. Malformed elements are logged and skipped; nothing else is kept about a webhook."""
    from app.services.flow_trigger import start_flows
    work, retry, flow_messages, resumed = {}, [], [], []
    for envelope in envelopes:
        raw = base64.b64decode(envelope["body"], validate=True)
        if hashlib.sha256(raw).hexdigest() != envelope["digest"]:
            raise ValueError("Raw webhook digest mismatch")
        work[envelope["id"]] = (envelope, raw, datetime.fromisoformat(envelope["received_at"]))
    events = []
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for receipt_id, (envelope, raw, received_at) in work.items():
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                payload = None
            budget = [service._MAX_COMPONENT_FETCHES]
            for path, family, waba, number, value, item in elements(payload):
                try:
                    # A savepoint per element: a bad one is undone alone.
                    async with session.begin_nested():
                        if family == "invalid":
                            raise ValueError(item.get("reason"))
                        if not isinstance(item, dict):
                            raise ValueError("Element must be an object")
                        if not waba or waba != envelope["waba"]:
                            raise ValueError("Unrecognized WABA")
                        if family in {"messages", "statuses"} and (not number or number != envelope["number"]):
                            raise ValueError("Unrecognized receiving number")
                        rows = []
                        if family == "messages":
                            await inbound(session, waba, number, value, item, received_at)
                            await consent(session, waba, item, received_at)
                            # Opt-out and opt-in words are handled by consent, never by a flow.
                            if service._reply_text(item) not in service._OPT_OUT_WORDS | service._OPT_IN_WORDS:
                                flow_messages.append(item)
                        elif family == "statuses":
                            if stopped_marketing(item):
                                await marketing_preference(session, waba, item.get("recipient_id"), True,
                                                           provider_time(item.get("timestamp"), received_at))
                            if not await apply_status(session, waba, number, item, received_at):
                                rows = [{**r, "_waba": waba} for r in service._status_rows({"metadata": {"phone_number_id": number}, "statuses": [item]})]
                                rows = await service._own_broadcasts(session, rows)
                                if not service._callback(item)[0]:
                                    # Neither an inbox reply nor a broadcast: a message OpenPing didn't send.
                                    logger.info("Webhook %s element %s: status for an unknown message skipped", receipt_id, path)
                        elif family == "user_preferences":
                            for preference in item.get("user_preferences") or []:
                                if not isinstance(preference, dict) or preference.get("category") != "marketing_messages" \
                                        or preference.get("value") not in {"stop", "resume"}:
                                    logger.warning("Webhook %s element %s: unsupported preference skipped", receipt_id, path)
                                    continue
                                await marketing_preference(session, waba, preference.get("wa_id"), preference["value"] == "stop",
                                                           provider_time(preference.get("timestamp"), received_at))
                        elif family in service.TEMPLATE_FIELDS:
                            await service._handle_change(session, family, value, budget, waba, resumed)
                        else:
                            raise ValueError("Unsupported event family")
                    events += rows
                except (ValueError, TypeError, KeyError) as error:
                    logger.warning("Webhook %s element %s skipped: %s", receipt_id, path, str(error)[:200])
                except Exception:
                    logger.exception("Webhook %s element %s failed", receipt_id, path)
                    if receipt_id not in retry:
                        retry.append(receipt_id)
        await clickhouse.insert("message_events", events)
        await session.commit()
        try:
            # Best-effort, and safe on a retried batch: each run is keyed on the wamid.
            await start_flows(session, flow_messages)
        except Exception:
            logger.exception("Could not start flows for inbound messages")
        await _wake(session, resumed)
    return retry


async def _wake(session, broadcast_ids):
    """Wake broadcasts re-queued when Meta reinstated their template. Their workflows wait for a
    resume signal, which the minute sweep can't send, so one that misses it goes back to PAUSED."""
    for broadcast_id in broadcast_ids:
        if not await start_broadcast(broadcast_id, resume=True):
            await BroadcastRepository(session).set_status_if(broadcast_id, ("QUEUED",), {
                "status": "PAUSED", "updated_at": utcnow(),
                "status_reason": "Meta reinstated the template, but sending is unavailable right now. Press Resume."})


# A webhook whose parts still fail after this many tries is dropped, loudly. Outages don't count.
MAX_ATTEMPTS = 10


async def _failed(messages):
    """(counted, uncounted): webhooks to retry. A part failing, or an envelope that can't be read,
    counts toward MAX_ATTEMPTS; a batch failing on its own (the database or ClickHouse down)
    doesn't, so an outage of any length loses nothing."""
    try:
        envelopes = [json.loads(m.body) for m in messages]
        retry = set(await process_batch(envelopes))
        return [m for m, envelope in zip(messages, envelopes) if envelope["id"] in retry], []
    except asyncio.CancelledError:
        raise
    except Exception as error:
        if len(messages) == 1:
            if isinstance(error, (ValueError, KeyError, TypeError)):
                logger.warning("Webhook envelope unreadable: %s", error)
                return messages, []
            logger.exception("Webhook processing failed; retrying without counting")
            return [], messages
        # One bad webhook must not hold back the rest: settle them one by one.
        logger.warning("Webhook batch of %d failed; processing one by one", len(messages))
        counted, uncounted = [], []
        for message in messages:
            c, u = await _failed([message])
            counted += c
            uncounted += u
        return counted, uncounted


async def on_messages(messages):
    counted, uncounted = await _failed(messages)
    for message in messages:
        if message not in counted and message not in uncounted:
            await message.ack()
    if not counted and not uncounted:
        return
    await asyncio.sleep(2)
    for message in uncounted:
        await message.nack(requeue=True)
    for message in counted:
        try:
            envelope = json.loads(message.body)
            envelope["attempts"] = envelope.get("attempts", 0) + 1
        except (ValueError, AttributeError):
            logger.error("Unreadable webhook message %r; dropping it", message.body[:200])
            await message.ack()
            continue
        if envelope["attempts"] >= MAX_ATTEMPTS:
            logger.error("Webhook %s failed %d times; dropping it", envelope.get("id"), envelope["attempts"])
            await message.ack()
            continue
        # Requeued as a new message carrying the count; a crash before the ack only repeats it.
        await _send(envelope)
        await message.ack()


async def run_forever():
    while True:
        try:
            connection = await aio_pika.connect_robust(settings.rabbitmq_url)
            async with connection:
                channel = await connection.channel()
                await channel.set_qos(prefetch_count=BATCH)
                queue = await declare(channel)
                waiting = asyncio.Queue()
                await queue.consume(waiting.put)
                while True:
                    batch = [await waiting.get()]
                    while not waiting.empty() and len(batch) < BATCH:
                        batch.append(waiting.get_nowait())
                    await on_messages(batch)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Webhook consumer disconnected")
            await asyncio.sleep(3)
