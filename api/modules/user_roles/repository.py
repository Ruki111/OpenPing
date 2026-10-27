from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.user_roles.model import Role


class RoleRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_name(self, name: str) -> Role | None:
        return (await self.session.exec(select(Role).where(Role.name == name))).first()

    async def add(self, role: Role) -> Role:
        # Flush, not commit: the caller's transaction (signup) commits it with the user.
        self.session.add(role)
        await self.session.flush()
        return role
