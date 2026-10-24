from fastapi import APIRouter, Depends, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.middlewares import require_permissions
from modules.uploads import controller
from modules.user_roles.enums_model import RolePermission

router = APIRouter(prefix="/contacts/uploads", tags=["contacts"])


# The file is the raw request body (not multipart), read as it arrives.
@router.post("/headers")
@require_permissions(RolePermission.CREATE_CONTACT)
async def read_headers(request: Request, file_name: str = Query(min_length=1, max_length=255)):
    return await controller.read_headers(request, file_name)


@router.post("")
@require_permissions(RolePermission.CREATE_CONTACT)
async def create_upload(
    request: Request,
    file_name: str = Query(min_length=1, max_length=255),
    mapping: str | None = Query(None, max_length=10_000),
    session: AsyncSession = Depends(get_session),
):
    return await controller.create_upload(request, file_name, mapping, session)


@router.get("")
async def list_uploads(
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    return await controller.list_uploads(session, limit=limit, offset=offset)


@router.get("/{upload_id}")
async def get_upload(upload_id: int, session: AsyncSession = Depends(get_session)):
    return await controller.get_upload(upload_id, session)
