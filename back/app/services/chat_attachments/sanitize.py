"""Re-encode an uploaded chat photo without its metadata, inside fixed bounds.

The storage URLs are public, so a phone photo's EXIF (GPS, device, time) must
not survive: every photo is decoded and written again by Pillow with no EXIF,
XMP or comments. Orientation is applied to the pixels first, so a photo still
stands the right way up. A GIF keeps its frames and timing, nothing else.

The bounds hold before any full decode (Pillow reads the size and frame count
from the headers): at most ``MAX_FRAME_PIXELS`` per frame, ``MAX_GIF_FRAMES``
frames and ``MAX_GIF_PIXELS`` over all frames; ``deadline_s`` is checked between
frames and before the encode.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass

from app.services.images.generate import MAX_PIXELS

#: Per frame — the same bound the AI image path decodes under.
MAX_FRAME_PIXELS = MAX_PIXELS
MAX_GIF_FRAMES = 60
MAX_GIF_PIXELS = 100_000_000
PROCESS_DEADLINE_S = 20.0
JPEG_QUALITY = 90
WEBP_QUALITY = 90

#: Pillow format → (mime, extension).
FORMATS = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp"), "GIF": ("image/gif", "gif")}


class PhotoRejected(Exception):
    """The bytes are not a photo we keep; ``code`` names why."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CleanPhoto:
    data: bytes
    mime_type: str
    extension: str
    width: int
    height: int


def _check_deadline(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise PhotoRejected("chat_photo_timeout")


def _upright(img):
    from PIL import ImageOps

    return ImageOps.exif_transpose(img) or img


def _still(img, fmt: str, deadline: float, max_bytes: int, original_size: int) -> bytes:
    img.load()
    _check_deadline(deadline)
    img = _upright(img)
    if fmt == "JPEG":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
    elif img.mode not in ("RGB", "RGBA", "L", "LA") and not (fmt == "PNG" and img.mode == "P"):
        # A palette PNG stays one: as RGBA it takes up to 4x the bytes.
        img = img.convert("RGBA")
    icc = img.info.get("icc_profile")
    transparency = img.info.get("transparency") if img.mode == "P" else None
    img.info = {}
    _check_deadline(deadline)
    out = io.BytesIO()
    extra = {"icc_profile": icc} if icc else {}
    if transparency is not None:
        extra["transparency"] = transparency
    if fmt == "JPEG":
        img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True, **extra)
    elif fmt == "PNG":
        # zlib's default level: PNG ``optimize`` costs ~10x the time (8.5 s for a 2 MB
        # screenshot) for ~7% of bytes, so it runs only when the plain encode is over the
        # bounds or bigger than the upload (stored space is charged); the smaller encode wins.
        img.save(out, format="PNG", **extra)
        if out.tell() > max_bytes or out.tell() > original_size:
            _check_deadline(deadline)
            tight = io.BytesIO()
            img.save(tight, format="PNG", optimize=True, **extra)
            if tight.tell() < out.tell():
                out = tight
    else:
        img.save(out, format="WEBP", quality=WEBP_QUALITY, **extra)
    return out.getvalue()


def _animated(img, deadline: float) -> bytes:
    from PIL import ImageSequence

    frames, durations = [], []
    for frame in ImageSequence.Iterator(img):
        _check_deadline(deadline)
        durations.append(int(frame.info.get("duration") or 100))
        clean = frame.convert("RGBA")
        clean.info = {}
        frames.append(clean)
    _check_deadline(deadline)
    out = io.BytesIO()
    frames[0].save(
        out, format="GIF", save_all=True, append_images=frames[1:], duration=durations,
        loop=int(img.info.get("loop", 0) or 0), disposal=2,
    )
    return out.getvalue()


def sanitize(data: bytes, *, max_bytes: int, deadline_s: float | None = None) -> CleanPhoto:
    """The photo re-encoded without metadata; ``PhotoRejected`` when it is not one we keep."""
    from PIL import Image, UnidentifiedImageError

    deadline = time.monotonic() + (PROCESS_DEADLINE_S if deadline_s is None else deadline_s)
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            if fmt not in FORMATS:
                raise PhotoRejected("chat_photo_type")
            width, height = img.size
            if width < 1 or height < 1 or width * height > MAX_FRAME_PIXELS:
                raise PhotoRejected("chat_photo_too_many_pixels")
            if fmt == "GIF":
                frames = getattr(img, "n_frames", 1)
                if frames > MAX_GIF_FRAMES or frames * width * height > MAX_GIF_PIXELS:
                    raise PhotoRejected("chat_photo_too_many_frames")
            body = _animated(img, deadline) if fmt == "GIF" else _still(img, fmt, deadline, max_bytes, len(data))
            out_width, out_height = Image.open(io.BytesIO(body)).size
    except PhotoRejected:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, EOFError):
        raise PhotoRejected("chat_photo_unreadable") from None
    if len(body) > max_bytes:
        raise PhotoRejected("chat_photo_too_large")
    mime, ext = FORMATS[fmt]
    return CleanPhoto(data=body, mime_type=mime, extension=ext, width=out_width, height=out_height)
