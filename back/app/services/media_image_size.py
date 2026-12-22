"""An image's displayed size from the head of its stored object.

A library upload goes straight from the browser to R2, so the API never holds the
bytes; the size is in the file's header (JPEG's SOF after its EXIF, PNG's IHDR,
WebP's and GIF's first bytes), so one ranged read of :data:`HEAD_BYTES` gives it
without a full download. A JPEG whose EXIF orientation turns it a quarter turn
reports its width and height swapped, as it shows. :func:`stored_image_size`
fails no caller: an unreadable head answers None and is logged.:
func:`checked_image_size` is the upload confirm's form: bytes that
do not open as an allowed image raise :class:`UnreadableImage`, so a damaged file
is refused at upload instead of failing at the network later. An image Pillow stops
at one of its own safety limits (a decompression bomb's pixel count, a PNG's big
compressed ICC profile or text) is no damaged one: it is kept, read past the limit
without lifting it process-wide (:func:`_past_a_limit`).
"""

from __future__ import annotations

import io
import logging
import struct
from typing import Optional

from app.services import r2_storage

logger = logging.getLogger(__name__)

#: Enough for a phone JPEG's EXIF block and the SOF marker after it (EXIF is at most 64 KB).
HEAD_BYTES = 256 * 1024
#: EXIF orientations that turn the picture a quarter turn.
_QUARTER_TURNS = {5, 6, 7, 8}
#: Pillow's names of the allowed image types (``media_types.ALLOWED_IMAGE_TYPES``);
#: a phone JPEG carrying a second picture (a depth map) opens as MPO.
UPLOADABLE_FORMATS = frozenset({"JPEG", "MPO", "PNG", "WEBP", "GIF"})


class UnreadableImage(Exception):
    """The stored bytes do not open as a JPEG, PNG, WebP or GIF."""


#: The fixed messages of PngImagePlugin's own memory limits (``MAX_TEXT_CHUNK``,
#: ``MAX_TEXT_MEMORY``), which Pillow raises as a bare ValueError with no code of
#: its own (a provider's fixed message may be matched).
_PNG_LIMIT_MESSAGES = (
    "Decompressed data too large for PngImagePlugin.MAX_TEXT_CHUNK",
    "Too much memory used in text chunks",
)
#: Types whose parser never checks the pixel count itself, so past
#: ``Image.open``'s own check their header is still read whole (PNG's chunks to its
#: pixels, with their CRCs; JPEG's markers to its scan). GIF, WebP and MPO check it
#: inside their own parsing, where it stops them before their structure is read —
#: and a GIF of random bytes names a huge screen — so past the limit they stay refused.
_READ_PAST_PIXEL_LIMIT = ("PNG", "JPEG")


def _magic_format(data: bytes) -> Optional[str]:
    """The allowed type the bytes' signature names, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def _png_header_size(data: bytes) -> Optional[tuple[int, int]]:
    """A PNG's IHDR size, read off its fixed offsets."""
    if data[12:16] != b"IHDR" or len(data) < 24:
        return None
    size = struct.unpack(">II", data[16:24])
    return size if size[0] >= 1 and size[1] >= 1 else None


def _shown(img) -> Optional[tuple[str, tuple[int, int]]]:
    """An opened image's ``(format, (width, height))`` as it shows."""
    width, height = img.size
    try:
        turned = img.getexif().get(0x0112) in _QUARTER_TURNS
    except Exception:
        turned = False
    if width < 1 or height < 1:
        return None
    return img.format or "", ((height, width) if turned else (width, height))


def _past_a_limit(data: bytes, exc: BaseException) -> Optional[tuple[str, Optional[tuple[int, int]]]]:
    """An image Pillow stopped at one of its own safety limits, read without lifting
    it: past the pixel count, its type's parser alone (:data:`_READ_PAST_PIXEL_LIMIT`);
    past a PNG's metadata cap, its IHDR. None when that does not open it either."""
    from PIL import Image

    found = _magic_format(data)
    if isinstance(exc, (Image.DecompressionBombError, Image.DecompressionBombWarning)):
        opener = Image.OPEN.get(found) if found in _READ_PAST_PIXEL_LIMIT else None
        if opener is None:
            return None
        try:
            with opener[0](io.BytesIO(data)) as img:
                return _shown(img)
        except Exception:
            return None
    if found == "PNG" and isinstance(exc, ValueError) and str(exc).startswith(_PNG_LIMIT_MESSAGES):
        return found, _png_header_size(data)
    return None


