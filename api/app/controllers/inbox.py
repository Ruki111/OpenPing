import asyncio
import base64
import json
import os
import tempfile
import hashlib
import logging
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import BackgroundTasks, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from jwt import InvalidTokenError

from app.core.settings import settings
from app.workers import inbox_sender as sender
from app.workers.inbox_realtime import notifications, templates_channel
from app.services import inbox as service
from app.utils.inbox_media import (
    LIMITS,
    MIMES,
    LocalObjects,
    validate_codecs,
    validate_outgoing_image,
    validate_type,
)
from app.models.inbox import MediaAsset
from app.dependencies import current_user_id
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_scope

logger = logging.getLogger(__name__)
AUTH_INTERVAL = 15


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


def _cursor(cursor, waba, number):
    try:
        w, p, timestamp, cid = json.loads(base64.urlsafe_b64decode(cursor))
        when, cid = datetime.fromisoformat(timestamp), str(UUID(cid))
        if (w, p) != (waba, number) or not when.tzinfo:
            raise ValueError()
    except Exception as error:
        raise HTTPException(422, "Invalid conversation cursor") from error
    return when, cid


async def conversations(session, q, unread, cursor, limit):
    waba, number, _ = await active_scope(session)
    after = _cursor(cursor, waba, number) if cursor else None
    rows = await service.conversations_page(session, waba, number, q, unread, after, limit)
    page = rows[:limit]
    unavailable = False
    try:
        previews = await service.previews(waba, number, [c.last_message_id for c in page if c.last_message_id])
    except Exception:
        previews, unavailable = {}, True
    return {"conversations": [{**conversation_json(c), "preview": previews.get(c.last_message_id), "content_unavailable": unavailable} for c in page],
            "content_unavailable": unavailable, "next_cursor": cursor_encode(page[-1]) if len(rows) > limit else None}


async def start_conversation(session, contact_id):
    return conversation_json(await service.start_conversation(session, contact_id))


async def messages(session, request: Request, cid, before_seq, limit):
    c, keys = await service.messages_page(session, cid, before_seq, limit)
    page = list(reversed(keys[:limit]))
    actor = current_user_id(request)
    return {"conversation": conversation_json(c), "messages": await service.hydrate(session, c, page, actor),
            "broadcasts": await service.broadcast_messages(session, c, actor),
            "before_seq": page[0].seq if len(keys) > limit else None, "through_seq": page[-1].seq if page else 0,
            "revision": c.revision}


async def read(session, background: BackgroundTasks, cid, through_seq):
    c, moved = await service.mark_read(session, cid, through_seq)
    if moved:
        from app.workers.inbox_worker import acknowledge_read
        background.add_task(acknowledge_read, cid)
    return conversation_json(c)


async def send(session, request: Request, cid, body):
    try:
        key = await sender.stage(session, cid, current_user_id(request), body)
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "The reply could not be queued. Check the thread before sending again.") from error
    return {"message_id": key.id, "state": "QUEUED"}


async def upload(session, file: UploadFile, kind: str):
    if not settings.inbox_media_enabled:
        raise HTTPException(409, "Attachments are not enabled")
    waba, number, _ = await active_scope(session)
    if not waba or not number or kind not in LIMITS:
        raise HTTPException(422, "Invalid sender or attachment kind")
    mime = (file.content_type or "").split(";", 1)[0].lower()
    if mime not in MIMES[kind]:
        raise HTTPException(422, "Unsupported MIME type")
    objects, asset_id = LocalObjects(), str(uuid4())
    fd, temporary = tempfile.mkstemp(dir=objects.root)
    size, digest = 0, hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := await file.read(65536):
                size += len(chunk)
                if size > LIMITS[kind]:
                    raise HTTPException(413, "Attachment exceeds the size limit")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        validate_type(temporary, mime, kind, size)
        if kind == "image":
            validate_outgoing_image(temporary, mime)
        await validate_codecs(temporary, kind)
        objects.commit(temporary, asset_id)
        asset = MediaAsset(id=asset_id, waba_id=waba, phone_number_id=number,
            object_key=asset_id, mime=mime, kind=kind, filename=Path(file.filename or "attachment").name[:256],
            checksum=digest.hexdigest(), size=size, state="READY")
        await service.save_asset(session, asset)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        Path(temporary).unlink(missing_ok=True)
        await file.close()
    return {"id": asset_id, "state": "READY", "kind": kind, "filename": asset.filename}


