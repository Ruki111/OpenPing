from fastapi import APIRouter, Depends, Query, Request

from app.models.ids import Id
from app.controllers import uploads as controller
from app.services.uploads import UploadService, get_upload_service

router = APIRouter(prefix="/contacts/uploads", tags=["contacts"])


# The file is the raw request body (not multipart), read as it arrives.
@router.post("/headers")
async def read_headers(request: Request, file_name: str = Query(min_length=1, max_length=255)):
    return await controller.read_headers(request, file_name)


@router.post("")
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
async def get_upload(upload_id: Id, service: UploadService = Depends(get_upload_service)):
    return await controller.get_upload(upload_id, service)
