from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.middlewares import require_permissions
from modules.templates import controller
from modules.templates.schema import TemplateCreate
from modules.user_roles.enums_model import RolePermission

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("")
async def list_templates(
    request: Request,
    limit: int = Query(10, ge=1, le=200),
    offset: int = Query(0, ge=0),
    template_status: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
):
    return await controller.list_templates(
        request, session, limit=limit, offset=offset, template_status=template_status
    )


@router.post("")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def create_template(
    request: Request,
    body: TemplateCreate,
    session: AsyncSession = Depends(get_session),
):
    return await controller.create_template(request, body, session)


@router.post("/media")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def upload_media_sample(
    request: Request,
    file: UploadFile = File(...),
):
    """Upload a header sample to Meta and return the handle a template needs."""
    return await controller.upload_media_sample(file)


@router.post("/sync")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def sync_templates(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Reconcile local statuses against Meta. Complements the webhook."""
    return await controller.sync_templates(request, session)


@router.put("/{template_id}")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def update_template(
    request: Request,
    template_id: int,
    body: TemplateCreate,
    session: AsyncSession = Depends(get_session),
):
    """Resubmit a template. Meta replaces components wholesale, so the body is
    the complete template, not a patch."""
    return await controller.update_template(request, template_id, body, session)


@router.delete("/{template_id}")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def delete_template(
    request: Request,
    template_id: int,
    session: AsyncSession = Depends(get_session),
):
    return await controller.delete_template(request, template_id, session)