def _probe(data: bytes) -> Optional[tuple[str, Optional[tuple[int, int]]]]:
    """``(format, (width, height))`` as the image shows, or None when it does not
    open. Stopped at a Pillow safety limit it is no damaged file (:func:`_past_a_limit`):
    its size may then be None."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            return _shown(img)
    except Exception as exc:
        return _past_a_limit(data, exc)


#: The most pixels a send to a network decodes (about 120 MB as RGB): an upload past
#: Pillow's pixel warning is kept (:func:`_past_a_limit`), and a few decoded whole at
#: once would take the publish worker's memory from every other post.
#: The AI image steps hold the same ceiling (``images.generate.MAX_PIXELS``).
SEND_MAX_PIXELS = 40_000_000


class TooLargeToSend(Exception):
    """An image with more pixels than a send decodes (:data:`SEND_MAX_PIXELS`)."""


def open_to_send(data: bytes, formats: Optional[list[str]] = None):
    """The image opened for a send, with at most :data:`SEND_MAX_PIXELS` to decode.

    A larger baseline JPEG is decoded at 1/2, 1/4 or 1/8 of its size (``draft``:
    the networks take far less); any other type raises :class:`TooLargeToSend`, as
    does a JPEG still too large at 1/8 and a progressive one (libjpeg keeps a
    progressive file's coefficients at full size whatever the draft: a few MB on
    disk would cost gigabytes). Bytes that open as no image raise what
    ``Image.open`` raises. The caller closes the image."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data), formats=formats)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        if _magic_format(data) != "JPEG" or (formats is not None and "JPEG" not in formats):
            raise TooLargeToSend() from exc
        # Past Pillow's own ceiling: the type's parser, which skips the pixel
        # check, then the draft below keeps the decode small.
        img = Image.OPEN["JPEG"][0](io.BytesIO(data))
    width, height = img.size
    if width * height <= SEND_MAX_PIXELS:
        return img
    if img.format in ("JPEG", "MPO") and not (img.info.get("progressive") or img.info.get("progression")):
        scale = next((s for s in (2, 4, 8) if width * height <= SEND_MAX_PIXELS * s * s), 8)
        img.draft(img.mode, (max(1, width // scale), max(1, height // scale)))
        if img.size[0] * img.size[1] <= SEND_MAX_PIXELS:
            return img
    img.close()
    raise TooLargeToSend()


_JPEG_QUALITY = 92


def to_jpeg(data: bytes, box: Optional[tuple[int, int]] = None) -> tuple[bytes, tuple[int, int]]:
    """A JPEG of ``data`` (turned as its EXIF says, transparency on white) and its size.

    ``box``: the most its ``(short side, long side)`` may measure; a larger one is
    scaled down whole, never cropped. Raises what :func:`open_to_send` raises."""
    from PIL import Image, ImageOps

    with open_to_send(data) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if box is not None:
            scale = min(1, box[0] / min(img.size), box[1] / max(img.size))
            if scale < 1:
                img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
        return out.getvalue(), img.size


def size_of(head: bytes) -> Optional[tuple[int, int]]:
    """``(width, height)`` as the image shows, read from its first bytes."""
    found = _probe(head)
    return found[1] if found else None


def stored_image_size(r2_key: str, total_size: int) -> Optional[tuple[int, int]]:
    """The stored image's ``(width, height)``, or None when its head does not say."""
    if total_size <= 0:
        return None
    try:
        head = r2_storage.read_range(r2_key, 0, min(total_size, HEAD_BYTES))
    except Exception:
        logger.warning("Image %s: size not read", r2_key, exc_info=True)
        return None
    found = size_of(head)
    if found is None:
        logger.info("Image %s: no size in its first %d bytes", r2_key, len(head))
    return found


def checked_image_size(r2_key: str, total_size: int) -> Optional[tuple[int, int]]:
    """An upload's ``(width, height)`` at confirm; :class:`UnreadableImage` when its
    bytes do not open as an allowed image. A head that gives no size is not yet a
    refusal: a JPEG's SOF can lie past big APP/XMP segments, and Pillow reads a PNG's
    chunks up to its pixels, so the whole object (images are size-capped) decides. A storage
    error refuses nothing: it answers None and is logged, as above. An empty object is
    refused: it opens as nothing. A Pillow safety limit refuses nothing (:func:`_probe`)."""
    if total_size <= 0:
        logger.info("Image %s: refused, empty", r2_key)
        raise UnreadableImage(r2_key)
    try:
        data = r2_storage.read_range(r2_key, 0, min(total_size, HEAD_BYTES))
        found = _probe(data)
        if found is None and total_size > len(data):
            data = r2_storage.read_range(r2_key, 0, total_size)
            found = _probe(data)
    except Exception:
        logger.warning("Image %s: not read for its check", r2_key, exc_info=True)
        return None
    if found is None or found[0] not in UPLOADABLE_FORMATS:
        logger.info("Image %s: refused, %d bytes open as %s", r2_key, len(data), found[0] if found else "nothing")
        raise UnreadableImage(r2_key)
    return found[1]
