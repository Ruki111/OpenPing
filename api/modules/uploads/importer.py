"""Imports an upload's rows, sent by the browser 5,000 at a time.

The browser reads the CSV or Excel file itself (frontend contacts page) and
sends its rows in order, so no file ever reaches the server. Each batch: new
numbers become contacts in Postgres (existing ones are left as they are),
every number goes into the upload's audience in Redis with its row's fields
(audience.py), and rows_done moves on. A batch sent again (a retry after a
lost answer) is skipped by rows_done; contacts and the audience are both safe
to write twice, and rows_done only moves if it still has the value its
request read.

An upload the browser stopped sending to (tab closed) fails after ABANDONED.
An upload's audience is deleted from Redis once no broadcast needs it
(cleanup below); the upload row stays, as EXPIRED. See
docs/Messaging/upload-based-sending.md.
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.payload import phone_digits
from modules.contacts.controller import insert_new
from modules.contacts.model import Contact
from modules.contacts.parser import read_rows
from modules.db.session import engine
from modules.templates.model import utcnow
from modules.uploads import audience
from modules.uploads.model import Upload

logger = logging.getLogger(__name__)

CHUNK = 5000
# An IMPORTING upload with no batch for this long was left by its browser.
ABANDONED = timedelta(hours=1)
CHECK_SECONDS = 60
# An upload no broadcast has used yet keeps its audience this long after
# its import, to be sent to. One whose broadcasts are done loses it at once.
KEEP_UNUSED = timedelta(days=7)


async def import_rows(upload: Upload, rows: list[list[str]]) -> bool:
    """The file's rows from upload.rows_done on. False if another request
    moved rows_done first."""
    batch = read_rows(upload.headers, rows, upload.column_mapping)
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
            .where(Upload.id == upload.id, Upload.status == "IMPORTING", Upload.rows_done == upload.rows_done)
            .values(
                # Blank rows count as sent, not as invalid.
                rows_done=upload.rows_done + len(rows),
                invalid_rows=Upload.invalid_rows + len(batch) - len(valid),
                # ponytail: a batch replayed after a lost answer finds its new
                # contacts already there, so this can undercount; display only.
                new_contacts=Upload.new_contacts + len(created),
                **({"contacts": size} if size is not None else {}),
                updated_at=utcnow(),
            )
        )
        await session.commit()
        return bool(moved.rowcount)


async def finish(upload_id: int) -> None:
    """The browser sent the last row: DONE, or FAILED if nothing was usable."""
    async with AsyncSession(engine) as session:
        upload = await session.get(Upload, upload_id)
        if upload is None or upload.status != "IMPORTING":
            return
        error = "No valid contacts found in file" if upload.contacts == 0 else None
        upload.status, upload.error, upload.updated_at = ("FAILED" if error else "DONE"), error, utcnow()
        await session.commit()
        # Fresh statistics now, not whenever autovacuum gets to it: right after
        # a 6M-row import the planner's guesses made the broadcast page take
        # 0.6s instead of 16ms (step 7 load test).
        await session.execute(text("ANALYZE contacts"))
        await session.commit()
    if error:
        await audience.drop(upload_id)


async def fail_abandoned() -> int:
    """Uploads whose browser stopped sending rows become FAILED."""
    async with AsyncSession(engine) as session:
        ids = (await session.execute(
            update(Upload)
            .where(Upload.status == "IMPORTING", Upload.updated_at < utcnow() - ABANDONED)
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


async def run_forever() -> None:
    """Fail abandoned uploads and delete audiences no broadcast needs."""
    while True:
        try:
            await fail_abandoned()
            await cleanup()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Upload cleanup failed")
        await asyncio.sleep(CHECK_SECONDS)
