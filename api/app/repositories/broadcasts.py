import json
from datetime import datetime

from sqlalchemy import func, text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.broadcasts import Broadcast
from app.models.templates import utcnow

# Compare-and-set writes on the broadcast row. Each matches only the state the sender expects, so a
# pause, a cancel or another worker makes it a no-op instead of a double send.
_TAKE_NEXT = text("""
    UPDATE broadcasts SET taken_through = :new, in_flight = CAST(:ids AS jsonb), updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND taken_through = :old AND in_flight = '[]'::jsonb
""")
_TAKE_RETRY = text("""
    UPDATE broadcasts SET retry = '[]'::jsonb, in_flight = CAST(:ids AS jsonb), updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND retry = CAST(:ids AS jsonb) AND in_flight = '[]'::jsonb
""")
# Recorded: the contacts leave in_flight; those Meta refused without sending
# join retry.
_RECORDED = text("""
    UPDATE broadcasts SET in_flight = '[]'::jsonb, retry = retry || CAST(:again AS jsonb), updated_at = now()
    WHERE id = :id AND in_flight = CAST(:ids AS jsonb)
""")
_SKIP_RETRY = text("""
    UPDATE broadcasts SET retry = '[]'::jsonb, updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND retry = CAST(:ids AS jsonb) AND in_flight = '[]'::jsonb
""")
_SKIP_NEXT = text("""
    UPDATE broadcasts SET taken_through = :new, updated_at = now()
    WHERE id = :id AND status = 'SENDING' AND taken_through = :old AND in_flight = '[]'::jsonb
""")


class BroadcastRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()

    async def flush(self) -> None:
        await self.session.flush()

    async def refresh(self, broadcast: Broadcast) -> None:
        await self.session.refresh(broadcast)

    def add(self, broadcast: Broadcast) -> None:
        self.session.add(broadcast)

    async def get(self, broadcast_id: str) -> Broadcast | None:
        return await self.session.get(Broadcast, broadcast_id)

    async def get_fresh(self, broadcast_id: str) -> Broadcast:
        return (await self.session.exec(
            select(Broadcast).where(Broadcast.id == broadcast_id).execution_options(populate_existing=True))).one()

    async def find_by_request_key(self, owner_id: str, key: str) -> Broadcast | None:
        return (await self.session.exec(
            select(Broadcast).where(Broadcast.owner_id == owner_id, Broadcast.request_key == key))).first()

    async def list_page(self, owner_id: str, offset: int, limit: int) -> tuple[list[Broadcast], int]:
        query = select(Broadcast).where(Broadcast.owner_id == owner_id)
        total = (await self.session.exec(select(func.count()).select_from(query.subquery()))).one()
        rows = (await self.session.exec(query.order_by(Broadcast.created_at.desc(), Broadcast.id.desc()).offset(offset).limit(limit))).all()
        return list(rows), total

    async def scopes(self, ids: set[str]) -> dict[str, tuple]:
        """broadcast id -> (waba_id, phone_number_id)."""
        return {bid: (waba, number) for bid, waba, number in (await self.session.exec(
            select(Broadcast.id, Broadcast.waba_id, Broadcast.phone_number_id).where(Broadcast.id.in_(ids)))).all()}

    async def unfinished_ids(self) -> list[str]:
        return list((await self.session.exec(
            select(Broadcast.id).where(Broadcast.status.in_(("QUEUED", "SENDING", "WAITING"))))).all())

    async def stuck_queued_ids(self, due_before: datetime) -> list[str]:
        """QUEUED since before due_before: a running workflow would have moved them on by now."""
        return list((await self.session.exec(
            select(Broadcast.id).where(Broadcast.status == "QUEUED", Broadcast.run_after < due_before))).all())

    async def sending_numbers(self) -> set[str]:
        """Numbers an unfinished broadcast sends from."""
        return set((await self.session.exec(
            select(Broadcast.phone_number_id).where(
                Broadcast.status.in_(("QUEUED", "SENDING", "WAITING")),
                Broadcast.phone_number_id.is_not(None),
            ).distinct()
        )).all())

    async def set_status_if(self, broadcast_id: str, allowed: tuple[str, ...], values: dict) -> bool:
        """Commits. False if the broadcast wasn't in an allowed status."""
        result = await self.session.execute(
            update(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status.in_(allowed)).values(**values))
        await self.session.commit()
        return bool(result.rowcount)

    async def set_status_unless(self, broadcast_id: str, keep: tuple[str, ...], values: dict) -> None:
        """Commits. Leaves a broadcast in a `keep` status alone."""
        await self.session.execute(
            update(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status.not_in(keep)).values(**values))
        await self.session.commit()

    async def queue_template_paused(self, template_id: str) -> list[str]:
        """Re-queue broadcasts the workflow paused because Meta paused this template (132015);
        uncommitted. Their ids, to wake once committed."""
        return list((await self.session.execute(
            update(Broadcast)
            .where(Broadcast.template_id == template_id, Broadcast.status == "PAUSED", Broadcast.pause_code == 132015)
            .values(status="QUEUED", status_reason=None, pause_code=None, run_after=utcnow(), updated_at=utcnow())
            .returning(Broadcast.id)
        )).scalars().all())

    async def fail_template_paused(self, broadcast_id: str, reason: str) -> bool:
        """FAILED only while still the workflow's 132015 pause; commits. False if an operator's
        pause, a Resume, a reinstatement or a cancel changed the row first."""
        result = await self.session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, Broadcast.status == "PAUSED", Broadcast.pause_code == 132015)
            .values(status="FAILED", status_reason=reason, pause_code=None, completed_at=utcnow(), updated_at=utcnow()))
        await self.session.commit()
        return bool(result.rowcount)

    async def complete(self, broadcast_id: str) -> bool:
        """COMPLETED unless cancelled; uncommitted. False if it was cancelled."""
        return (await self.session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, Broadcast.status != "CANCELLED")
            .values(status="COMPLETED", completed_at=utcnow(), updated_at=utcnow())
            .returning(Broadcast.id)
        )).first() is not None

    async def release_for_retry(self, broadcast_id: str, contact_ids: list[str]) -> None:
        await self.session.execute(
            text("UPDATE broadcasts SET retry = retry || CAST(:ids AS jsonb) WHERE id = :id AND status <> 'SENDING'"),
            {"ids": json.dumps(contact_ids), "id": broadcast_id},
        )

    # Sender compare-and-sets; each commits and returns whether the row matched.

    async def _cas(self, statement, **params) -> bool:
        params = {k: json.dumps(v) if isinstance(v, list) else v for k, v in params.items()}
        result = await self.session.execute(statement, params)
        await self.session.commit()
        return bool(result.rowcount)

    async def take_next(self, broadcast_id: str, old: str, new: str, ids: list[str]) -> bool:
        return await self._cas(_TAKE_NEXT, id=broadcast_id, old=old, new=new, ids=ids)

    async def queue_held_back(self, broadcast_id: str, contact_ids: list[str]) -> bool:
        """Add contacts to retry and clear retry_held_back, once; uncommitted. False if already done."""
        return (await self.session.execute(
            text("UPDATE broadcasts SET retry = retry || CAST(:ids AS jsonb), retry_held_back = FALSE, "
                 "updated_at = now() WHERE id = :id AND retry_held_back RETURNING id"),
            {"ids": json.dumps(contact_ids), "id": broadcast_id},
        )).first() is not None

    async def take_retry(self, broadcast_id: str, ids: list[str]) -> bool:
        return await self._cas(_TAKE_RETRY, id=broadcast_id, ids=ids)

    async def recorded(self, broadcast_id: str, ids: list[str], again: list[str]) -> bool:
        return await self._cas(_RECORDED, id=broadcast_id, ids=ids, again=again)

    async def skip_retry(self, broadcast_id: str, ids: list[str]) -> bool:
        return await self._cas(_SKIP_RETRY, id=broadcast_id, ids=ids)

    async def skip_next(self, broadcast_id: str, old: str, new: str) -> bool:
        return await self._cas(_SKIP_NEXT, id=broadcast_id, old=old, new=new)
