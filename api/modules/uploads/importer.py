"""Imports uploaded files into contacts, one RabbitMQ job per upload.

A job carries only the upload id. One worker reads the file in order, 5,000
rows per chunk: new numbers become contacts in Postgres (existing ones are left
as they are), every number goes into the upload's audience in Redis with its
row's fields (audience.py), and rows_done moves on. A crash or redelivery
resumes from rows_done; contacts and the audience are both safe to write
twice, and rows_done only moves if it still has the value its worker read.

An upload's audience is deleted from Redis once no broadcast needs it
(cleanup below); the upload row stays, as EXPIRED. See
docs/Messaging/upload-based-sending.md.
"""

import asyncio
import json
import logging
from collections import deque
from datetime import timedelta
from itertools import islice
from pathlib import Path

import aio_pika
from sqlalchemy import text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from modules.broadcasts.payload import phone_digits
from modules.broadcasts.queue import get_channel
from modules.contacts.controller import insert_new
from modules.contacts.model import Contact
from modules.contacts.parser import iter_rows
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.uploads import audience
from modules.uploads.model import Upload

logger = logging.getLogger(__name__)

QUEUE = "import"
CHUNK = 5000
# An IMPORTING upload whose chunks stopped moving this long ago lost its job
# (worker died, broker lost it, publish failed): it is queued again.
STALE = timedelta(minutes=5)
CHECK_SECONDS = 60
# An upload's audience is kept this long after it, or the last broadcast
# using it, last changed: time to Resume a finished broadcast's UNKNOWNs.
KEEP_AUDIENCE = timedelta(days=7)


def file_path(upload_id: int, file_name: str) -> Path:
    return Path(settings.upload_dir) / f"{upload_id}{Path(file_name).suffix.lower()}"


