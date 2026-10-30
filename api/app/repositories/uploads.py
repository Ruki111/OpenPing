from datetime import datetime

from sqlalchemy import case, func, not_, text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.templates import utcnow
from app.models.uploads import Upload

# Expire DONE audiences after all broadcasts finish/cancel, or after `keep` seconds if unused;
# paused/failed sends may resume.
_UNNEEDED = text("""
    SELECT u.id::text FROM uploads u
    WHERE u.status = 'DONE'
      AND NOT EXISTS (SELECT 1 FROM broadcasts b
                      WHERE b.upload_id = u.id AND b.status NOT IN ('COMPLETED', 'CANCELLED'))
      AND (EXISTS (SELECT 1 FROM broadcasts b WHERE b.upload_id = u.id)
           OR u.updated_at < now() - make_interval(secs => :keep))
""")


class UploadRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def get(self, upload_id: str) -> Upload | None:
        return await self.session.get(Upload, upload_id)

    async def list_uploads(self, offset: int, limit: int) -> list[Upload]:
        return list(
            (
                await self.session.exec(
                    select(Upload).order_by(Upload.created_at.desc(), Upload.id.desc()).offset(offset).limit(limit)
                )
            ).all()
        )

    async def get_for_update(self, upload_id: str) -> Upload | None:
        return await self.session.get(Upload, upload_id, with_for_update=True)

    async def add_uncommitted(self, upload: Upload) -> Upload:
        self.session.add(upload)
        await self.session.flush()
        return upload

    async def create(self, upload: Upload) -> Upload:
        self.session.add(upload)
        await self.session.commit()
        await self.session.refresh(upload)
        return upload

    async def refresh(self, upload: Upload) -> None:
        await self.session.refresh(upload)

    async def record_batch(self, upload_id: str, number: int, rows: int, size: int) -> None:
        await self.session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING", not_(Upload.batches_done.any(number)))
            .values(
                batches_done=func.array_append(Upload.batches_done, number),
                rows_done=Upload.rows_done + rows,
                # The audience only grows; batches saved side by side can
                # finish in either order.
                contacts=func.greatest(Upload.contacts, size),
                updated_at=utcnow(),
            )
        )

    async def set_total(self, upload_id: str, rows_total: int) -> None:
        await self.session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING", Upload.rows_total.is_(None))
            .values(rows_total=rows_total, updated_at=utcnow())
        )

    async def finish_if_complete(self, upload_id: str) -> str | None:
        """DONE or FAILED (nothing usable) once every row is saved; None if not finished, or another
        caller already finished it."""
        return (await self.session.execute(
            update(Upload)
            .where(Upload.id == upload_id, Upload.status == "IMPORTING",
                   Upload.rows_total.is_not(None), Upload.rows_done >= Upload.rows_total)
            .values(status=case((Upload.contacts == 0, "FAILED"), else_="DONE"), updated_at=utcnow())
            .returning(Upload.status)
        )).scalar_one_or_none()

    async def analyze_contacts(self) -> None:
        await self.session.execute(text("ANALYZE contacts"))

    async def fail(self, upload_id: str) -> None:
        await self.session.execute(
            update(Upload).where(Upload.id == upload_id, Upload.status == "IMPORTING")
            .values(status="FAILED", updated_at=utcnow())
        )

    async def fail_started_before(self, cutoff: datetime) -> list[str]:
        """IMPORTING uploads never fully queued, created before cutoff, become FAILED."""
        return list((await self.session.execute(
            update(Upload)
            .where(Upload.status == "IMPORTING", Upload.rows_total.is_(None), Upload.created_at < cutoff)
            .values(status="FAILED", updated_at=utcnow())
            .returning(Upload.id)
        )).scalars().all())

    async def unneeded_ids(self, keep_seconds: float) -> list[str]:
        return list((await self.session.execute(_UNNEEDED, {"keep": keep_seconds})).scalars().all())

    async def expire_if_unneeded(self, upload_id: str, keep_seconds: float) -> bool:
        """Lock and recheck against broadcast creation's shared upload lock, preventing deletion of
        a newly referenced audience. Caller commits."""
        await self.session.execute(select(Upload.id).where(Upload.id == upload_id).with_for_update())
        still = (await self.session.execute(
            text(_UNNEEDED.text + " AND u.id = :id"), {"keep": keep_seconds, "id": upload_id}
        )).first()
        if still:
            await self.session.execute(
                update(Upload).where(Upload.id == upload_id).values(status="EXPIRED", updated_at=utcnow())
            )
        return bool(still)
