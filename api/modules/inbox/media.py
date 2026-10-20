"""Private, bounded attachment transfers. Object keys never contain user paths."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.inbox.service import active_scope, inbox_session
from modules.environment_variable_settings import settings
from modules.inbox.model import MediaAsset
from modules.whatsapp import client as whatsapp

router = APIRouter(prefix="/inbox/media", tags=["inbox"])
LIMITS = {"image": 5 * 1024**2, "audio": 16 * 1024**2, "video": 16 * 1024**2, "document": 100 * 1024**2, "sticker": 100 * 1024}
MIMES = {
    "image": {"image/jpeg", "image/png"}, "audio": {"audio/aac", "audio/amr", "audio/mpeg", "audio/mp4", "audio/ogg"},
    "video": {"video/mp4", "video/3gpp"}, "sticker": {"image/webp"},
    "document": {"text/plain", "application/pdf", "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
}


class LocalObjects:
    def __init__(self):
        self.root = Path(settings.inbox_media_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, key):
        if not re.fullmatch(r"[0-9a-f-]{36}", key):
            raise ValueError("Invalid private object key")
        return self.root / key

    def commit(self, temporary, key):
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path(key))
        # Persist directory entry as well as file bytes.
        fd = os.open(self.root, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def validate_type(path, mime, kind, size):
    if kind not in LIMITS or mime not in MIMES[kind] or size <= 0 or size > LIMITS[kind]:
        raise ValueError("Unsupported attachment type or size")
    with open(path, "rb") as file:
        head = file.read(4096)
    signatures = {
        "image/jpeg": head.startswith(b"\xff\xd8\xff"), "image/png": head.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP" and b"ANIM" not in head and not (head[12:16] == b"VP8X" and len(head) > 20 and head[20] & 2),
        "application/pdf": head.startswith(b"%PDF-"), "audio/ogg": head.startswith(b"OggS") and b"OpusHead" in head,
        "audio/amr": head.startswith(b"#!AMR"), "audio/aac": head.startswith(b"ADIF") or head[:1] == b"\xff",
        "audio/mpeg": head.startswith(b"ID3") or head[:1] == b"\xff",
        "audio/mp4": head[4:8] == b"ftyp", "video/mp4": head[4:8] == b"ftyp", "video/3gpp": head[4:8] == b"ftyp",
        "text/plain": b"\x00" not in head,
    }
    if mime.startswith("application/vnd.openxmlformats"):
        valid = head.startswith(b"PK\x03\x04")
    elif mime in {"application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint"}:
        valid = head.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
    else:
        valid = signatures.get(mime, False)
    if not valid:
        raise ValueError("File bytes do not match a supported attachment format")


def validate_outgoing_image(path, mime):
    # Meta accepts the send, then fails it (131053) unless the image is 8-bit RGB/RGBA.
    with open(path, "rb") as file:
        data = file.read()  # bounded by the 5 MiB image limit
    if mime == "image/png":
        if data[12:16] != b"IHDR" or data[24] != 8 or data[25] not in (2, 6):
            raise ValueError("PNG images must be 8-bit RGB or RGBA for WhatsApp")
    elif mime == "image/jpeg" and jpeg_frame(data) != (8, 3):
        raise ValueError("JPEG images must be 8-bit RGB (not CMYK, grayscale or 12-bit) for WhatsApp")


def jpeg_frame(data):
    """(precision, components) from the first SOF header, or None if unreadable."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in (0x01, *range(0xD0, 0xD8)):  # no length field
            i += 2
            continue
        if marker in (0xD9, 0xDA):  # EOI/SOS before any frame header
            return None
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return (data[i + 4], data[i + 9]) if i + 10 <= len(data) else None
        i += 2 + length
    return None


async def validate_codecs(path, kind):
    if kind not in {"audio", "video", "sticker"}:
        return
    try:
        process = await asyncio.create_subprocess_exec("ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,width,height", "-of", "json", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise ValueError("Media codec validation is unavailable") from error
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout=15)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise ValueError("Media codec validation timed out")
    streams = json.loads(out).get("streams", []) if process.returncode == 0 else []
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if kind == "video" and (len(video) != 1 or video[0].get("codec_name") != "h264" or len(audio) > 1 or any(s.get("codec_name") != "aac" for s in audio)):
        raise ValueError("Video requires H.264 and at most one AAC audio stream")
    if kind == "sticker" and (len(video) != 1 or video[0].get("codec_name") != "webp" or video[0].get("width") != 512 or video[0].get("height") != 512 or audio):
        raise ValueError("Static WebP stickers must be 512 by 512 pixels")
    if kind == "audio" and (video or not audio or any(s.get("codec_name") not in {"aac", "amr_nb", "amr_wb", "mp3", "opus"} for s in audio)):
        raise ValueError("Unsupported audio codec")


def checksum_matches(expected, actual):
    return expected in {actual.hex(), base64.b64encode(actual).decode()}


