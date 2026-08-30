from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts import controller
from modules.broadcasts.schemas import BroadcastCreate, BroadcastPreview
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
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    """Queue a template send to every selected contact.

    Returns as soon as the recipients are recorded; the fan-out runs in the
    background. Poll GET /broadcasts/{id} for progress.
    """
    return await controller.create_broadcast(request, body, session, background_tasks)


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


@router.post("/{broadcast_id}/retry")
@require_permissions(RolePermission.CREATE_BROADCAST)
async def retry_broadcast(
    request: Request,
    broadcast_id: int,
    background_tasks: BackgroundTasks,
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
    return await controller.retry_broadcast(
        request, broadcast_id, session, background_tasks, include_unknown
    )
