from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from modules.contacts import controller
from modules.contacts.schemas import ContactCreate
from modules.contacts.service import ContactService, get_contact_service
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
    service: ContactService = Depends(get_contact_service),
):
    return await controller.list_contacts(
        service, limit=limit, offset=offset, q=q, sort=sort, order=order
    )


@router.post("")
@require_permissions(RolePermission.CREATE_CONTACT)
async def create_contact(
    request: Request,
    body: ContactCreate,
    service: ContactService = Depends(get_contact_service),
):
    return await controller.create_contact(request, body, service)


@router.put("/{contact_id}/opt-out")
@require_permissions(RolePermission.CREATE_CONTACT)
async def opt_out_contact(
    request: Request, contact_id: int, service: ContactService = Depends(get_contact_service)
):
    """Exclude this number from every future broadcast."""
    return await controller.set_opt_out(service, contact_id, True)


@router.delete("/{contact_id}/opt-out")
@require_permissions(RolePermission.CREATE_CONTACT)
async def opt_in_contact(
    request: Request, contact_id: int, service: ContactService = Depends(get_contact_service)
):
    return await controller.set_opt_out(service, contact_id, False)
