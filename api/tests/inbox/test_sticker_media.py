"""Incoming stickers: animated ones up to 500 KB pass, static ones stop at 100 KB (WhatsApp's limits)."""

import os
import tempfile

from app.utils.inbox_media import validate_type, webp_info


def webp(animated: bool, size: int) -> tuple[str, int]:
    # RIFF/WEBP header with a VP8X chunk; flag bit 2 marks an animation.
    canvas = (511).to_bytes(3, "little") * 2  # 512 x 512, stored minus one
    head = b"RIFF" + (size - 8).to_bytes(4, "little") + b"WEBPVP8X" + (10).to_bytes(4, "little") + bytes([2 if animated else 0]) + b"\0" * 3 + canvas
    with tempfile.NamedTemporaryFile(delete=False) as file:
        file.write(head.ljust(size, b"\0"))
    return file.name, size


def rejected(path: str, size: int) -> bool:
    try:
        validate_type(path, "image/webp", "sticker", size)
    except ValueError:
        return True
    finally:
        os.unlink(path)
    return False


if __name__ == "__main__":
    assert not rejected(*webp(True, 300 * 1024)), "animated sticker under 500 KB"
    assert rejected(*webp(True, 600 * 1024)), "animated sticker over 500 KB"
    assert not rejected(*webp(False, 80 * 1024)), "static sticker under 100 KB"
    assert rejected(*webp(False, 200 * 1024)), "static sticker over 100 KB"
    path = webp(True, 1024)[0]
    with open(path, "rb") as file:
        assert webp_info(file.read(64)) == (True, 512, 512), "animated sticker's size read from its header"
    os.unlink(path)
    print("passed: 5 sticker checks")
