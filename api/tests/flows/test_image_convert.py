"""Any image uploaded for a flow becomes an 8-bit RGB JPEG or RGB/RGBA PNG of at most 5 MB.

Run from api/: uv run python -m tests.flows.test_image_convert"""

import io
import os
import tempfile
from pathlib import Path

from PIL import Image

from app.utils.image_convert import TARGET, to_whatsapp_image, to_whatsapp_sticker
from app.utils.inbox_media import ANIMATED_STICKER, STATIC_STICKER, validate_outgoing_image, webp_info


def write(folder: Path, name: str, data: bytes) -> Path:
    path = folder / name
    path.write_bytes(data)
    return path


def encode(image: Image.Image, fmt: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


def check(folder: Path, name: str, data: bytes, mime: str, *, same: bool = False) -> Path:
    source = write(folder, name, data)
    kept, got, size, filename = to_whatsapp_image(source, name)
    assert got == mime, (name, got)
    assert (kept == source) is same, name
    assert size == kept.stat().st_size <= TARGET, name
    assert filename == (name if same else Path(name).stem + (".png" if mime == "image/png" else ".jpg")), filename
    validate_outgoing_image(kept, mime)
    return kept


def main() -> None:
    photo = Image.radial_gradient("L").resize((400, 300)).convert("RGB")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        # Already fine: kept byte for byte.
        check(folder, "ok.jpg", encode(photo, "JPEG"), "image/jpeg", same=True)
        check(folder, "ok.png", encode(photo, "PNG"), "image/png", same=True)
        # Other formats are converted; transparency stays PNG.
        check(folder, "photo.webp", encode(photo, "WEBP"), "image/jpeg")
        logo = photo.convert("RGBA")
        logo.putalpha(Image.new("L", logo.size, 0).resize(logo.size))
        check(folder, "logo.webp", encode(logo, "WEBP", lossless=True), "image/png")
        check(folder, "anim.gif", encode(photo.convert("P"), "GIF", save_all=True, append_images=[photo.convert("P")]), "image/jpeg")
        check(folder, "scan.bmp", encode(photo, "BMP"), "image/jpeg")
        check(folder, "scan.tiff", encode(photo, "TIFF"), "image/jpeg")
        check(folder, "phone.heic", encode(photo, "HEIF"), "image/jpeg")
        check(folder, "phone.avif", encode(photo, "AVIF"), "image/jpeg")
        # JPEG or PNG that WhatsApp refuses: CMYK, greyscale, 16-bit, a palette.
        check(folder, "print.jpg", encode(photo.convert("CMYK"), "JPEG"), "image/jpeg")
        check(folder, "grey.jpg", encode(photo.convert("L"), "JPEG"), "image/jpeg")
        check(folder, "deep.png", encode(photo.convert("I;16"), "PNG"), "image/jpeg")
        big_endian = Image.frombytes("I;16B", (64, 64), bytes(range(256)) * 32)
        check(folder, "deep.tiff", encode(big_endian, "TIFF"), "image/jpeg")
        # A plain white 16-bit image stays white.
        kept = check(folder, "white.tiff", encode(Image.new("I;16", (64, 64), 65535), "TIFF"), "image/jpeg")
        with Image.open(kept) as white:
            assert white.convert("L").getextrema()[0] > 245, "16-bit white turned dark"
        check(folder, "palette.png", encode(photo.convert("P"), "PNG"), "image/jpeg")
        # An opaque RGBA PNG has nothing to keep transparent but is still valid as is.
        check(folder, "opaque.png", encode(photo.convert("RGBA"), "PNG"), "image/png", same=True)

        # A photo stored sideways with an orientation tag is turned upright.
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90° clockwise to view
        kept = check(folder, "sideways.jpg", encode(photo, "JPEG", exif=exif), "image/jpeg")
        with Image.open(kept) as upright:
            assert upright.size == (300, 400), upright.size

        # Over 5 MB: shrunk until it fits.
        noise = Image.frombytes("RGB", (2600, 2600), os.urandom(2600 * 2600 * 3))
        big = encode(noise, "PNG")
        assert len(big) > TARGET
        check(folder, "huge.png", big, "image/jpeg")

        # Not an image.
        for name, data in (("notes.txt", b"hello"), ("empty.png", b""), ("fake.png", b"\x89PNG\r\n\x1a\n" + b"0" * 40)):
            try:
                to_whatsapp_image(write(folder, name, data), name)
            except ValueError:
                pass
            else:
                raise AssertionError(f"{name} was accepted")
        stickers(folder, photo)
    print("image conversion: ok")


def sticker(folder: Path, name: str, data: bytes, *, animated: bool, same: bool = False) -> None:
    source = write(folder, name, data)
    kept, mime, size, filename = to_whatsapp_sticker(source, name)
    assert mime == "image/webp" and (kept == source) is same, name
    assert filename == (name if same else Path(name).stem + ".webp"), filename
    got, width, height = webp_info(kept.read_bytes()[:64])
    assert (got, width, height) == (animated, 512, 512), (name, got, width, height)
    assert size == kept.stat().st_size <= (ANIMATED_STICKER if animated else STATIC_STICKER), (name, size)


def stickers(folder: Path, photo: Image.Image) -> None:
    from app.utils.image_convert import _frames

    square = photo.resize((512, 512)).convert("RGBA")
    sticker(folder, "ready.webp", encode(square, "WEBP", quality=60), animated=False, same=True)
    # Any shape or type: fitted into the transparent square.
    sticker(folder, "wide.png", encode(photo.resize((900, 300)), "PNG"), animated=False)
    sticker(folder, "tiny.jpg", encode(photo.resize((60, 80)), "JPEG"), animated=False)
    sticker(folder, "phone.heic", encode(photo, "HEIF"), animated=False)
    noise = Image.frombytes("RGB", (512, 512), os.urandom(512 * 512 * 3))
    sticker(folder, "noisy.png", encode(noise, "PNG"), animated=False)
    # A soft edge keeps its colour and transparency (a masked paste would fade it).
    edge = Image.new("RGBA", (512, 512), (255, 0, 0, 128))
    kept, *_ = to_whatsapp_sticker(write(folder, "edge.png", encode(edge, "PNG")), "edge.png")
    with Image.open(kept) as out:
        r, g, b, a = out.convert("RGBA").getpixel((256, 256))
    assert r > 230 and 110 < a < 146, (r, g, b, a)
    # Animations stay animated, even long ones.
    frames = [Image.new("RGB", (300, 200), (i * 8 % 256, 90, 160)).convert("P") for i in range(40)]
    sticker(folder, "wave.gif", encode(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=50, loop=0), animated=True)
    # A long animation keeps its length when frames are dropped.
    many = [Image.new("RGB", (64, 64), (i, 0, 0)) for i in range(200)]
    source = Image.open(io.BytesIO(encode(many[0], "GIF", save_all=True, append_images=many[1:], duration=50)))
    kept_frames, durations = _frames(source)
    assert len(kept_frames) <= 120 and abs(sum(durations) - 200 * 50) <= 200 * 10, (len(kept_frames), sum(durations))
    # Each WebP frame keeps its own timing.
    timed = [Image.new("RGB", (32, 32), (i * 40, 0, 0)) for i in range(4)]
    source = Image.open(io.BytesIO(encode(timed[0], "WEBP", save_all=True, append_images=timed[1:], duration=[100, 200, 300, 400])))
    assert _frames(source)[1] == [100, 200, 300, 400], _frames(source)[1]
    # An animated PNG's separate still poster isn't a frame of the sticker.
    poster = Image.new("RGB", (32, 32), "blue")
    apng = Image.open(io.BytesIO(encode(poster, "PNG", save_all=True, append_images=timed, default_image=True, duration=50)))
    assert len(_frames(apng)[0]) == 4, len(_frames(apng)[0])
    # A long, narrow transparent banner over 5 MB shrinks and stays a transparent PNG.
    banner = Image.frombytes("RGBA", (9000, 400), os.urandom(9000 * 400 * 4))
    big_banner = encode(banner, "PNG")
    assert len(big_banner) > TARGET
    check(folder, "banner.png", big_banner, "image/png")
    long = [Image.frombytes("RGB", (256, 256), os.urandom(256 * 256 * 3)) for _ in range(150)]
    sticker(folder, "long.gif", encode(long[0], "GIF", save_all=True, append_images=long[1:], duration=40), animated=True)
    try:
        to_whatsapp_sticker(write(folder, "notes.txt", b"hello"), "notes.txt")
    except ValueError:
        pass
    else:
        raise AssertionError("text accepted as a sticker")


if __name__ == "__main__":
    main()
