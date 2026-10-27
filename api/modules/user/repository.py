from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.user.model import User


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def count(self) -> int:
        return (await self.session.exec(select(func.count()).select_from(User))).one()

    async def get(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        return (await self.session.exec(select(User).where(User.email == email))).first()

    async def save(self, user: User) -> User:
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user
