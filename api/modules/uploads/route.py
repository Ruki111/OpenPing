from fastapi import APIRouter, Depends, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.middlewares import require_permissions
from modules.uploads import controller
from modules.uploads.controller import UploadCreate, UploadFinish, UploadRows
from modules.user_roles.enums import RolePermission

router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post("")
@require_permissions(RolePermission.CREATE_CONTACT)
async def create_upload(request: Request, body: UploadCreate, session: AsyncSession = Depends(get_session)):
    return await controller.create_upload(request, body, session)


@router.post("/{upload_id}/rows")
@require_permissions(RolePermission.CREATE_CONTACT)
async def add_rows(
    request: Request, upload_id: int, body: UploadRows, session: AsyncSession = Depends(get_session)
):
    return await controller.add_rows(request, upload_id, body, session)


@router.post("/{upload_id}/finish")
@require_permissions(RolePermission.CREATE_CONTACT)
async def finish_upload(
    request: Request, upload_id: int, body: UploadFinish, session: AsyncSession = Depends(get_session)
):
    return await controller.finish_upload(request, upload_id, body, session)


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
