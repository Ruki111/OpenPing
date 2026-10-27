import json
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field as PydanticField, model_validator
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.inbox import controller
from modules.inbox.service import inbox_session
from modules.messages.payload import TemplateVariables

router = APIRouter(prefix="/inbox", tags=["inbox"])
media_router = APIRouter(prefix="/inbox/media", tags=["inbox"])


class ReadBody(BaseModel):
    through_seq: int = PydanticField(ge=0)


class StartBody(BaseModel):
    contact_id: int


class SendBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "template", "image", "audio", "video", "document", "sticker", "reaction"] = "text"
    text: str = PydanticField(default="", max_length=4096)
    template_id: int | None = None
    variables: dict = PydanticField(default_factory=dict)
    asset_id: str | None = PydanticField(default=None, max_length=36)
    reply_to: str | None = PydanticField(default=None, max_length=36)
    emoji: str = PydanticField(default="", max_length=16)
    resend_of: str | None = PydanticField(default=None, max_length=36)
    confirm_duplicate_risk: bool = False

    @model_validator(mode="after")
    def valid_content(self):
        if self.type == "text" and not self.text.strip():
            raise ValueError("Text cannot be empty")
        if self.type == "template" and not self.template_id:
            raise ValueError("An approved template is required")
        if self.type in {"image", "audio", "video", "document", "sticker"} and not self.asset_id:
            raise ValueError("An uploaded attachment is required")
        if self.type == "reaction" and not self.reply_to:
            raise ValueError("A reaction target is required")
        media_types = {"image", "audio", "video", "document", "sticker"}
        if self.asset_id and self.type not in media_types:
            raise ValueError("Only attachment messages may reference a media asset")
        if self.type != "template" and (self.template_id is not None or self.variables):
            raise ValueError("Template fields require a template message")
        if self.type in {"audio", "sticker", "reaction", "template"} and self.text:
            raise ValueError("This message type does not accept a caption or text body")
        if self.type in {"image", "video", "document"} and len(self.text) > 1024:
            raise ValueError("Attachment captions must be at most 1024 characters")
        if self.type != "reaction" and self.emoji:
            raise ValueError("Emoji fields require a reaction message")
        TemplateVariables(variables=self.variables)
        if len(json.dumps(self.variables, allow_nan=False)) > 16384:
            raise ValueError("Template variables exceed the size limit")
        return self


@router.get("/conversations")
async def conversations(q: str = Query(default="", max_length=200), unread: bool = False,
                        cursor: str | None = Query(default=None, max_length=1024), limit: int = Query(default=50, ge=1, le=100),
                        session: AsyncSession = Depends(inbox_session)):
    return await controller.conversations(session, q, unread, cursor, limit)


@router.post("/conversations")
async def start_conversation(body: StartBody, session: AsyncSession = Depends(inbox_session)):
    return await controller.start_conversation(session, body.contact_id)


@router.get("/conversations/{cid}/messages")
async def messages(cid: str, request: Request, before_seq: int | None = Query(default=None, ge=1),
                   limit: int = Query(default=50, ge=1, le=100), session: AsyncSession = Depends(inbox_session)):
    return await controller.messages(session, request, cid, before_seq, limit)


@router.post("/conversations/{cid}/read")
async def read(cid: str, body: ReadBody, background: BackgroundTasks, session: AsyncSession = Depends(inbox_session)):
    return await controller.read(session, background, cid, body.through_seq)


@router.post("/conversations/{cid}/messages", status_code=202)
async def send(cid: str, body: SendBody, request: Request, session: AsyncSession = Depends(inbox_session)):
    return await controller.send(session, request, cid, body.model_dump())


@media_router.post("", status_code=201)
async def upload(file: UploadFile = File(), kind: str = Query(), session: AsyncSession = Depends(inbox_session)):
    return await controller.upload(session, file, kind)


@media_router.get("/{asset_id}")
async def download(asset_id: str, session: AsyncSession = Depends(inbox_session)):
    return await controller.download(session, asset_id)


@media_router.post("/{asset_id}/retry", status_code=202)
async def retry_download(asset_id: str, session: AsyncSession = Depends(inbox_session)):
    return await controller.retry_download(session, asset_id)
