from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.core.security import hash_api_token, new_api_token
from app.models.api_tokens import ApiToken
from app.repositories.api_tokens import ApiTokenRepository


def _listed(row: ApiToken) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "hint": row.hint,
        "scopes": row.scopes,
        "expires_at": row.expires_at,
        "last_used_at": row.last_used_at,
        "created_at": row.created_at,
    }


class ApiTokenService:
    def __init__(self, tokens: ApiTokenRepository):
        self.tokens = tokens

    async def create(self, user_id: str, name: str, scopes: list[str], expires_in_days: int | None) -> dict:
        """The only time the token itself is returned; afterwards only its hash exists."""
        token = new_api_token()
        expires_at = datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None
        row = await self.tokens.create(ApiToken(user_id=user_id, name=name, token_hash=hash_api_token(token),
                                                hint=token[:12], scopes=scopes, expires_at=expires_at))
        return {**_listed(row), "token": token}

    async def list(self, user_id: str) -> list[dict]:
        return [_listed(row) for row in await self.tokens.list(user_id)]

    async def revoke(self, user_id: str, token_id: str) -> None:
        if not await self.tokens.delete(token_id, user_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That token is already revoked")


def get_api_token_service(session: AsyncSession = Depends(get_session)) -> ApiTokenService:
    return ApiTokenService(ApiTokenRepository(session))
