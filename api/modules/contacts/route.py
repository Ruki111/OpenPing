from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.contacts import controller
from modules.contacts.schemas import ContactCreate
from modules.db.session import get_session
from modules.middlewares import require_permissions
from modules.user_roles.enums import RolePermission

router = APIRouter(prefix="/contacts", tags=["contacts"])


@router.get("")
async def list_contacts(
    request: Request,
    limit: int = Query(10, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: Optional[str] = None,
    sort: str = "id",
    order: str = "desc",
    session: AsyncSession = Depends(get_session),
):
    return await controller.list_contacts(
        request, session, limit=limit, offset=offset, q=q, sort=sort, order=order
    )


@router.post("")
@require_permissions(RolePermission.CREATE_CONTACT)
async def create_contact(
    request: Request,
    body: ContactCreate,
    session: AsyncSession = Depends(get_session),
):
    return await controller.create_contact(request, body, session)


@router.post("/parse-headers")
@require_permissions(RolePermission.CREATE_CONTACT)
async def parse_contact_headers(
    request: Request,
    file: UploadFile = File(...),
):
    return await controller.parse_contact_headers(file)


@router.post("/upload")
@require_permissions(RolePermission.CREATE_CONTACT)
async def upload_contacts(
    request: Request,
    file: UploadFile = File(...),
    mapping: Optional[str] = Form(None),
    session: AsyncSession = Depends(get_session),
):
    return await controller.upload_contacts(request, file, session, mapping)


@router.put("/{contact_id}/opt-out")
@require_permissions(RolePermission.CREATE_CONTACT)
async def opt_out_contact(
    request: Request, contact_id: int, session: AsyncSession = Depends(get_session)
):
    """Exclude this number from every future broadcast."""
    return await controller.set_opt_out(request, contact_id, True, session)


@router.delete("/{contact_id}/opt-out")
@require_permissions(RolePermission.CREATE_CONTACT)
async def opt_in_contact(
    request: Request, contact_id: int, session: AsyncSession = Depends(get_session)
):
    return await controller.set_opt_out(request, contact_id, False, session)
