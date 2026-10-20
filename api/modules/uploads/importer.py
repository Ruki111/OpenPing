"""The import worker: saves the rows the browser sends, off the API.

The browser reads the CSV or Excel file itself (frontend contacts page), so no
file ever reaches the server. It sends the rows in numbered batches of 5,000;
the API only checks the upload is theirs and puts each batch on the `import`
queue, then the browser says how many rows there were in all (rows_total,
written by the API). This worker,
its own process (worker.py), takes each batch: new numbers become contacts in
Postgres (existing ones are left as they are), every number goes into the
upload's audience in Redis with its row's fields (audience.py), and the
batch's number goes into batches_done with the counts. Once rows_done reaches
the total the browser gave, the upload is DONE.

Batches may come in any order and more than once (a retry, a redelivery):
contacts and the audience are safe to write twice, and a batch already in
batches_done counts nothing. A batch leaves the queue once it's saved, so no
copy of the file is kept anywhere.

An upload the browser stopped sending to (tab closed) fails after ABANDONED.
One whose rows were all sent never times out, however long the worker is
down: its batches wait in RabbitMQ, durable, until a worker takes them.
An upload's audience is deleted from Redis once no broadcast needs it
(cleanup below); the upload row stays, as EXPIRED. See docs/broadcast.md.
"""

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
from modules.contacts.controller import insert_new
from modules.contacts.model import Contact
from modules.contacts.parser import read_rows
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.uploads import audience
from modules.uploads.model import Upload

logger = logging.getLogger(__name__)

QUEUE = "import"
CHUNK = 5000
# An upload whose browser hasn't sent every row this long after starting was
# left by it (tab closed). Timed from what the browser did, never from the
# worker: a worker down for a day mustn't fail uploads that were fully sent.
ABANDONED = timedelta(hours=1)
CHECK_SECONDS = 60
# A batch that failed (the database down, say) goes back on the queue after this.
RETRY_SECONDS = 5
# An upload no broadcast has used yet keeps its audience this long after
# its import, to be sent to. One whose broadcasts are done loses it at once.
KEEP_UNUSED = timedelta(days=7)


async def publish(job: dict) -> None:
    """Queue a batch: {upload_id, batch, rows}. Raises if RabbitMQ doesn't
    have it: the browser sends it again."""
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
    await import_batch(job["upload_id"], job["batch"], job["rows"])


async def import_batch(upload_id: int, number: int, rows: list[list[str]]) -> None:
    async with AsyncSession(engine) as session:
        upload = await session.get(Upload, upload_id)
    if upload is None or upload.status != "IMPORTING" or number in upload.batches_done:
        return
    batch = read_rows(upload.headers, rows, upload.column_mapping)
    valid = [row for row in batch if row]
    created, size = [], 0
    if valid:
        # Committed before the audience is written, so Redis never holds the
        # id of a contact that was rolled back.
        async with AsyncSession(engine) as session:
            created = await insert_new(
                session,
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
        # In file order, so a number repeated in a batch keeps its first row.
        # ponytail: across batches, the batch saved first wins, which is the
        # earlier one unless the queue reordered them.
        size = await audience.add(upload.id, [(ids[d], row["fields"]) for d, row in zip(digits, valid)])
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Upload)
            .where(Upload.id == upload.id, Upload.status == "IMPORTING", not_(Upload.batches_done.any(number)))
            .values(
                batches_done=func.array_append(Upload.batches_done, number),
                # Blank rows count as rows, not as invalid ones.
                rows_done=Upload.rows_done + len(rows),
                invalid_rows=Upload.invalid_rows + len(batch) - len(valid),
                # ponytail: a batch redelivered after a crash finds its new
                # contacts already there, so this can undercount; display only.
                new_contacts=Upload.new_contacts + len(created),
                # The audience only grows; batches saved side by side can
                # finish in either order.
                contacts=func.greatest(Upload.contacts, size),
                updated_at=utcnow(),
            )
        )
        await session.commit()
    await _finish_if_complete(upload.id)


async def set_total(upload_id: int, rows_total: int) -> None:
    """The browser sent every row (the API calls this). From now on the upload
    can't be abandoned, only finished. Whichever commits last, this or the
    last batch, sees both and finishes it."""
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING", Upload.rows_total.is_(None))
            .values(rows_total=rows_total, updated_at=utcnow())
        )
        await session.commit()
    await _finish_if_complete(upload_id)


async def _finish_if_complete(upload_id: int) -> None:
    """DONE once every row the browser sent is saved, or FAILED if none was
    usable. Only one caller can make the change."""
    empty = Upload.contacts == 0
    async with AsyncSession(engine) as session:
        finished = (await session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING",
                   Upload.rows_total.is_not(None), Upload.rows_done >= Upload.rows_total)
            .values(
                status=case((empty, "FAILED"), else_="DONE"),
                error=case((empty, "No valid contacts found in file"), else_=None),
                updated_at=utcnow(),
            )
            .returning(Upload.status)
        )).scalar_one_or_none()
        await session.commit()
        if finished == "DONE":
            # Fresh statistics now, not whenever autovacuum gets to it: right
            # after a 6M-row import the planner's guesses made the broadcast
            # page take 0.6s instead of 16ms (step 7 load test).
            await session.execute(text("ANALYZE contacts"))
            await session.commit()
    if finished == "FAILED":
        await audience.drop(upload_id)


async def fail_abandoned() -> int:
    """Uploads whose browser stopped before sending every row become FAILED.
    Their batches still queued are then skipped: they're only part of a file."""
    async with AsyncSession(engine) as session:
        ids = (await session.execute(
            update(Upload)
            .where(Upload.status == "IMPORTING", Upload.rows_total.is_(None),
                   Upload.created_at < utcnow() - ABANDONED)
            .values(status="FAILED", error="The upload stopped before the end of the file; upload it again",
                    updated_at=utcnow())
            .returning(Upload.id)
        )).scalars().all()
        await session.commit()
    # ponytail: a batch landing in the same instant can leave its audience
    # keys in Redis; an hour-old upload makes that unlikely enough.
    for upload_id in ids:
        await audience.drop(upload_id)
    return len(ids)


# DONE uploads no broadcast needs any more: every broadcast on them is
# COMPLETED or CANCELLED (PAUSED and FAILED can Resume), or none was ever
# created and the import finished KEEP_UNUSED ago.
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
            # Locked, then checked again in a new statement: a broadcast being
            # created on this upload holds the same lock (controller.py), so
            # it either commits first and is seen here, or waits and then
            # finds the upload EXPIRED.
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
        # Anything but a batch (an old {"upload_id"} job, say) would fail forever.
        if "batch" not in job or "rows" not in job:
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
                        # One batch at a time per worker process.
                        await channel.set_qos(prefetch_count=1)
                        queue = await channel.declare_queue(QUEUE, durable=True)
                        await queue.consume(_on_message)
                    except Exception:
                        await opened.close()
                        raise
                    # Robust: reconnects and restores the consumer by itself.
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
