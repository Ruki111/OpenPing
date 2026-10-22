import base64
import json
from datetime import datetime, timedelta

import httpx
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field as PydanticField, model_validator
from sqlalchemy import and_, func, or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse
from modules.broadcasts.model import Broadcast
from modules.contacts.model import Contact
from modules.inbox.service import inbox_session
from modules.environment_variable_settings import settings
from modules.inbox import sender, storage
from modules.inbox.model import Conversation, MediaAsset, MessageKey, SendIntent
from modules.inbox.service import active_scope, changed, conversation_for, scoped_conversation
from modules.middlewares.context import current_user_id
from modules.templates.model import utcnow

router = APIRouter(prefix="/inbox", tags=["inbox"])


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
        from modules.broadcasts.schemas import BroadcastVariables
        BroadcastVariables(variables=self.variables)
        if len(json.dumps(self.variables, allow_nan=False)) > 16384:
            raise ValueError("Template variables exceed the size limit")
        return self


def cursor_encode(conversation):
    return base64.urlsafe_b64encode(json.dumps([conversation.waba_id, conversation.phone_number_id,
        conversation.last_activity_at.isoformat(), conversation.id]).encode()).decode()


def conversation_json(c):
    return {"id": c.id, "contact_id": c.contact_id, "phone": c.phone, "profile_name": c.profile_name,
            "last_activity_at": c.last_activity_at, "last_inbound_at": c.last_inbound_at,
            "unread_count": c.unread_count, "read_seq": c.read_seq, "revision": c.revision,
            "can_reply": bool(c.phone and c.last_inbound_at and c.last_inbound_at > utcnow() - timedelta(hours=24)),
            "replies_enabled": settings.inbox_replies_enabled, "media_enabled": settings.inbox_media_enabled,
            "reactions_enabled": settings.inbox_reactions_enabled}


async def hydrate(session, c, keys, actor=None):
    try:
        bodies = await storage.contents(c, [k.id for k in keys if not k.expired])
        # Errors are content too; retain only one summary per message in this bounded response.
        events = await clickhouse.execute(
            "SELECT message_id, argMaxIf(payload, tuple(transform(upper(JSONExtractString(payload, 'status')), "
            "['READ','DELIVERED','FAILED','SENT','ACCEPTED','UNKNOWN'], [8,7,6,5,4,3], 0), created_at), JSONExtractString(payload, 'kind') != 'reaction') AS event_payload, "
            "argMaxIf(payload, created_at, JSONExtractString(payload, 'kind') = 'reaction') AS reaction FROM inbox_events "
            "WHERE waba_id = {w:String} AND phone_number_id = {p:String} AND conversation_id = {c:String} "
            "AND message_id IN {ids:Array(String)} GROUP BY message_id FORMAT JSONEachRow",
            params={"w": c.waba_id, "p": c.phone_number_id, "c": c.id, "ids": repr([k.id for k in keys])}) if keys else ""
    except Exception as error:
        raise HTTPException(503, "Message history is temporarily unavailable") from error
    event_rows = list(map(json.loads, events.splitlines()))
    event_map = {r["message_id"]: json.loads(r["event_payload"]) if r["event_payload"] else None for r in event_rows}
    reactions = {r["message_id"]: json.loads(r["reaction"]) if r["reaction"] else None for r in event_rows}
    intents = (await session.exec(select(SendIntent).where(SendIntent.message_id.in_([k.id for k in keys])))).all() if keys else []
    states = {i.message_id: i.state for i in intents}
    refs = {body.get("asset_id") for body in bodies.values() if body.get("asset_id")}
    assets = (await session.exec(select(MediaAsset).where(MediaAsset.waba_id == c.waba_id, MediaAsset.phone_number_id == c.phone_number_id,
        or_(MediaAsset.message_id.in_([k.id for k in keys]), MediaAsset.id.in_(refs))))).all() if keys else []
    def media_json(a):
        return {"id": a.id, "state": a.state, "kind": a.kind, "mime": a.mime, "filename": a.filename, "size": a.size}
    media = {a.message_id: media_json(a) for a in assets}
    by_id = {a.id: a for a in assets}
    for mid, body in bodies.items():
        if body.get("asset_id") in by_id:
            media[mid] = media_json(by_id[body["asset_id"]])
    result = []
    for key in keys:
        content = bodies.get(key.id)
        quote = None
        quote_id = ((content or {}).get("raw", {}).get("context") or {}).get("id")
        if quote_id:
            quote = {"wamid": quote_id, "text": "Original message is unavailable"}
            original = (await session.exec(select(MessageKey).where(MessageKey.waba_id == c.waba_id,
                MessageKey.phone_number_id == c.phone_number_id, MessageKey.wamid == quote_id,
                MessageKey.conversation_id == c.id, MessageKey.projected == True))).first()
            if original and not original.expired:
                snapshot = (await storage.contents(c, [original.id])).get(original.id)
                if snapshot:
                    quote["text"] = snapshot.get("text", "Original message")
            elif actor:
                # A quoted broadcast: its send recorded the Meta ID and the text actually sent.
                try:
                    sent = await clickhouse.execute(
                        "SELECT broadcast_id, anyIf(text, text IS NOT NULL) AS text FROM message_events "
                        "WHERE message_id = {m:String} AND phone_number_id = {p:String} AND broadcast_id > 0 "
                        "GROUP BY broadcast_id LIMIT 1 FORMAT JSONEachRow", params={"m": quote_id, "p": c.phone_number_id})
                except (httpx.HTTPError, RuntimeError):
                    sent = ""  # The thread still loads; the quote keeps the generic label.
                found = json.loads(sent) if sent.strip() else None
                broadcast = found and await session.get(Broadcast, int(found["broadcast_id"]))
                if broadcast and broadcast.owner_id == actor and broadcast.waba_id == c.waba_id:
                    quote["text"] = f"Broadcast {broadcast.name}: {found['text']}" if found["text"] \
                        else f"Reply to broadcast: {broadcast.name}. Original sent text is unavailable."
        result.append({"id": key.id, "seq": key.seq, "direction": key.direction, "wamid": key.wamid,
            "created_at": key.created_at, "provider_at": key.provider_at,
            "content": content or {"type": "expired", "text": "Message content has expired or is unavailable"},
            "state": states.get(key.id), "event": event_map.get(key.id), "reaction": reactions.get(key.id), "media": media.get(key.id), "quote": quote})
    return result