async def publish(upload_id: int) -> bool:
    """Queue an import. Never raises: a lost publish is requeued as stale."""
    try:
        channel = await get_channel()
        await channel.declare_queue(QUEUE, durable=True)
        await channel.default_exchange.publish(
            aio_pika.Message(
                json.dumps({"upload_id": upload_id}).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=QUEUE,
        )
        return True
    except Exception:
        logger.exception("Could not publish import of upload %s", upload_id)
        return False


async def _import_chunk(upload: Upload, rows_done: int, batch: list[dict | None]) -> bool:
    """One chunk. False if another worker moved rows_done first."""
    valid = [row for row in batch if row]
    created, size = [], None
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
        # In file order, so a number repeated in the file keeps its first row.
        size = await audience.add(upload.id, [(ids[d], row["fields"]) for d, row in zip(digits, valid)])
    async with AsyncSession(engine) as session:
        moved = await session.execute(
            update(Upload)
            .where(Upload.id == upload.id, Upload.status == "IMPORTING", Upload.rows_done == rows_done)
            .values(
                rows_done=rows_done + len(batch),
                invalid_rows=Upload.invalid_rows + len(batch) - len(valid),
                # ponytail: a chunk replayed after a crash finds its new
                # contacts already there, so this can undercount; display only.
                new_contacts=Upload.new_contacts + len(created),
                **({"contacts": size} if size is not None else {}),
                updated_at=utcnow(),
            )
        )
        await session.commit()
        return bool(moved.rowcount)


async def _finish(upload_id: int, error: str | None = None) -> None:
    async with AsyncSession(engine) as session:
        upload = await session.get(Upload, upload_id)
        if upload is None or upload.status != "IMPORTING":
            return
        if error is None and upload.contacts == 0:
            error = "No valid contacts found in file"
        path = file_path(upload_id, upload.file_name)
        upload.status, upload.error, upload.updated_at = ("FAILED" if error else "DONE"), error, utcnow()
        await session.commit()
        # Fresh statistics now, not whenever autovacuum gets to it: right after
        # a 6M-row import the planner's guesses made the broadcast page take
        # 0.6s instead of 16ms (step 7 load test).
        await session.execute(text("ANALYZE contacts"))
        await session.commit()
    if error:
        await audience.drop(upload_id)
    # ponytail: the file is only needed to resume; deleted once finished.
    path.unlink(missing_ok=True)


async def run_import(upload_id: int) -> None:
    """Import an upload to the end, from wherever it got to."""
    async with AsyncSession(engine) as session:
        upload = await session.get(Upload, upload_id)
    if upload is None or upload.status != "IMPORTING":
        return
    path = file_path(upload.id, upload.file_name)
    if not path.exists():
        await _finish(upload.id, "The uploaded file is missing; upload it again")
        return
    done = upload.rows_done
    try:
        with path.open("rb") as file:
            rows = iter_rows(file, upload.file_name, upload.column_mapping)
            # Parsing is synchronous and CPU-bound: off the event loop.
            await run_in_threadpool(lambda: deque(islice(rows, done), maxlen=0))
            while batch := await run_in_threadpool(lambda: list(islice(rows, CHUNK))):
                if not await _import_chunk(upload, done, batch):
                    return  # another worker has this upload
                done += len(batch)
    except ValueError as error:
        await _finish(upload.id, str(error))
        return
    await _finish(upload.id)


async def _on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    try:
        upload_id = int(json.loads(message.body)["upload_id"])
    except (ValueError, KeyError, TypeError):
        logger.error("Unreadable import job %r; dropping it", message.body[:200])
        await message.reject()
        return
    try:
        await run_import(upload_id)
    except asyncio.CancelledError:
        raise  # shutdown: no ack, so RabbitMQ redelivers and it resumes
    except Exception:
        # Database down, say. Acked anyway: the stale check requeues it.
        logger.exception("Import of upload %s failed", upload_id)
    await message.ack()


async def requeue_stale() -> int:
    async with AsyncSession(engine) as session:
        stale = (await session.exec(
            select(Upload.id).where(Upload.status == "IMPORTING", Upload.updated_at < utcnow() - STALE)
        )).all()
        if stale:
            # Touched first, so the next check doesn't queue it again.
            await session.execute(update(Upload).where(Upload.id.in_(stale)).values(updated_at=utcnow()))
            await session.commit()
    for upload_id in stale:
        await publish(upload_id)
    return len(stale)


# DONE uploads no broadcast still needs: none of their broadcasts can send
# again (COMPLETED or CANCELLED; PAUSED and FAILED can Resume), and nothing
# about them changed for KEEP_AUDIENCE.
_UNNEEDED = text("""
    SELECT u.id FROM uploads u
    WHERE u.status = 'DONE'
      AND NOT EXISTS (SELECT 1 FROM broadcasts b
                      WHERE b.upload_id = u.id AND b.status NOT IN ('COMPLETED', 'CANCELLED'))
      AND greatest(u.updated_at, (SELECT max(b.updated_at) FROM broadcasts b WHERE b.upload_id = u.id))
          < now() - make_interval(secs => :keep)
""")


async def cleanup() -> int:
    """Delete the audience of uploads nobody needs; they become EXPIRED."""
    expired = 0
    async with AsyncSession(engine) as session:
        for upload_id in (await session.execute(_UNNEEDED, {"keep": KEEP_AUDIENCE.total_seconds()})).scalars().all():
            # Locked, then checked again in a new statement: a broadcast being
            # created on this upload holds the same lock (controller.py), so
            # it either commits first and is seen here, or waits and then
            # finds the upload EXPIRED.
            await session.execute(select(Upload.id).where(Upload.id == upload_id).with_for_update())
            still = (await session.execute(
                text(_UNNEEDED.text + " AND u.id = :id"),
                {"keep": KEEP_AUDIENCE.total_seconds(), "id": upload_id},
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


async def run_forever() -> None:
    """Consume the import queue, requeue imports that lost their job, and
    delete audiences no broadcast needs."""
    connection = None
    try:
        while True:
            try:
                if connection is None:
                    opened = await aio_pika.connect_robust(settings.rabbitmq_url)
                    try:
                        channel = await opened.channel()
                        # One import at a time per process.
                        await channel.set_qos(prefetch_count=1)
                        queue = await channel.declare_queue(QUEUE, durable=True)
                        await queue.consume(_on_message)
                    except Exception:
                        await opened.close()
                        raise
                    # Robust: reconnects and restores the consumer by itself.
                    connection = opened
                await requeue_stale()
                await cleanup()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Import consumer iteration failed")
            await asyncio.sleep(CHECK_SECONDS)
    finally:
        if connection is not None:
            await connection.close()
