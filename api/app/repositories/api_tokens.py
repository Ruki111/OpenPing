from datetime import datetime

from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.api_tokens import ApiToken


class ApiTokenRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, row: ApiToken) -> ApiToken:
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def by_hash(self, token_hash: str) -> ApiToken | None:
        return (await self.session.exec(select(ApiToken).where(ApiToken.token_hash == token_hash))).first()

    async def touch(self, token_id: str, at: datetime) -> None:
        await self.session.execute(update(ApiToken).where(ApiToken.id == token_id).values(last_used_at=at))
        await self.session.commit()

    async def list(self, user_id: str) -> list[ApiToken]:
        query = select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at.desc())
        return list((await self.session.exec(query)).all())

    async def delete_all(self, user_id: str) -> int:
        result = await self.session.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
        await self.session.commit()
        return result.rowcount

    async def delete(self, token_id: str, user_id: str) -> int:
        result = await self.session.execute(delete(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user_id))
        await self.session.commit()
        return result.rowcount
