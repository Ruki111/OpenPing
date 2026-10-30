from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.flows import FlowMedia, FlowWait, FlowWorkflow


class FlowRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    # Flows

    async def get(self, flow_id: str) -> FlowWorkflow | None:
        return await self.session.get(FlowWorkflow, flow_id)

    async def list_owned(self, owner_id: str) -> list[FlowWorkflow]:
        return list((await self.session.exec(
            select(FlowWorkflow).where(FlowWorkflow.owner_id == owner_id).order_by(FlowWorkflow.created_at.desc(), FlowWorkflow.id.desc()))).all())

    async def live(self) -> list[FlowWorkflow]:
        return list((await self.session.exec(select(FlowWorkflow).where(FlowWorkflow.status == "live"))).all())

    async def save(self, row):
        """Commits; works for flows and files."""
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def delete(self, row) -> None:
        """Commits."""
        await self.session.delete(row)
        await self.session.commit()

    # Files

    async def get_media(self, media_id: str) -> FlowMedia | None:
        return await self.session.get(FlowMedia, media_id)

    async def media_library(self, owner_id: str, kind: str, limit: int) -> list[FlowMedia]:
        return list((await self.session.exec(select(FlowMedia).where(FlowMedia.owner_id == owner_id, FlowMedia.kind == kind)
                                             .order_by(FlowMedia.created_at.desc(), FlowMedia.id.desc()).limit(limit))).all())

    async def media_by_ids(self, ids: set[str]) -> dict[str, FlowMedia]:
        return {m.id: m for m in (await self.session.exec(select(FlowMedia).where(FlowMedia.id.in_(ids)))).all()}

    async def record_meta_upload(self, media_id: str, meta_media_id: str, phone_number_id: str, when: datetime) -> None:
        """Commits. A no-op if the file was deleted meanwhile."""
        row = await self.session.get(FlowMedia, media_id)
        if row:
            row.meta_media_id, row.meta_phone_number_id, row.meta_uploaded_at = meta_media_id, phone_number_id, when
            self.session.add(row)
            await self.session.commit()

    # Waits for a contact's reply

    async def open_waits(self, phone_number_id: str, contact_phone: str, now: datetime) -> list[FlowWait]:
        """Newest first."""
        return list((await self.session.exec(
            select(FlowWait)
            .where(FlowWait.phone_number_id == phone_number_id, FlowWait.contact_phone == contact_phone,
                   FlowWait.expires_at > now)
            .order_by(FlowWait.created_at.desc())
        )).all())

    async def put_wait(self, row: dict) -> None:
        """Commits. One row per run: a retried activity, or the run's next wait, replaces it."""
        await self.session.execute(insert(FlowWait).values(**row).on_conflict_do_update(index_elements=["workflow_id"], set_=row))
        await self.session.commit()

    async def clear_wait(self, workflow_id: str) -> None:
        """Commits."""
        await self.session.execute(delete(FlowWait).where(FlowWait.workflow_id == workflow_id))
        await self.session.commit()