@router.post("", status_code=201)
async def upload(file: UploadFile = File(), kind: str = Query(), session: AsyncSession = Depends(inbox_session)):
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
        session.add(asset)
        await session.commit()
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        Path(temporary).unlink(missing_ok=True)
        await file.close()
    return {"id": asset_id, "state": "READY", "kind": kind, "filename": asset.filename}


@router.get("/{asset_id}")
async def download(asset_id: str, session: AsyncSession = Depends(inbox_session)):
    asset = await session.get(MediaAsset, asset_id)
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


async def retrieve(asset):
    from modules.db.session import engine
    from modules.whatsapp.connection import uses_environment
    async with AsyncSession(engine) as session:
        waba, number, connection = await active_scope(session)
    if (asset.waba_id, asset.phone_number_id) != (waba, number):
        raise ValueError("Original media sender is disconnected")
    token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    metadata = await whatsapp._request("GET", asset.provider_id, params={"phone_number_id": asset.phone_number_id}, access_token=token)
    mime = str(metadata.get("mime_type", asset.mime)).split(";", 1)[0].lower()
    if asset.kind not in LIMITS or mime not in MIMES[asset.kind]:
        raise ValueError("Unsupported inbound attachment type")
    if metadata.get("file_size") and int(metadata["file_size"]) > LIMITS[asset.kind]:
        raise ValueError("Inbound attachment exceeds size limit")
    url = str(metadata.get("url", ""))
    parsed = urlsplit(url)
    allowed = (".facebook.com", ".fbsbx.com", ".whatsapp.net")
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(allowed) or parsed.port not in {None, 443} or parsed.username:
        raise ValueError("Untrusted provider media URL")
    objects = LocalObjects()
    fd, temporary = tempfile.mkstemp(dir=objects.root)
    digest, size = hashlib.sha256(), 0
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as client:
            async with client.stream("GET", url, headers={"Authorization": f"Bearer {token}"}) as response:
                response.raise_for_status()
                if response.is_redirect:
                    raise ValueError("Media redirects are not followed")
                with os.fdopen(fd, "wb") as output:
                    fd = None
                    async for chunk in response.aiter_bytes(65536):
                        size += len(chunk)
                        if size > LIMITS[asset.kind]:
                            raise ValueError("Inbound attachment exceeds size limit")
                        digest.update(chunk)
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
        for expected in (asset.checksum, metadata.get("sha256")):
            if expected and not checksum_matches(str(expected), digest.digest()):
                raise ValueError("Attachment checksum mismatch")
        if metadata.get("file_size") and int(metadata["file_size"]) != size:
            raise ValueError("Attachment size does not match provider metadata")
        validate_type(temporary, mime, asset.kind, size)
        await validate_codecs(temporary, asset.kind)
        objects.commit(temporary, asset.object_key)
    finally:
        if fd is not None:
            os.close(fd)
        Path(temporary).unlink(missing_ok=True)
    return {"mime": mime, "size": size, "checksum": digest.hexdigest(), "state": "READY"}


async def provider_upload(asset, *, client=None, access_token=None):
    path = LocalObjects().path(asset.object_key)
    if not path.is_file():
        raise ValueError("Private attachment is unavailable")
    with path.open("rb") as file:
        result = await whatsapp._request("POST", f"{asset.phone_number_id}/media", client=client,
            data={"messaging_product": "whatsapp", "type": asset.mime}, files={"file": (asset.filename, file, asset.mime)}, access_token=access_token)
    if not result.get("id"):
        raise ValueError("Provider upload returned no media identifier")
    return str(result["id"])


@router.post("/{asset_id}/retry", status_code=202)
async def retry_download(asset_id: str, session: AsyncSession = Depends(inbox_session)):
    from sqlalchemy.dialects.postgresql import insert
    from sqlmodel import select
    from modules.inbox.model import Conversation, Job, MessageKey
    from modules.inbox.service import changed, stable
    from modules.templates.model import utcnow
    asset = (await session.exec(select(MediaAsset).where(MediaAsset.id == asset_id).with_for_update())).first()
    waba, number, _ = await active_scope(session)
    if not asset or (asset.waba_id, asset.phone_number_id) != (waba, number):
        raise HTTPException(404, "Attachment not found")
    if asset.state != "FAILED" or not asset.provider_id:
        raise HTTPException(409, "Only failed incoming downloads can be retried")
    asset.state = "PENDING"
    session.add(asset)
    await session.execute(insert(Job).values(id=stable("job", "media", asset.id), kind="media", reference=asset.id,
        scope=asset.phone_number_id, state="PENDING", attempts=0, generation=0, due_at=utcnow()).on_conflict_do_update(
            index_elements=["kind", "reference"], set_={"state": "PENDING", "attempts": 0, "due_at": utcnow(), "generation": Job.generation + 1}))
    if asset.message_id:
        key = await session.get(MessageKey, asset.message_id)
        c = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
        await changed(session, c, "media", key.id)
    await session.commit()
    return {"id": asset_id, "state": "PENDING"}
