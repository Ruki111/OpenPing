from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.settings import settings
from app.models.sessions import UserSession


def _oldest_alive() -> datetime:
    """A login cookie dies after jwt_expire_minutes, and its session with it."""
    return datetime.now(timezone.utc) - timedelta(minutes=settings.jwt_expire_minutes)


class SessionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, user_id: str, device: str, kind: str) -> UserSession:
        await self.session.execute(delete(UserSession).where(UserSession.user_id == user_id, UserSession.created_at < _oldest_alive()))
        row = UserSession(user_id=user_id, device=device, kind=kind)
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def get(self, session_id: str, user_id: str) -> UserSession | None:
        row = await self.session.get(UserSession, session_id)
        return row if row is not None and row.user_id == user_id and row.created_at >= _oldest_alive() else None

    async def touch(self, session_id: str, at: datetime) -> None:
        await self.session.execute(update(UserSession).where(UserSession.id == session_id).values(last_seen_at=at))
        await self.session.commit()

    async def list(self, user_id: str) -> list[UserSession]:
        query = select(UserSession).where(UserSession.user_id == user_id, UserSession.created_at >= _oldest_alive())
        return list((await self.session.exec(query.order_by(UserSession.last_seen_at.desc()))).all())

    async def delete(self, session_id: str, user_id: str) -> int:
        result = await self.session.execute(delete(UserSession).where(UserSession.id == session_id, UserSession.user_id == user_id))
        await self.session.commit()
        return result.rowcount

    async def delete_except(self, user_id: str, keep: str | None) -> int:
        query = delete(UserSession).where(UserSession.user_id == user_id)
        if keep is not None:
            query = query.where(UserSession.id != keep)
        result = await self.session.execute(query)
        await self.session.commit()
        return result.rowcount
