from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts import controller
from modules.broadcasts.schemas import BroadcastCreate, BroadcastPreview, BroadcastTest
from modules.db.session import get_session
from modules.middlewares import require_permissions
from modules.user_roles.enums import RolePermission

router = APIRouter(prefix="/broadcasts", tags=["broadcasts"])


@router.get("/templates")
async def list_sendable_templates(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Approved templates plus the variables each one needs at send time."""
    return await controller.list_sendable_templates(request, session)


@router.get("/allowance")
async def daily_allowance():
    """Meta's daily messaging limit and what is left of it."""
    return await controller.daily_allowance()


@router.get("")
async def list_broadcasts(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    return await controller.list_broadcasts(request, session, limit=limit, offset=offset)


@router.post("")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def create_broadcast(
    request: Request,
    body: BroadcastCreate,
    session: AsyncSession = Depends(get_session),
):
    """Queue a template send to every selected contact, now or at scheduled_at.

    Returns as soon as the recipients are recorded; the worker does the
    fan-out. Poll GET /broadcasts/{id} for progress.
    """
    return await controller.create_broadcast(request, body, session)


@router.post("/test")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def send_test(
    request: Request,
    body: BroadcastTest,
    session: AsyncSession = Depends(get_session),
):
    """Send the message for real to one contact, without creating a broadcast."""
    return await controller.send_test(request, body, session)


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
    session: AsyncSession = Depends(get_session),
):
    return await controller.preview_broadcast(request, body, session)


@router.get("/{broadcast_id}")
async def get_broadcast(
    request: Request,
    broadcast_id: int,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    return await controller.get_broadcast(
        request, broadcast_id, session, limit=limit, offset=offset
    )


@router.get("/{broadcast_id}/report")
async def broadcast_report(
    request: Request, broadcast_id: int, session: AsyncSession = Depends(get_session)
):
    """Recipient counts by status, read from ClickHouse.

    Same count keys as GET /broadcasts/{id}. Lags webhooks by about a second;
    503 while ClickHouse is unreachable.
    """
    return await controller.broadcast_report(request, broadcast_id, session)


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
    session: AsyncSession = Depends(get_session),
):
    """Resume a broadcast that stopped part way. PENDING recipients only,
    unless include_unknown is set."""
    return await controller.retry_broadcast(request, broadcast_id, session, include_unknown)


@router.post("/{broadcast_id}/pause")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def pause_broadcast(
    request: Request, broadcast_id: int, session: AsyncSession = Depends(get_session)
):
    """Stop after the current chunk. Resume continues the pending recipients."""
    return await controller.pause_broadcast(request, broadcast_id, session)


@router.post("/{broadcast_id}/cancel")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def cancel_broadcast(
    request: Request, broadcast_id: int, session: AsyncSession = Depends(get_session)
):
    """Stop for good. Pending recipients are never sent."""
    return await controller.cancel_broadcast(request, broadcast_id, session)


@router.get("/{broadcast_id}/export.csv")
async def export_broadcast(
    request: Request, broadcast_id: int, session: AsyncSession = Depends(get_session)
):
    return await controller.export_broadcast(request, broadcast_id, session)
