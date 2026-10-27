from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.user.model import User
from modules.user_roles.model import Role


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def count(self) -> int:
        return (await self.session.exec(select(func.count()).select_from(User))).one()

    async def get(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def with_role(self, user_id: int) -> tuple[User, Role] | None:
        # One round trip, not two: the auth middleware runs this before every authenticated request.
        return (await self.session.exec(
            select(User, Role).join(Role, User.role_id == Role.id).where(User.id == user_id))).first()

    async def exists_with_role(self, user_id: int) -> bool:
        return (
            await self.session.exec(select(User.id).join(Role, User.role_id == Role.id).where(User.id == user_id))
        ).first() is not None

    async def get_by_email(self, email: str) -> User | None:
        return (await self.session.exec(select(User).where(User.email == email))).first()

    async def save(self, user: User) -> User:
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user
