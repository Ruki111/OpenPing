"""Idempotently save queued upload batches to PostgreSQL contacts and Redis audiences. Completed
submissions survive worker downtime; cleanup expires audiences no broadcast needs."""

import asyncio
import json
import logging
from datetime import timedelta

import aio_pika
from sqlalchemy import case, func, not_, text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.payload import phone_digits
from modules.broadcasts.queue import get_channel
from modules.contacts.repository import ContactRepository
from modules.contacts.model import Contact
from modules.contacts.parser import read_rows
from modules.contacts.service import ContactService
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.uploads import audience
from modules.uploads.model import Upload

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
        upload = await session.get(Upload, upload_id)
    if upload is None or upload.status != "IMPORTING" or number in upload.batches_done:
        return
    batch = read_rows(headers, rows, mapping)
    valid = [row for row in batch if row]
    size = 0
    if valid:
        # Committed before the audience is written, so Redis never holds the
        # id of a contact that was rolled back.
        async with AsyncSession(engine) as session:
            await ContactService(ContactRepository(session)).insert_new(
                [{k: v for k, v in row.items() if k != "fields"} for row in valid],
                upload.uploaded_by,
            )
            await session.commit()
            digits = [phone_digits(row["phone"]) for row in valid]
            ids = dict(
                (await session.execute(
                    select(Contact.phone_digits, Contact.id).where(Contact.phone_digits.in_(set(digits)))
                )).all()
            )
        # First row wins within a batch; across batches, whichever is saved first wins if the queue
        # reorders them.
        size = await audience.add(upload.id, [(ids[d], row["fields"]) for d, row in zip(digits, valid)])
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Upload)
            .where(Upload.id == upload.id, Upload.status == "IMPORTING", not_(Upload.batches_done.any(number)))
            .values(
                batches_done=func.array_append(Upload.batches_done, number),
                rows_done=Upload.rows_done + len(rows),
                # The audience only grows; batches saved side by side can
                # finish in either order.
                contacts=func.greatest(Upload.contacts, size),
                updated_at=utcnow(),
            )
        )
        await session.commit()
    await _finish_if_complete(upload.id)


async def set_total(upload_id: int, rows_total: int) -> None:
    """Record that every row is queued, preventing abandonment; this commit or the final batch completes
    the upload atomically."""
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING", Upload.rows_total.is_(None))
            .values(rows_total=rows_total, updated_at=utcnow())
        )
        await session.commit()
    await _finish_if_complete(upload_id)


async def _finish_if_complete(upload_id: int) -> None:
    """DONE once every row of the file is saved, or FAILED if none was
    usable. Only one caller can make the change."""
    async with AsyncSession(engine) as session:
        finished = (await session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING",
                   Upload.rows_total.is_not(None), Upload.rows_done >= Upload.rows_total)
            .values(status=case((Upload.contacts == 0, "FAILED"), else_="DONE"), updated_at=utcnow())
            .returning(Upload.status)
        )).scalar_one_or_none()
        await session.commit()
        if finished == "DONE":
            # Refresh planner statistics immediately after large imports to avoid slow broadcast
            # queries.
            await session.execute(text("ANALYZE contacts"))
            await session.commit()
    if finished == "FAILED":
        await audience.drop(upload_id)


async def fail(upload_id: int) -> None:
    """The file couldn't be read to the end: FAILED, and what was saved of it dropped. Batches
    still queued are skipped."""
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Upload).where(Upload.id == upload_id, Upload.status == "IMPORTING")
            .values(status="FAILED", updated_at=utcnow())
        )
        await session.commit()
    await audience.drop(upload_id)


async def fail_abandoned() -> int:
    """Uploads whose request stopped before queueing every row become FAILED.
    Their batches still queued are then skipped: they're only part of a file."""
    async with AsyncSession(engine) as session:
        ids = (await session.execute(
            update(Upload)
            .where(Upload.status == "IMPORTING", Upload.rows_total.is_(None),
                   Upload.created_at < utcnow() - ABANDONED)
            .values(status="FAILED", updated_at=utcnow())
            .returning(Upload.id)
        )).scalars().all()
        await session.commit()
    # ponytail: a batch landing in the same instant can leave its audience
    # keys in Redis; an hour-old upload makes that unlikely enough.
    for upload_id in ids:
        await audience.drop(upload_id)
    return len(ids)


# Expire DONE audiences after all broadcasts finish/cancel, or KEEP_UNUSED if unused; paused/failed
# sends may resume.
_UNNEEDED = text("""
    SELECT u.id FROM uploads u
    WHERE u.status = 'DONE'
      AND NOT EXISTS (SELECT 1 FROM broadcasts b
                      WHERE b.upload_id = u.id AND b.status NOT IN ('COMPLETED', 'CANCELLED'))
      AND (EXISTS (SELECT 1 FROM broadcasts b WHERE b.upload_id = u.id)
           OR u.updated_at < now() - make_interval(secs => :keep))
""")


async def cleanup() -> int:
    """Delete the audience of uploads nobody needs; they become EXPIRED."""
    expired = 0
    async with AsyncSession(engine) as session:
        for upload_id in (await session.execute(_UNNEEDED, {"keep": KEEP_UNUSED.total_seconds()})).scalars().all():
            # Lock and recheck against broadcast creation's shared upload lock, preventing deletion
            # of a newly referenced audience.
            await session.execute(select(Upload.id).where(Upload.id == upload_id).with_for_update())
            still = (await session.execute(
                text(_UNNEEDED.text + " AND u.id = :id"),
                {"keep": KEEP_UNUSED.total_seconds(), "id": upload_id},
            )).first()
            if still:
                await session.execute(
                    update(Upload).where(Upload.id == upload_id).values(status="EXPIRED", updated_at=utcnow())
                )
            await session.commit()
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
