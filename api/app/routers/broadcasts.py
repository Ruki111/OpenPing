from fastapi import APIRouter, Depends, File, Query, Request, UploadFile

from app.controllers import broadcasts as controller
from app.schemas.broadcasts import BroadcastCreate, BroadcastPreview, BroadcastTest
from app.services.broadcasts import BroadcastService, get_broadcast_service
from app.middlewares.permissions import require_permissions
from app.models.role_enums import RolePermission

router = APIRouter(prefix="/broadcasts", tags=["broadcasts"])


@router.get("/templates")
async def list_sendable_templates(
    request: Request,
    service: BroadcastService = Depends(get_broadcast_service),
):
    """Approved templates plus the variables each one needs at send time."""
    return await controller.list_sendable_templates(request, service)


@router.get("/allowance")
async def daily_allowance():
    """Meta's daily messaging limit and what is left of it."""
    return await controller.daily_allowance()


@router.get("")
async def list_broadcasts(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    service: BroadcastService = Depends(get_broadcast_service),
):
    return await controller.list_broadcasts(request, service, limit=limit, offset=offset)


@router.post("")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def create_broadcast(
    request: Request,
    body: BroadcastCreate,
    service: BroadcastService = Depends(get_broadcast_service),
):
    """Queue a template broadcast now or at scheduled_at; poll GET /broadcasts/{id} for worker
    progress."""
    return await controller.create_broadcast(request, body, service)


@router.post("/test")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def send_test(
    request: Request,
    body: BroadcastTest,
    service: BroadcastService = Depends(get_broadcast_service),
):
    """Send the message for real to one contact, without creating a broadcast."""
    return await controller.send_test(request, body, service)


@router.post("/media")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def upload_media(request: Request, file: UploadFile = File(...)):
    """Upload an attachment for use as variables.header.media_id. Sends nothing."""
    return await controller.upload_media(file)


@router.post("/preview")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def preview_broadcast(
    request: Request,
    body: BroadcastPreview,
    service: BroadcastService = Depends(get_broadcast_service),
):
    return await controller.preview_broadcast(request, body, service)


@router.get("/{broadcast_id}")
async def get_broadcast(
    request: Request,
    broadcast_id: int,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    service: BroadcastService = Depends(get_broadcast_service),
):
    return await controller.get_broadcast(
        request, broadcast_id, service, limit=limit, offset=offset
    )


@router.get("/{broadcast_id}/report")
async def broadcast_report(
    request: Request, broadcast_id: int, service: BroadcastService = Depends(get_broadcast_service)
):
    """ClickHouse recipient counts matching GET /broadcasts/{id}; briefly delayed after webhooks,
    503 if unavailable."""
    return await controller.broadcast_report(request, broadcast_id, service)


@router.post("/{broadcast_id}/retry")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def retry_broadcast(
    request: Request,
    broadcast_id: int,
    include_unknown: bool = Query(
        False,
        description=(
            "Also re-send recipients left IN_FLIGHT by a fan-out that died "
            "before recording an outcome. Meta may already have accepted "
            "these, so this can duplicate."
        ),
    ),
    service: BroadcastService = Depends(get_broadcast_service),
):
    """Resume a broadcast that stopped part way. PENDING recipients only,
    unless include_unknown is set."""
    return await controller.retry_broadcast(request, broadcast_id, service, include_unknown)


@router.post("/{broadcast_id}/pause")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def pause_broadcast(
    request: Request, broadcast_id: int, service: BroadcastService = Depends(get_broadcast_service)
):
    """Stop after the current chunk. Resume continues the pending recipients."""
    return await controller.pause_broadcast(request, broadcast_id, service)


@router.post("/{broadcast_id}/cancel")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def cancel_broadcast(
    request: Request, broadcast_id: int, service: BroadcastService = Depends(get_broadcast_service)
):
    """Stop for good. Pending recipients are never sent."""
    return await controller.cancel_broadcast(request, broadcast_id, service)


@router.get("/{broadcast_id}/export.csv")
async def export_broadcast(
    request: Request, broadcast_id: int, service: BroadcastService = Depends(get_broadcast_service)
):
    return await controller.export_broadcast(request, broadcast_id, service)
