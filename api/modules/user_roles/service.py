from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.user_roles.enums import RolePermission, UserRoleType
from modules.user_roles.model import Role
from modules.user_roles.repository import RoleRepository

ADMIN_ROLE_NAME = "admin"


class RoleService:
    def __init__(self, repo: RoleRepository):
        self.repo = repo

    async def get_or_create_admin_role(self) -> Role:
        role = await self.repo.get_by_name(ADMIN_ROLE_NAME)
        if role:
            return role
        return await self.repo.add(
            Role(
                name=ADMIN_ROLE_NAME,
                role_type=UserRoleType.ADMIN,
                permissions=list(RolePermission),
            )
        )


def get_role_service(session: AsyncSession = Depends(get_session)) -> RoleService:
    return RoleService(RoleRepository(session))
