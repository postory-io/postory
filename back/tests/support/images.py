"""Real image bytes for upload tests: a confirm refuses bytes that do not open as an
image, so a test that uploads an image puts one of these."""

from __future__ import annotations

import io
import struct
import uuid

#: GIF89a and bytes that open as nothing: the damaged upload a confirm refuses.
DAMAGED_GIF = b"GIF89a" + bytes(range(7, 250)) * 4


def image_bytes(tag: str | None = None, *, size: tuple[int, int] = (2, 2)) -> bytes:
    """A small PNG whose bytes differ per ``tag`` (a fresh one when None): distinct
    calls are distinct library files, the same tag the same file."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("tag", tag if tag is not None else uuid.uuid4().hex)
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def jpeg_with_big_xmp(size: tuple[int, int] = (48, 32)) -> bytes:
    """A valid JPEG whose SOF lies past the confirm's 256 KB head: five ~64 KB APP1
    (XMP) segments before it, as a photo editor's export can carry."""
    from PIL import Image

    out = io.BytesIO()
    Image.radial_gradient("L").resize(size).convert("RGB").save(out, format="JPEG")
    jpeg = out.getvalue()
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + b"<x:xmpmeta/>" + b" " * 65_000
    segment = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + segment * 5 + jpeg[2:]
