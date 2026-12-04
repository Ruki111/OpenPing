"""Turns any image people upload into one WhatsApp sends: an 8-bit RGB JPEG or RGB/RGBA PNG of at
most 5 MB. A JPEG or PNG that already fits is kept byte for byte; anything else (WebP, HEIC from an
iPhone, AVIF, GIF, BMP, TIFF, a CMYK or 16-bit file, a photo over 5 MB) is converted.

Transparent images stay PNG so a logo keeps its transparency; everything else becomes JPEG, which
is far smaller for photos. Only the first frame of an animated image is kept.

Stickers become 512 × 512 WebP: the image is fitted inside the square on a transparent background
(the editor in the app crops it first, so it usually fills the square), then compressed to WhatsApp's
100 KB (static) or 500 KB (animated). An animation stays animated."""

import io
import tempfile
from pathlib import Path

import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

from app.utils.inbox_media import ANIMATED_STICKER, LIMITS, STATIC_STICKER, validate_outgoing_image, webp_info

pillow_heif.register_heif_opener()

# What WhatsApp takes (5 MB) and what people may upload before conversion.
TARGET = LIMITS["image"]
UPLOAD_LIMIT = 25 * 1024**2
# A small file can still decode to a huge bitmap (a "decompression bomb"): refuse past 50 megapixels.
MAX_PIXELS = 50_000_000
# Shrinking stops here: a smaller image isn't worth sending.
MIN_SIDE = 320
QUALITIES = (90, 82, 74)
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
STICKER = 512
STICKER_QUALITIES = (90, 80, 70, 60, 50, 40, 30)
# Frames kept from a long animation (each 512 × 512 frame is 1 MB in memory).
MAX_FRAMES = 120


def _fits(path: Path, fmt: str | None, size: int) -> bool:
    mime = {"JPEG": "image/jpeg", "PNG": "image/png"}.get(fmt or "")
    if not mime or size > TARGET:
        return False
    try:
        validate_outgoing_image(path, mime)
    except (ValueError, IndexError):
        return False
    return True


def _has_alpha(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
        return image.getextrema()[-1][0] < 255  # an alpha channel that is fully opaque isn't transparency
    return "transparency" in image.info


def _flatten(image: Image.Image) -> Image.Image:
    """8-bit RGB, with any transparency on white."""
    if image.mode.startswith("I") or image.mode == "F":
        # 16/32-bit greyscale to 8 bits by its bit depth, so white stays white. Through float first:
        # Pillow can't read the range of a big-endian 16-bit image (I;16B, from some TIFFs).
        sixteen = image.mode.startswith("I;16")
        image = image.convert("F")
        low, high = image.getextrema()
        if sixteen or 0 <= low and high <= 65535:
            top = 255 if high <= 255 and not sixteen else 65535
            image = image.point(lambda v: v * 255 / top)
        else:  # values outside any usual range: stretch what's there
            span = (high - low) or 1
            image = image.point(lambda v: (v - low) * 255 / span)
        image = image.convert("L")
    if image.mode in ("RGBA", "LA", "PA", "P", "RGBa", "La") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _encode(image: Image.Image, mime: str, quality: int) -> bytes:
    out = io.BytesIO()
    if mime == "image/png":
        image.save(out, "PNG", optimize=True)
    else:
        image.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
    return out.getvalue()


def _smaller(image: Image.Image) -> Image.Image | None:
    width, height = image.size
    # The long side decides: a long, narrow image (a banner) can still shrink.
    if max(width, height) * 0.75 < MIN_SIDE:
        return None
    return image.resize((round(width * 0.75), round(height * 0.75)), Image.Resampling.LANCZOS)


def _convert(image: Image.Image) -> tuple[bytes, str]:
    if _has_alpha(image):
        png = image.convert("RGBA")
        while png is not None:
            data = _encode(png, "image/png", 0)
            if len(data) <= TARGET:
                return data, "image/png"
            png = _smaller(png)
    photo: Image.Image | None = _flatten(image)
    while photo is not None:
        for quality in QUALITIES:
            data = _encode(photo, "image/jpeg", quality)
            if len(data) <= TARGET:
                return data, "image/jpeg"
        photo = _smaller(photo)
    raise ValueError("This image is too detailed to fit WhatsApp's 5 MB limit")


def to_whatsapp_image(path: Path, filename: str) -> tuple[Path, str, int, str]:
    """(file to keep, its MIME type, its size, its file name). The file is `path` itself when it
    already fits, else a new temporary file beside it that the caller must commit or delete.
    Raises ValueError for anything that isn't a readable image. Blocking: run it in a thread."""
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("This image is too large: up to 50 megapixels")
            fmt = image.format
            if _fits(path, fmt, path.stat().st_size) and not image.getexif().get(0x0112, 1) > 1:
                return path, "image/jpeg" if fmt == "JPEG" else "image/png", path.stat().st_size, filename
            image.seek(0)
            # Phones store photos sideways with a "rotate me" tag; WhatsApp would show them sideways.
            data, mime = _convert(ImageOps.exif_transpose(image))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, EOFError) as error:
        raise ValueError("This file isn't an image WhatsApp can show") from error
    fd, name = tempfile.mkstemp(dir=path.parent)
    with open(fd, "wb") as out:
        out.write(data)
    converted = Path(name)
    try:
        validate_outgoing_image(converted, mime)
    except ValueError:
        converted.unlink(missing_ok=True)
        raise
    stem = Path(filename).stem or "image"
    return converted, mime, len(data), f"{stem}{EXTENSIONS[mime]}"


