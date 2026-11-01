"""Private, bounded attachment transfers. Object keys never contain user paths."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.whatsapp_connection import active_scope
from app.core.settings import settings
from app.core import whatsapp_client as whatsapp

# WhatsApp's sticker limits: 500 KB animated, 100 KB static.
STATIC_STICKER = 100 * 1024
ANIMATED_STICKER = 500 * 1024
LIMITS = {"image": 5 * 1024**2, "audio": 16 * 1024**2, "video": 16 * 1024**2, "document": 100 * 1024**2, "sticker": ANIMATED_STICKER}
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
        "image/webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP",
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
    if kind == "sticker" and not webp_info(head)[0] and size > STATIC_STICKER:
        raise ValueError("Static stickers can be up to 100 KB")


def header(path, size=64):
    with open(path, "rb") as file:
        return file.read(size)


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
    # Read from the header: ffprobe can't size an animated WebP.
    if kind == "sticker":
        if webp_info(header(path))[1:] != (512, 512):
            raise ValueError("WebP stickers must be 512 by 512 pixels")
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
    if kind == "audio" and (video or not audio or any(s.get("codec_name") not in {"aac", "amr_nb", "amr_wb", "mp3", "opus"} for s in audio)):
        raise ValueError("Unsupported audio codec")


def checksum_matches(expected, actual):
    return expected in {actual.hex(), base64.b64encode(actual).decode()}


async def retrieve(asset):
    from app.core.db import engine
    from app.core.whatsapp_connection import uses_environment
    async with AsyncSession(engine) as session:
        waba, number, connection = await active_scope(session)
    if (asset.waba_id, asset.phone_number_id) != (waba, number):
        raise ValueError("Original media sender is disconnected")
    token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    meta = whatsapp.connect(token)
    metadata = await meta.get_media(asset.provider_id, phone_number_id=asset.phone_number_id)
    mime = str(metadata.get("mime_type", asset.mime)).split(";", 1)[0].lower()
    if asset.kind not in LIMITS or mime not in MIMES[asset.kind]:
        raise ValueError("Unsupported inbound attachment type")
    if metadata.get("file_size") and int(metadata["file_size"]) > LIMITS[asset.kind]:
        raise ValueError("Inbound attachment exceeds size limit")
    objects = LocalObjects()
    fd, temporary = tempfile.mkstemp(dir=objects.root)
    digest, size = hashlib.sha256(), 0
    try:
        # The SDK only sends the token to Meta's HTTPS media hosts and stops past the size limit.
        with os.fdopen(fd, "wb") as output:
            fd = None
            async for chunk in meta.iter_media(str(metadata.get("url", "")), max_bytes=LIMITS[asset.kind]):
                size += len(chunk)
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
        # Meta's 512 x 512 rule is for stickers sent through the API; received ones come in any size.
        if asset.kind != "sticker":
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
        return await whatsapp.connect(access_token, client=client).upload_message_media(
            file_name=asset.filename, file_type=asset.mime, content=file, phone_number_id=asset.phone_number_id)
