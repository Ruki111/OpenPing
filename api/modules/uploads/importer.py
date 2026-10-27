"""Idempotently save queued upload batches to PostgreSQL contacts and Redis audiences. Completed
submissions survive worker downtime; cleanup expires audiences no broadcast needs."""

import asyncio
import json
import logging
from datetime import timedelta

import aio_pika
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.queue import get_channel
from modules.contacts.model import phone_digits
from modules.contacts.repository import ContactRepository
from modules.contacts.parser import read_rows
from modules.contacts.service import ContactService
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.uploads import audience
from modules.uploads.repository import UploadRepository

logger = logging.getLogger(__name__)

QUEUE = "import"
CHUNK = settings.import_chunk_size
# An upload whose request died mid-file (an API restart) fails after this. Fully queued uploads
# survive any worker downtime.
ABANDONED = timedelta(hours=1)
CHECK_SECONDS = 60
# A batch that failed (the database down, say) goes back on the queue after this.
RETRY_SECONDS = 5
# An upload no broadcast has used yet keeps its audience this long after
# its import, to be sent to. One whose broadcasts are done loses it at once.
KEEP_UNUSED = timedelta(days=7)


async def publish(job: dict) -> None:
    """Queue a batch: {upload_id, batch, rows, headers, mapping}. Raises if RabbitMQ doesn't
    have it: the upload fails and is sent again."""
    channel = await get_channel()
    await channel.declare_queue(QUEUE, durable=True)
    await channel.default_exchange.publish(
        aio_pika.Message(
            json.dumps(job).encode(), content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        ),
        routing_key=QUEUE,
    )


async def handle(job: dict) -> None:
    """One batch from the queue."""
    await import_batch(job["upload_id"], job["batch"], job["rows"], job["headers"], job["mapping"])


async def import_batch(
    upload_id: int, number: int, rows: list[list[str]], headers: list[str], mapping: dict | None
) -> None:
    async with AsyncSession(engine) as session:
        upload = await UploadRepository(session).get(upload_id)
    if upload is None or upload.status != "IMPORTING" or number in upload.batches_done:
        return
    batch = read_rows(headers, rows, mapping)
    valid = [row for row in batch if row]
    size = 0
    if valid:
        # Committed before the audience is written, so Redis never holds the
        # id of a contact that was rolled back.
        async with AsyncSession(engine) as session:
            contacts = ContactService(ContactRepository(session))
            await contacts.insert_new(
                [{k: v for k, v in row.items() if k != "fields"} for row in valid],
                upload.uploaded_by,
            )
            digits = [phone_digits(row["phone"]) for row in valid]
            ids = await contacts.ids_by_phone_digits(set(digits))
        # First row wins within a batch; across batches, whichever is saved first wins if the queue
        # reorders them.
        size = await audience.add(upload.id, [(ids[d], row["fields"]) for d, row in zip(digits, valid)])
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        await repo.record_batch(upload.id, number, len(rows), size)
        await repo.commit()
    await _finish_if_complete(upload.id)


async def set_total(upload_id: int, rows_total: int) -> None:
    """Record that every row is queued, preventing abandonment; this commit or the final batch completes
    the upload atomically."""
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        await repo.set_total(upload_id, rows_total)
        await repo.commit()
    await _finish_if_complete(upload_id)


async def _finish_if_complete(upload_id: int) -> None:
    """DONE once every row of the file is saved, or FAILED if none was
    usable. Only one caller can make the change."""
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        finished = await repo.finish_if_complete(upload_id)
        await repo.commit()
        if finished == "DONE":
            # Refresh planner statistics immediately after large imports to avoid slow broadcast
            # queries.
            await repo.analyze_contacts()
            await repo.commit()
    if finished == "FAILED":
        await audience.drop(upload_id)


async def fail(upload_id: int) -> None:
    """The file couldn't be read to the end: FAILED, and what was saved of it dropped. Batches
    still queued are skipped."""
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        await repo.fail(upload_id)
        await repo.commit()
    await audience.drop(upload_id)


async def fail_abandoned() -> int:
    """Uploads whose request stopped before queueing every row become FAILED.
    Their batches still queued are then skipped: they're only part of a file."""
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        ids = await repo.fail_started_before(utcnow() - ABANDONED)
        await repo.commit()
    # ponytail: a batch landing in the same instant can leave its audience
    # keys in Redis; an hour-old upload makes that unlikely enough.
    for upload_id in ids:
        await audience.drop(upload_id)
    return len(ids)


async def cleanup() -> int:
    """Delete the audience of uploads nobody needs (see repository._UNNEEDED); they become
    EXPIRED."""
    expired = 0
    keep = KEEP_UNUSED.total_seconds()
    async with AsyncSession(engine) as session:
        repo = UploadRepository(session)
        for upload_id in await repo.unneeded_ids(keep):
            still = await repo.expire_if_unneeded(upload_id, keep)
            await repo.commit()
            if still:
                await audience.drop(upload_id)
                expired += 1
    return expired


async def _on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    try:
        job = json.loads(message.body)
        int(job["upload_id"])
        # Anything but a batch (an old job without headers, say) would fail forever.
        if not {"batch", "rows", "headers", "mapping"} <= job.keys():
            raise KeyError("batch")
    except (ValueError, KeyError, TypeError):
        logger.error("Unreadable import job %r; dropping it", message.body[:200])
        await message.reject()
        return
    try:
        await handle(job)
    except asyncio.CancelledError:
        raise  # shutdown: no ack, so RabbitMQ redelivers it
    except Exception:
        # The database or Redis down, say. The batch is the only copy of its
        # rows, so it goes back on the queue rather than being dropped.
        logger.exception("Import job for upload %s failed; retrying", job["upload_id"])
        await asyncio.sleep(RETRY_SECONDS)
        await message.nack(requeue=True)
        return
    await message.ack()


async def run_forever() -> None:
    """Consume the import queue, fail abandoned uploads, and delete
    audiences no broadcast needs."""
    connection = None
    try:
        while True:
            try:
                if connection is None:
                    opened = await aio_pika.connect_robust(settings.rabbitmq_url)
                    try:
                        channel = await opened.channel()
                        await channel.set_qos(prefetch_count=1)
                        queue = await channel.declare_queue(QUEUE, durable=True)
                        await queue.consume(_on_message)
                    except Exception:
                        await opened.close()
                        raise
                    connection = opened
                await fail_abandoned()
                await cleanup()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Import worker iteration failed")
            await asyncio.sleep(CHECK_SECONDS)
    finally:
        if connection is not None:
            await connection.close()
