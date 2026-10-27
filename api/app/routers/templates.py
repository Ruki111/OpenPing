from fastapi import APIRouter, Depends, File, Query, Request, UploadFile

from app.middlewares.permissions import require_permissions
from app.controllers import templates as controller
from app.schemas.templates import TemplateCreate
from app.services.templates import TemplateService, get_template_service
from app.models.role_enums import RolePermission

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("")
async def list_templates(
    request: Request,
    limit: int = Query(10, ge=1, le=200),
    offset: int = Query(0, ge=0),
    template_status: str | None = Query(default=None, alias="status"),
    service: TemplateService = Depends(get_template_service),
):
    return await controller.list_templates(
        service, limit=limit, offset=offset, template_status=template_status
    )


@router.post("")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def create_template(
    request: Request,
    body: TemplateCreate,
    service: TemplateService = Depends(get_template_service),
):
    return await controller.create_template(request, body, service)


@router.post("/media")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def upload_media_sample(
    request: Request,
    file: UploadFile = File(...),
    service: TemplateService = Depends(get_template_service),
):
    """Upload a header sample to Meta and return the handle a template needs."""
    return await controller.upload_media_sample(file, service)


@router.post("/sync")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def sync_templates(
    request: Request,
    service: TemplateService = Depends(get_template_service),
):
    """Reconcile local statuses against Meta. Complements the webhook."""
    return await controller.sync_templates(service)


@router.put("/{template_id}")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def update_template(
    request: Request,
    template_id: int,
    body: TemplateCreate,
    service: TemplateService = Depends(get_template_service),
):
    """Resubmit a template. Meta replaces components wholesale, so the body is
    the complete template, not a patch."""
    return await controller.update_template(template_id, body, service)


@router.delete("/{template_id}")
@require_permissions(RolePermission.CREATE_TEMPLATE)
async def delete_template(
    request: Request,
    template_id: int,
    service: TemplateService = Depends(get_template_service),
):
    return await controller.delete_template(template_id, service)
