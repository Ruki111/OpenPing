from fastapi import APIRouter, Depends, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.controllers import whatsapp as controller
from app.schemas.whatsapp import ConnectionRequest

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


@router.get("/connection")
async def get_connection(request: Request, session: AsyncSession = Depends(get_session)):
    """Connection status. Any signed-in user may ask — the dashboard gate
    does — but webhook details only go to someone who can manage it."""
    return await controller.get_connection(request, session)


@router.put("/connection")
async def put_connection(
    request: Request, body: ConnectionRequest, session: AsyncSession = Depends(get_session)
):
    return await controller.put_connection(request, body, session)


@router.delete("/connection")
async def delete_connection(request: Request, session: AsyncSession = Depends(get_session)):
    return await controller.delete_connection(request, session)
