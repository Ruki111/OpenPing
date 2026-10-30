from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Request, UploadFile, WebSocket
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.ids import Id
from app.controllers import inbox as controller
from app.services.inbox import inbox_session
from app.schemas.inbox import ReadBody, SendBody, StartBody

router = APIRouter(prefix="/inbox", tags=["inbox"])
media_router = APIRouter(prefix="/inbox/media", tags=["inbox"])


@router.get("/conversations")
async def conversations(q: str = Query(default="", max_length=200), unread: bool = False,
                        cursor: str | None = Query(default=None, max_length=1024), limit: int = Query(default=50, ge=1, le=100),
                        session: AsyncSession = Depends(inbox_session)):
    return await controller.conversations(session, q, unread, cursor, limit)


@router.post("/conversations")
async def start_conversation(body: StartBody, session: AsyncSession = Depends(inbox_session)):
    return await controller.start_conversation(session, body.contact_id)


@router.get("/conversations/{cid}/messages")
async def messages(cid: Id, request: Request, before_seq: int | None = Query(default=None, ge=1),
                   limit: int = Query(default=50, ge=1, le=100), session: AsyncSession = Depends(inbox_session)):
    return await controller.messages(session, request, cid, before_seq, limit)


@router.post("/conversations/{cid}/read")
async def read(cid: Id, body: ReadBody, background: BackgroundTasks, session: AsyncSession = Depends(inbox_session)):
    return await controller.read(session, background, cid, body.through_seq)


@router.websocket("/live")
async def live(websocket: WebSocket):
    await controller.live(websocket)


@router.post("/conversations/{cid}/messages", status_code=202)
async def send(cid: Id, body: SendBody, request: Request, session: AsyncSession = Depends(inbox_session)):
    return await controller.send(session, request, cid, body.model_dump())


@media_router.post("", status_code=201)
async def upload(file: UploadFile = File(), kind: str = Query(), session: AsyncSession = Depends(inbox_session)):
    return await controller.upload(session, file, kind)


@media_router.get("/{asset_id}")
async def download(asset_id: Id, session: AsyncSession = Depends(inbox_session)):
    return await controller.download(session, asset_id)


@media_router.post("/{asset_id}/retry", status_code=202)
async def retry_download(asset_id: Id, session: AsyncSession = Depends(inbox_session)):
    return await controller.retry_download(session, asset_id)