def _sticker_fits(path: Path, size: int) -> bool:
    try:
        with open(path, "rb") as f:
            animated, width, height = webp_info(f.read(64))
    except ValueError:
        return False
    return (width, height) == (STICKER, STICKER) and size <= (ANIMATED_STICKER if animated else STATIC_STICKER)


def _square(frame: Image.Image) -> Image.Image:
    """The frame fitted inside a transparent 512 × 512 square, centred."""
    frame = frame.convert("RGBA")
    if max(frame.size) != STICKER:
        scale = STICKER / max(frame.size)
        frame = frame.resize((max(1, round(frame.width * scale)), max(1, round(frame.height * scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (STICKER, STICKER), (0, 0, 0, 0))
    # No mask: the canvas is empty, so the frame's pixels (and their transparency) are copied as they are.
    # A mask would blend semi-transparent edges with the empty canvas and fade them.
    canvas.paste(frame, ((STICKER - frame.width) // 2, (STICKER - frame.height) // 2))
    return canvas


def _frames(image: Image.Image) -> tuple[list[Image.Image], list[int]]:
    # An animated PNG may start with a still "default image" that isn't part of the animation.
    first = 1 if image.format == "PNG" and image.info.get("default_image") else 0
    count = getattr(image, "n_frames", 1) - first
    step = max(1, -(-count // MAX_FRAMES))  # a long animation keeps every step-th frame, each shown longer
    frames, durations = [], []
    for index in range(count):
        image.seek(first + index)
        image.load()  # WebP sets a frame's duration only once the frame is loaded
        duration = max(20, int(image.info.get("duration") or 100))
        if index % step:
            durations[-1] += duration  # a skipped frame's time goes to the kept frame before it
        else:
            frames.append(_square(image))
            durations.append(duration)
    return frames, durations


def _sticker(image: Image.Image) -> bytes:
    if getattr(image, "n_frames", 1) > 1:
        frames, durations = _frames(image)
        # Few, fast tries (an animation takes seconds to encode): two qualities, then drop frames in
        # proportion to how far over the limit it still is, showing the frames kept for longer.
        while True:
            for quality in (70, 40):
                out = io.BytesIO()
                frames[0].save(out, "WEBP", save_all=True, append_images=frames[1:], duration=durations, loop=0,
                               quality=quality, method=4)
                if out.tell() <= ANIMATED_STICKER:
                    return out.getvalue()
            step = max(2, -(-out.tell() // ANIMATED_STICKER))
            if len(frames) // step < 2:
                break
            durations = [sum(durations[i:i + step]) for i in range(0, len(frames), step)]
            frames = frames[::step]
        raise ValueError("This animation is too long for a WhatsApp sticker (500 KB). Try a shorter one.")
    square = _square(ImageOps.exif_transpose(image))
    # A very detailed image still won't fit at low quality: soften it (fewer pixels, scaled back up).
    for detail in (STICKER, 384, 256):
        soft = square if detail == STICKER else square.resize((detail, detail), Image.Resampling.LANCZOS).resize(
            (STICKER, STICKER), Image.Resampling.BICUBIC)
        for quality in STICKER_QUALITIES:
            out = io.BytesIO()
            soft.save(out, "WEBP", quality=quality, method=6)
            if out.tell() <= STATIC_STICKER:
                return out.getvalue()
    raise ValueError("This image is too detailed for a WhatsApp sticker (100 KB). Try a simpler one.")


def to_whatsapp_sticker(path: Path, filename: str) -> tuple[Path, str, int, str]:
    """Like to_whatsapp_image, for a sticker: always a 512 × 512 WebP. Blocking: run it in a thread."""
    size = path.stat().st_size
    if _sticker_fits(path, size):
        return path, "image/webp", size, filename
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("This image is too large: up to 50 megapixels")
            data = _sticker(image)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, EOFError) as error:
        raise ValueError("This file isn't an image WhatsApp can show") from error
    fd, name = tempfile.mkstemp(dir=path.parent)
    with open(fd, "wb") as out:
        out.write(data)
    return Path(name), "image/webp", len(data), f"{Path(filename).stem or 'sticker'}.webp"
