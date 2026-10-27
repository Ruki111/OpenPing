"""Files for flow message steps. A flow runs for months, so its files live here rather than with
inbox attachments, which are cleaned up a day after upload unless a reply uses them.

Each file is checked against WhatsApp's limits on upload, kept privately, and uploaded to Meta
when a step first sends it. Meta media IDs expire after 30 days, so an ID is reused for
REUSE_FOR and then the file is uploaded again."""

import asyncio
import hashlib
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

from modules.environment_variable_settings import settings
from modules.flow_workflow.model import FlowMedia
from modules.flow_workflow.node_catalog import MEDIA_NODES, NODE_CATALOG, MediaKind  # noqa: F401  (route imports MediaKind from here)
from modules.inbox.media import LIMITS as INBOX_LIMITS
from modules.inbox.media import MIMES, LocalObjects, validate_codecs, validate_outgoing_image, validate_type
from modules.templates.model import utcnow

STATIC_STICKER = 100 * 1024
ANIMATED_STICKER = 500 * 1024
LIMITS = {**INBOX_LIMITS, "sticker": ANIMATED_STICKER}
REUSE_FOR = timedelta(days=25)

# Browsers name some types differently from Meta's list.
MIME_ALIASES = {
    "audio/x-m4a": "audio/mp4", "audio/m4a": "audio/mp4", "audio/mp3": "audio/mpeg", "audio/x-aac": "audio/aac",
    "audio/opus": "audio/ogg", "audio/x-amr": "audio/amr", "image/jpg": "image/jpeg", "video/3gp": "video/3gpp",
}
BY_EXTENSION = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
    ".mp4": "video/mp4", ".3gp": "video/3gpp", ".aac": "audio/aac", ".amr": "audio/amr", ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".txt": "text/plain", ".pdf": "application/pdf",
    ".doc": "application/msword", ".xls": "application/vnd.ms-excel", ".ppt": "application/vnd.ms-powerpoint",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


class FlowObjects(LocalObjects):
    def __init__(self):
        self.root = Path(settings.flow_media_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)


def media_json(m: FlowMedia) -> dict:
    return {"id": m.id, "kind": m.kind, "mime": m.mime, "filename": m.filename, "size": m.size,
            "animated": m.animated, "created_at": m.created_at}


def webp_info(head: bytes) -> tuple[bool, int, int]:
    """(animated, width, height) from a WebP file's first chunk header."""
    if not (head.startswith(b"RIFF") and head[8:12] == b"WEBP") or len(head) < 30:
        raise ValueError("Stickers must be WebP files")
    chunk = head[12:16]
    if chunk == b"VP8X":
        animated = bool(head[20] & 0x02)
        return animated, int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1
    if chunk == b"VP8 ":
        return False, int.from_bytes(head[26:28], "little") & 0x3FFF, int.from_bytes(head[28:30], "little") & 0x3FFF
    if chunk == b"VP8L":
        bits = int.from_bytes(head[21:25], "little")
        return False, (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise ValueError("Unreadable WebP file")


async def audio_channels(path) -> int | None:
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(process.communicate(), timeout=15)
    streams = json.loads(out or b"{}").get("streams", [])
    return streams[0].get("channels") if streams else None


async def check_file(path, mime: str, kind: str, size: int) -> bool:
    """Raises ValueError unless WhatsApp accepts the file as this kind. Returns whether a sticker
    is animated."""
    if kind == "sticker":
        if mime != "image/webp":
            raise ValueError("Stickers must be WebP files")
        with open(path, "rb") as f:
            animated, width, height = webp_info(f.read(64))
        if (width, height) != (512, 512):
            raise ValueError(f"Stickers must be 512 × 512 pixels; this one is {width} × {height}")
        if size > (ANIMATED_STICKER if animated else STATIC_STICKER):
            raise ValueError("Animated stickers can be up to 500 KB" if animated else "Static stickers can be up to 100 KB")
        return animated
    validate_type(path, mime, kind, size)
    if kind == "image":
        validate_outgoing_image(path, mime)
    await validate_codecs(path, kind)
    if mime == "audio/ogg" and await audio_channels(path) != 1:
        raise ValueError("OGG audio must be mono for WhatsApp")
    return False


async def upload(owner_id: int, kind: str, file: UploadFile, service) -> dict:
    """service: FlowService (imported there; it imports this module)."""
    if kind not in LIMITS:
        raise HTTPException(422, "Unknown file kind")
    mime = (file.content_type or "").split(";", 1)[0].lower()
    mime = MIME_ALIASES.get(mime, mime)
    if mime not in MIMES[kind]:
        # Some browsers send no type (or a generic one) for .amr, .opus and Office files.
        mime = BY_EXTENSION.get(Path(file.filename or "").suffix.lower(), mime)
    if mime not in MIMES[kind]:
        raise HTTPException(422, f"WhatsApp can't send this file type as {'a' if kind != 'image' else 'an'} {kind}")
    objects, key = FlowObjects(), str(uuid4())
    fd, temporary = tempfile.mkstemp(dir=objects.root)
    size, digest = 0, hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := await file.read(65536):
                size += len(chunk)
                if size > LIMITS[kind]:
                    raise HTTPException(413, "The file is bigger than WhatsApp allows for this type")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        try:
            animated = await check_file(temporary, mime, kind, size)
        except (ValueError, asyncio.TimeoutError) as error:
            raise HTTPException(422, str(error) or "The file could not be checked") from error
        objects.commit(temporary, key)
    finally:
        Path(temporary).unlink(missing_ok=True)
        await file.close()
    media = await service.save_media(FlowMedia(owner_id=owner_id, kind=kind, mime=mime, size=size, animated=animated,
                                               filename=Path(file.filename or kind).name[:240], object_key=key))
    return media_json(media)


def file_response(media: FlowMedia) -> FileResponse:
    path = FlowObjects().path(media.object_key)
    if not path.is_file():
        raise HTTPException(410, "File is no longer stored")
    return FileResponse(path, media_type=media.mime, filename=media.filename,
                        content_disposition_type="attachment" if media.kind == "document" else "inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600",
                                 "Content-Security-Policy": "sandbox"})


def file_refs(node: dict) -> list[tuple[int, str]]:
    """(media id, expected kind) for each library file a step sends."""
    props, out = node["properties"], []
    if node["type"] in MEDIA_NODES and props.get("source") == "file" and props.get("media_id"):
        out.append((props["media_id"], MEDIA_NODES[node["type"]]))
    header = props.get("header") or {}
    if node["type"] == "send_buttons" and header.get("type") in ("image", "video", "document") \
            and header.get("source") == "file" and header.get("media_id"):
        out.append((header["media_id"], header["type"]))
    # A template's header file, for a template step or a message step's fallback template.
    for template in (props, props.get("fallback_template") or {}):
        header = template.get("header_media") or {}
        if header.get("source") == "file" and header.get("media_id"):
            out.append((header["media_id"], header["format"]))
    return out


def needs_upload(media: FlowMedia, phone_number_id: str) -> bool:
    return not (media.meta_media_id and media.meta_phone_number_id == phone_number_id
                and media.meta_uploaded_at and media.meta_uploaded_at > utcnow() - REUSE_FOR)
