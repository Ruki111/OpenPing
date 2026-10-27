from fastapi import APIRouter, Depends, Query, Request

from app.middlewares.permissions import require_permissions
from app.controllers import uploads as controller
from app.services.uploads import UploadService, get_upload_service
from app.models.role_enums import RolePermission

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
    service: UploadService = Depends(get_upload_service),
):
    return await controller.create_upload(request, file_name, mapping, service)


@router.get("")
async def list_uploads(
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    service: UploadService = Depends(get_upload_service),
):
    return await controller.list_uploads(service, limit=limit, offset=offset)


@router.get("/{upload_id}")
async def get_upload(upload_id: int, service: UploadService = Depends(get_upload_service)):
    return await controller.get_upload(upload_id, service)
