"""Confirmed raw intake and resumable element-level webhook processing."""
import asyncio
import base64
import hashlib
import json
import logging
from datetime import datetime
from uuid import uuid4

import aio_pika
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse
from modules.broadcasts.model import OptOut
from modules.broadcasts.queue import get_channel
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox.model import ConsentClock, PendingStatus, Receipt
from modules.inbox.service import enqueue, inbound, lock, provider_time, stable
from modules.templates.model import utcnow

logger = logging.getLogger(__name__)
QUEUE = "webhook.ingress.v1"


async def declare(channel):
    return await channel.declare_queue(QUEUE, durable=True, arguments={
        "x-queue-type": "quorum", "x-overflow": "reject-publish",
        "x-max-length-bytes": settings.webhook_queue_max_bytes,
        # Retain failing accepted work; application handles quarantine explicitly.
        "x-delivery-limit": -1,
    })


async def publish(raw, *, receipt_id=None, received_at=None, waba=None, number=None):
    receipt_id = receipt_id or str(uuid4())
    envelope = {
        "id": receipt_id, "received_at": (received_at or utcnow()).isoformat(),
        "digest": hashlib.sha256(raw).hexdigest(), "body": base64.b64encode(raw).decode(),
        "app_ref": "meta-primary", "waba": settings.meta_waba_id if waba is None else waba, "number": settings.meta_phone_number_id if number is None else number,
    }
    channel = await get_channel()
    await declare(channel)
    confirmation = await channel.default_exchange.publish(aio_pika.Message(
        json.dumps(envelope).encode(), message_id=receipt_id, content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT), routing_key=QUEUE, mandatory=True, timeout=10)
    # aio-pika raises on Nack/Reject/unroutable/timeout; disallow disabled confirms.
    from pamqp.commands import Basic
    if not isinstance(confirmation, Basic.Ack):
        raise RuntimeError("Webhook publication was not confirmed")
    return receipt_id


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
    from modules.webhooks.controller import _reply_text, _OPT_IN_WORDS, _OPT_OUT_WORDS
    words = _reply_text(message)
    identity = message.get("from", "")
    if words not in _OPT_IN_WORDS | _OPT_OUT_WORDS or not isinstance(identity, str) or not identity.isascii() or not identity.isdigit():
        return
    await lock(session, "consent", waba, identity)
    clock = (await session.exec(select(ConsentClock).where(ConsentClock.waba_id == waba, ConsentClock.phone == identity))).first()
    when = provider_time(message.get("timestamp"), received_at)
    suppress = words in _OPT_OUT_WORDS
    # Unknown order is conservative; same-time STOP dominates START.
    if not suppress and (when is None or (clock and (clock.provider_at is None or when <= clock.provider_at))):
        return
    if suppress and clock and when and clock.provider_at and when < clock.provider_at:
        return
    if clock is None:
        clock = ConsentClock(waba_id=waba, phone=identity)
    clock.provider_at, clock.suppressed = when, suppress
    session.add(clock)
    if suppress:
        await session.execute(insert(OptOut).values(waba_id=waba, phone=identity, source="keyword", created_at=utcnow()).on_conflict_do_nothing())
    else:
        # A keyword START cannot clear a manual suppression.
        await session.execute(delete(OptOut).where(OptOut.waba_id == waba, OptOut.phone == identity, OptOut.source == "keyword"))


# Webhooks taken from the queue at a time. A batch is whatever is waiting,
# so a quiet queue still answers each webhook at once.
BATCH = 500


async def process(envelope):
    """One webhook; raises if any part of it is to be retried."""
    if await process_batch([envelope]):
        raise RuntimeError("Receipt has unresolved elements")