async def download(session, asset_id: str):
    asset = await service.get_asset(session, asset_id)
    waba, number, _ = await active_scope(session)
    if not asset or (asset.waba_id, asset.phone_number_id) != (waba, number):
        raise HTTPException(404, "Attachment not found")
    if asset.state == "EXPIRED":
        raise HTTPException(410, "Attachment has expired")
    if asset.state != "READY":
        raise HTTPException(409, f"Attachment is {asset.state.lower()}")
    path = LocalObjects().path(asset.object_key)
    if not path.is_file():
        raise HTTPException(503, "Attachment file is temporarily unavailable")
    return FileResponse(path, media_type=asset.mime, filename=asset.filename,
        content_disposition_type="attachment" if asset.kind == "document" else "inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "Content-Security-Policy": "sandbox"})


async def retry_download(session, asset_id):
    await service.retry_download(session, asset_id)
    return {"id": asset_id, "state": "PENDING"}


def allowed_origin(websocket):
    origin = websocket.headers.get("origin", "")
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        return False
    allowed = {settings.frontend_url.rstrip("/"), *settings.resolved_cors_origins}
    scheme = "https" if websocket.url.scheme == "wss" else "http"
    return origin in allowed or (parsed.scheme == scheme and parsed.netloc == websocket.headers.get("host"))


async def live(websocket: WebSocket):
    # HTTP middleware does not authenticate WebSockets; validate cookies and Origin explicitly.
    if not allowed_origin(websocket):
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get(settings.jwt_cookie_name, "")
    try:
        scope = await service.authorized_scope(token)
    except InvalidTokenError:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    if not notifications.available:
        await websocket.close(code=1013, reason="Live updates temporarily unavailable")
        return
    channel = templates_channel(scope[0]) if websocket.query_params.get("events") == "templates" else scope
    queue = notifications.subscribe(channel)
    receive = asyncio.create_task(websocket.receive())
    pending = asyncio.create_task(queue.get())
    next_auth = monotonic() + AUTH_INTERVAL
    awaiting_pong = False

    async def emit(payload):
        await asyncio.wait_for(websocket.send_json(payload), timeout=5)

    try:
        # Register before ready so the client's catch-up cannot race subscription setup.
        await emit({"type": "ready"})
        while True:
            if monotonic() >= next_auth:
                if await service.authorized_scope(token) != scope:
                    raise InvalidTokenError("WhatsApp scope changed")
                if awaiting_pong:
                    await websocket.close(code=1013, reason="Heartbeat timed out")
                    break
                next_auth = monotonic() + AUTH_INTERVAL
                await emit({"type": "ping"})
                awaiting_pong = True
            done, _ = await asyncio.wait({receive, pending}, timeout=max(0, next_auth - monotonic()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if receive in done:
                frame = receive.result()
                if frame["type"] == "websocket.disconnect":
                    break
                if frame.get("text") != '{"type":"pong"}':
                    await websocket.close(code=1008, reason="Unsupported frame")
                    break
                awaiting_pong = False
                receive = asyncio.create_task(websocket.receive())
            if pending in done:
                payload = pending.result()
                if payload["type"] == "unavailable":
                    await websocket.close(code=1013, reason="Live updates reconnecting")
                    break
                await emit(payload)
                pending = asyncio.create_task(queue.get())
    except InvalidTokenError:
        await websocket.close(code=4401, reason="Session or WhatsApp connection changed")
    except (WebSocketDisconnect, OSError):
        pass
    except TimeoutError:
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live connection timed out")
    except Exception:
        logger.warning("Inbox live session interrupted")
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live updates temporarily unavailable")
    finally:
        notifications.unsubscribe(channel, queue)
        receive.cancel()
        pending.cancel()
        await asyncio.gather(receive, pending, return_exceptions=True)