@router.get("/conversations")
async def conversations(q: str = Query(default="", max_length=200), unread: bool = False,
                        cursor: str | None = Query(default=None, max_length=1024), limit: int = Query(default=50, ge=1, le=100),
                        session: AsyncSession = Depends(inbox_session)):
    waba, number, _ = await active_scope(session)
    query = select(Conversation).where(Conversation.waba_id == waba,
                                      Conversation.phone_number_id == number)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.outerjoin(Contact, Contact.id == Conversation.contact_id).where(or_(
            Conversation.profile_name.ilike(f"%{escaped}%", escape="\\"),
            Conversation.phone.ilike(f"%{escaped}%", escape="\\"), Contact.name.ilike(f"%{escaped}%", escape="\\")))
    if unread:
        query = query.where(Conversation.unread_count > 0)
    if cursor:
        try:
            w, p, timestamp, cid = json.loads(base64.urlsafe_b64decode(cursor))
            when = datetime.fromisoformat(timestamp)
            if (w, p) != (waba, number) or not when.tzinfo:
                raise ValueError()
        except Exception as error:
            raise HTTPException(422, "Invalid conversation cursor") from error
        query = query.where(or_(Conversation.last_activity_at < when, and_(Conversation.last_activity_at == when, Conversation.id < cid)))
    rows = (await session.exec(query.order_by(Conversation.last_activity_at.desc(), Conversation.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    unavailable = False
    try:
        previews = await storage.previews(waba, number, [c.last_message_id for c in page if c.last_message_id])
    except Exception:
        previews, unavailable = {}, True
    return {"conversations": [{**conversation_json(c), "preview": previews.get(c.last_message_id), "content_unavailable": unavailable} for c in page],
            "content_unavailable": unavailable, "next_cursor": cursor_encode(page[-1]) if len(rows) > limit else None}


@router.post("/conversations")
async def start_conversation(body: StartBody, session: AsyncSession = Depends(inbox_session)):
    contact = await session.get(Contact, body.contact_id)
    if not contact or not contact.phone_digits:
        raise HTTPException(404, "Contact not found")
    if not settings.meta_sending_configured:
        raise HTTPException(409, "Connect WhatsApp first")
    waba, number, _ = await active_scope(session)
    c = await conversation_for(session, waba, number,
                               contact.phone_digits, contact.name, phone=contact.phone_digits)
    await changed(session, c, "conversation")
    await session.commit()
    await session.refresh(c)
    return conversation_json(c)


# ponytail: the newest broadcasts on this number, then the newest messages in them; widen both if
# threads need deeper broadcast history.
_BROADCAST_SCAN, _BROADCAST_MESSAGES = 200, 50
_BROADCAST_SENT = f"""
    SELECT broadcast_id, argMaxIf(text, event_ts, isNotNull(text)) AS sent_text,
           minIf(event_ts, isNotNull(text)) AS sent_at, max({clickhouse.STATE}) AS state
    FROM message_events
    WHERE broadcast_id IN {{ids:Array(UInt64)}} AND contact_id = {{contact:UInt64}}
    GROUP BY broadcast_id HAVING countIf(isNotNull(text)) > 0
    ORDER BY sent_at DESC LIMIT {_BROADCAST_MESSAGES}
    FORMAT JSONEachRow
"""


async def broadcast_messages(session, c, actor) -> list[dict]:
    """Broadcast templates sent to this conversation's contact, with the exact text sent. Only
    sends since the text was recorded have it. Like quoted replies, a campaign's name is shown to
    its owner only."""
    if c.contact_id is None:
        return []
    campaigns = {b_id: (owner, name) for b_id, owner, name in (await session.exec(
        select(Broadcast.id, Broadcast.owner_id, Broadcast.name)
        .where(Broadcast.waba_id == c.waba_id, Broadcast.phone_number_id == c.phone_number_id)
        .order_by(Broadcast.id.desc()).limit(_BROADCAST_SCAN))).all()}
    if not campaigns:
        return []
    try:
        rows = await clickhouse.execute(_BROADCAST_SENT, params={"ids": repr(list(campaigns)), "contact": c.contact_id})
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "Message history is temporarily unavailable") from error
    result = []
    for row in map(json.loads, rows.splitlines()):
        owner, name = campaigns[int(row["broadcast_id"])]
        state = clickhouse.STATES[row["state"]]
        result.append({
            "broadcast_id": int(row["broadcast_id"]),
            "name": name if owner == actor else None,
            "text": row["sent_text"],
            "sent_at": row["sent_at"].replace(" ", "T") + "Z",
            "state": "UNKNOWN" if state == "IN_FLIGHT" else state,
        })
    return result


@router.get("/conversations/{cid}/messages")
async def messages(cid: str, request: Request, before_seq: int | None = Query(default=None, ge=1),
                   limit: int = Query(default=50, ge=1, le=100), session: AsyncSession = Depends(inbox_session)):
    c = await scoped_conversation(session, cid)
    query = select(MessageKey).where(MessageKey.conversation_id == cid, MessageKey.projected == True)
    if before_seq is not None:
        query = query.where(MessageKey.seq < before_seq)
    keys = (await session.exec(query.order_by(MessageKey.seq.desc()).limit(limit + 1))).all()
    page = list(reversed(keys[:limit]))
    actor = current_user_id(request)
    return {"conversation": conversation_json(c), "messages": await hydrate(session, c, page, actor),
            "broadcasts": await broadcast_messages(session, c, actor),
            "before_seq": page[0].seq if len(keys) > limit else None, "through_seq": page[-1].seq if page else 0,
            "revision": c.revision}


@router.post("/conversations/{cid}/read")
async def read(cid: str, body: ReadBody, background: BackgroundTasks, session: AsyncSession = Depends(inbox_session)):
    c = await scoped_conversation(session, cid, for_update=True)
    through = min(body.through_seq, c.next_seq)
    if through > c.read_seq:
        c.read_seq = through
        c.unread_count = (await session.exec(select(func.count()).select_from(MessageKey).where(
            MessageKey.conversation_id == cid, MessageKey.projected == True, MessageKey.direction == "IN", MessageKey.seq > through))).one()
        await changed(session, c, "read")
        await session.commit()
        from modules.inbox.worker import acknowledge_read
        background.add_task(acknowledge_read, cid)
        await session.refresh(c)
    return conversation_json(c)


@router.post("/conversations/{cid}/messages", status_code=202)
async def send(cid: str, body: SendBody, request: Request, session: AsyncSession = Depends(inbox_session)):
    try:
        key, intent = await sender.stage(session, cid, current_user_id(request), body.model_dump())
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "Reply staging is incomplete. Check the thread before sending again.") from error
    return {"message_id": key.id, "state": intent.state}