async def process_batch(envelopes):
    """Store a batch of webhooks with one archive insert, one status insert
    and one transaction. Returns the ids of receipts to retry.

    Anything raised leaves the batch to be redelivered whole; ClickHouse is
    written before the commit, and a row stored twice collapses there.
    """
    from modules.webhooks import controller
    from modules.inbox.sender import apply_status, index_broadcast_status
    work, retry = {}, []
    for envelope in envelopes:
        raw = base64.b64decode(envelope["body"], validate=True)
        if hashlib.sha256(raw).hexdigest() != envelope["digest"]:
            raise ValueError("Raw receipt digest mismatch")
        work[envelope["id"]] = (envelope, raw, datetime.fromisoformat(envelope["received_at"]))
    async with AsyncSession(engine) as session:
        for known in (await session.exec(select(Receipt).where(Receipt.id.in_(list(work))))).all():
            if known.state == "COMPLETE" or known.archive_expired:
                del work[known.id]  # A late broker delivery cannot recreate an expired archive.
    if not work:
        return retry
    await clickhouse.insert("webhook_archive", [
        {"receipt_id": rid, "received_at": received_at, "body": envelope["body"]}
        for rid, (envelope, _, received_at) in work.items()])
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await session.execute(insert(Receipt).values([
            {"id": rid, "app_ref": envelope["app_ref"], "digest": envelope["digest"], "waba_id": envelope["waba"],
             "phone_number_id": envelope["number"], "received_at": received_at, "state": "PENDING", "progress": {},
             "attempts": 0, "archive_expired": False}
            for rid, (envelope, _, received_at) in work.items()]).on_conflict_do_nothing())
        await session.execute(update(Receipt).where(Receipt.id.in_(list(work))).values(attempts=Receipt.attempts + 1))
        await session.commit()
    events = []
    async with AsyncSession(engine, expire_on_commit=False) as session:
        receipts = (await session.exec(select(Receipt).where(Receipt.id.in_(list(work)))
                                       .order_by(Receipt.id).with_for_update())).all()
        for receipt in receipts:
            if receipt.state == "COMPLETE" or receipt.archive_expired:
                continue
            envelope, raw, received_at = work[receipt.id]
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                payload = None
            progress = dict(receipt.progress)
            budget = [controller._MAX_COMPONENT_FETCHES]
            for path, family, waba, number, value, item in elements(payload):
                if progress.get(path, {}).get("state") in {"DONE", "QUARANTINED"}:
                    continue
                state, reason = "DONE", None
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
                        elif family == "statuses":
                            if not await apply_status(session, waba, number, item, received_at):
                                rows = [{**r, "_waba": waba} for r in controller._status_rows({"metadata": {"phone_number_id": number}, "statuses": [item]})]
                                rows = await controller._own_broadcasts(session, rows)
                                await index_broadcast_status(session, waba, number, item, rows)
                                if not controller._callback(item)[0] and item.get("id"):
                                    pid = stable("pending-status", receipt.id, path)
                                    await session.execute(insert(PendingStatus).values(id=pid, receipt_id=receipt.id, path=path,
                                        waba_id=waba, phone_number_id=number, wamid=str(item["id"]), resolved=False).on_conflict_do_nothing())
                                    await enqueue(session, "correlate", pid, number)
                        elif family in controller.TEMPLATE_FIELDS:
                            await controller._handle_change(session, family, value, budget)
                        else:
                            raise ValueError("Unsupported event family")
                    events += rows
                except (ValueError, TypeError, KeyError) as error:
                    state, reason = "QUARANTINED", str(error)[:200]
                except Exception as error:
                    logger.exception("Receipt %s element %s failed", receipt.id, path)
                    state, reason = ("QUARANTINED" if receipt.attempts >= 10 else "RETRY"), type(error).__name__
                progress[path] = {"state": state, "reason": reason}
            states = [p["state"] for p in progress.values()]
            receipt.progress = progress
            receipt.state = "RETRY" if "RETRY" in states else "QUARANTINED" if "QUARANTINED" in states else "COMPLETE"
            if receipt.state == "COMPLETE":
                receipt.completed_at = utcnow()
            elif receipt.state == "RETRY":
                retry.append(receipt.id)
            session.add(receipt)
        await clickhouse.insert("message_events", events)
        await session.commit()
    return retry


async def _failed(messages):
    """The messages to requeue."""
    try:
        envelopes = [json.loads(m.body) for m in messages]
        retry = set(await process_batch(envelopes))
        return [m for m, envelope in zip(messages, envelopes) if envelope["id"] in retry]
    except asyncio.CancelledError:
        raise
    except Exception:
        if len(messages) == 1:
            logger.exception("Webhook processing failed; retaining broker delivery")
            return messages
        # One bad webhook must not hold back the rest: settle them one by one.
        logger.warning("Webhook batch of %d failed; processing one by one", len(messages))
        return [m for message in messages for m in await _failed([message])]


async def on_messages(messages):
    failed = await _failed(messages)
    for message in messages:
        if message not in failed:
            await message.ack()
    if failed:
        await asyncio.sleep(2)
        for message in failed:
            await message.nack(requeue=True)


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
