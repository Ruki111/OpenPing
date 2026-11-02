from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.repositories.sessions import SessionRepository


class SessionService:
    def __init__(self, sessions: SessionRepository):
        self.sessions = sessions

    async def list(self, user_id: str, current: str | None) -> list[dict]:
        rows = await self.sessions.list(user_id)
        listed = [
            {
                "id": row.id,
                "device": row.device,
                "kind": row.kind,
                "signed_in_at": row.created_at,
                "last_seen_at": row.last_seen_at,
                "current": row.id == current,
            }
            for row in rows
        ]
        return sorted(listed, key=lambda item: not item["current"])

    async def revoke(self, user_id: str, session_id: str, current: str | None) -> None:
        if session_id == current:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "That's this device. Use Log out instead.")
        if not await self.sessions.delete(session_id, user_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That device is already signed out")

    async def revoke_others(self, user_id: str, current: str | None) -> int:
        return await self.sessions.delete_except(user_id, current)

    async def end(self, user_id: str, session_id: str) -> None:
        await self.sessions.delete(session_id, user_id)


def get_session_service(session: AsyncSession = Depends(get_session)) -> SessionService:
    return SessionService(SessionRepository(session))
