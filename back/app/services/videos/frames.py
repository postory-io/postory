"""A start or end frame as the video model gets it.

The input photo's shape wins over ``aspect_ratio`` on image-to-video (Seedance and Grok
kept a 4:3 / 2:3 photo's shape for a 9:16 ask, Veo added black bars), so the
photo is cropped to the asked shape first: decoded with Pillow (a GIF's first frame,
transparency on white), turned upright by its EXIF orientation, centre-cropped to
``aspect``, downscaled so its long side is at most :data:`FRAME_MAX_SIDE`, and sent as a
JPEG of at most :data:`FRAME_MAX_BYTES` in a ``data:`` URL (``frame_images[].image_url``).

A reference photo (a logo, a product the clip shows ) goes the same way but whole: never
cropped to the clip's shape (:func:`prepare_reference_photo`), so a square logo stays a square logo.
"""

from __future__ import annotations

import base64
import io

from app.services.images.generate import MAX_PIXELS
from app.services.videos.generate import VideoFailure

FRAME_MAX_SIDE = 1920
FRAME_MAX_BYTES = 2 * 1024 * 1024
#: Tried in turn until the JPEG fits :data:`FRAME_MAX_BYTES`.
JPEG_QUALITIES = (90, 82, 72, 60)
#: The smallest side a cropped frame may have.
FRAME_MIN_SIDE = 16
#: The shortest side a model takes is 240 px (HappyWan) or 300 px (Seedance); a smaller photo fails there after the
#: wait with nothing to act on (a 96 px avatar), so it is enlarged to this.
SENT_MIN_SIDE = 320
#: A reference photo's long side and weight: up to 9 go in one request body, so each is kept smaller.
REFERENCE_PHOTO_MAX_SIDE = 1280
REFERENCE_PHOTO_MAX_BYTES = 1024 * 1024


def _ratio(aspect: str) -> float:
    try:
        w, h = (int(x) for x in aspect.split(":"))
        if w <= 0 or h <= 0:
            raise ValueError(aspect)
    except ValueError:
        raise ValueError(f"bad aspect {aspect!r}") from None
    return w / h


def crop_box(width: int, height: int, aspect: str) -> tuple[int, int, int, int]:
    """The centred box of ``aspect`` inside a ``width`` × ``height`` image (left, top, right, bottom)."""
    ratio = _ratio(aspect)
    if width / height > ratio:  # too wide: cut the sides
        w = max(1, round(height * ratio))
        left = (width - w) // 2
        return left, 0, left + w, height
    h = max(1, round(width / ratio))
    top = (height - h) // 2
    return 0, top, width, top + h


def prepare_frame(image_bytes: bytes, aspect: str) -> str:
    """The photo cropped to ``aspect`` as a ``data:image/jpeg;base64,…`` URL. Raises
    ``VideoFailure("frame_unreadable")`` for bytes that are no usable image."""
    _ratio(aspect)
    return _data_url(image_bytes, aspect, FRAME_MAX_SIDE, FRAME_MAX_BYTES)


def prepare_reference_photo(image_bytes: bytes) -> str:
    """A reference photo whole (upright, on white, no side under :data:`SENT_MIN_SIDE`, at most :data:`REFERENCE_PHOTO_MAX_SIDE` and
    :data:`REFERENCE_PHOTO_MAX_BYTES`) as a ``data:`` URL — no crop. Raises ``VideoFailure("frame_unreadable")``
    for bytes that are no usable image."""
    return _data_url(image_bytes, None, REFERENCE_PHOTO_MAX_SIDE, REFERENCE_PHOTO_MAX_BYTES)


def _data_url(image_bytes: bytes, aspect, max_side: int, max_bytes: int) -> str:
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            if img.width * img.height > MAX_PIXELS:
                raise VideoFailure("frame_unreadable")
            img.seek(0)
            upright = ImageOps.exif_transpose(img)
            frame = upright.convert("RGBA")
    except VideoFailure:
        raise
    except (UnidentifiedImageError, OSError, ValueError, EOFError, SyntaxError, Image.DecompressionBombError):
        raise VideoFailure("frame_unreadable") from None
    flat = Image.new("RGB", frame.size, (255, 255, 255))
    flat.paste(frame, mask=frame.getchannel("A"))
    cropped = flat.crop(crop_box(flat.width, flat.height, aspect)) if aspect else flat
    if min(cropped.size) < FRAME_MIN_SIDE:
        raise VideoFailure("frame_unreadable")
    cropped.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    cropped = _at_least(cropped, max_side)
    while True:
        for quality in JPEG_QUALITIES:
            out = io.BytesIO()
            cropped.save(out, format="JPEG", quality=quality, optimize=True)
            if out.tell() <= max_bytes:
                return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
        if min(cropped.size) // 2 < FRAME_MIN_SIDE:
            raise VideoFailure("frame_unreadable")
        cropped = cropped.resize((cropped.width * 3 // 4, cropped.height * 3 // 4), Image.Resampling.LANCZOS)


def _at_least(image, max_side: int):
    """``image`` with no side under :data:`SENT_MIN_SIDE`: enlarged, and a long strip (a wide logo) set on white where
    enlarging would pass ``max_side``."""
    from PIL import Image

    if min(image.size) >= SENT_MIN_SIDE:
        return image
    scale = min(SENT_MIN_SIDE / min(image.size), max_side / max(image.size))
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    if min(image.size) >= SENT_MIN_SIDE:
        return image
    board = Image.new("RGB", (max(image.width, SENT_MIN_SIDE), max(image.height, SENT_MIN_SIDE)), (255, 255, 255))
    board.paste(image, ((board.width - image.width) // 2, (board.height - image.height) // 2))
    return board
