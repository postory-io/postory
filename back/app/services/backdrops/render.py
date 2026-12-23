"""The photo drawn on its background: bytes in, bytes out, no database and no AI.

The photo is upright (its EXIF turn applied) and in sRGB, whatever profile it came with; it is
shown whole, only its corners are cut, and a transparent one lets the background through. The
result is a JPEG of at most :data:`MAX_BYTES`, the library's own limit for an image: one that comes
out larger is made smaller, never blurrier. Its comment field carries the recipe's digest, so two
recipes never give equal bytes and the same one always does (the library's duplicate check).
"""

from __future__ import annotations

import io
import logging
import threading
from dataclasses import dataclass

from app.services import media_image_size
from app.services.backdrops.geometry import Layout, Shadow, Shape, layout
from app.services.media import MAX_IMAGE_SIZE

logger = logging.getLogger(__name__)

MAX_BYTES = MAX_IMAGE_SIZE
_QUALITY = 95
_SHRINK, _SHRINK_TRIES = 0.85, 6
_FORMATS = ["JPEG", "PNG", "WEBP", "GIF"]  # a phone's MPO opens as a JPEG
_SHADOW_COLOR = (10, 8, 30)
#: A render holds the photo, the background and the canvas decoded: two at a time in one process.
_TURN = threading.BoundedSemaphore(2)


class RenderRefused(Exception):
    """``code``: ``image_animated``, ``image_unreadable``, ``image_too_large``."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Rendered:
    data: bytes
    width: int
    height: int
    mime_type: str = "image/jpeg"


def _srgb(img):
    """The image as RGB or RGBA in sRGB: an embedded profile (a Mac's Display P3) is converted."""
    from PIL import Image, ImageCms

    alpha = "A" in img.getbands() or "transparency" in img.info
    profile = img.info.get("icc_profile")
    if img.mode.startswith("I"):  # 16-bit grey: Pillow's own convert clips it to white
        img = img.point(lambda value: value / 256).convert("L")
        profile = None
    if img.mode in ("P", "PA", "LA", "La", "RGBa", "1") or (alpha and img.mode != "RGBA"):
        img = img.convert("RGBA" if alpha else "RGB")
    if profile:
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            target = ImageCms.createProfile("sRGB")
            converted = ImageCms.profileToProfile(img, source, target, outputMode="RGBA" if img.mode == "RGBA" else "RGB")
            if img.mode == "RGBA":
                converted.putalpha(img.getchannel("A"))
            return converted
        except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
            logger.info("backdrop: a colour profile that does not fit its image is ignored", exc_info=True)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    return img if isinstance(img, Image.Image) else img.copy()


def _open(data: bytes, *, animated_ok: bool):
    """Upright, in sRGB, its alpha kept; :class:`RenderRefused` when it cannot be."""
    from PIL import ImageOps

    try:
        img = media_image_size.open_to_send(data, _FORMATS)
    except media_image_size.TooLargeToSend:
        raise RenderRefused("image_too_large") from None
    except Exception as exc:  # noqa: BLE001 - bytes that open as no image
        raise RenderRefused("image_unreadable") from exc
    with img:
        # A phone's MPO is one photo with a depth map beside it, not frames.
        if not animated_ok and img.format != "MPO" and getattr(img, "n_frames", 1) > 1:
            raise RenderRefused("image_animated")
        try:
            img.load()
            return _srgb(ImageOps.exif_transpose(img))
        except RenderRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - a file cut short, a broken chunk
            raise RenderRefused("image_unreadable") from exc


def _corner_mask(width: int, height: int, radius: int):
    """White where the photo shows: a rectangle whose corners are smooth quarter circles."""
    from PIL import Image, ImageDraw

    mask = Image.new("L", (width, height), 255)
    radius = min(radius, width // 2, height // 2)
    if radius < 1:
        return mask
    big = radius * 8
    circle = Image.new("L", (big, big), 0)
    ImageDraw.Draw(circle).ellipse((0, 0, big - 1, big - 1), fill=255)
    circle = circle.resize((2 * radius, 2 * radius), Image.LANCZOS)
    right, bottom = width - radius, height - radius
    for left, top, x, y in ((0, 0, 0, 0), (radius, 0, right, 0), (0, radius, 0, bottom), (radius, radius, right, bottom)):
        mask.paste(circle.crop((left, top, left + radius, top + radius)), (x, y))
    return mask


def _cast_shadow(canvas, mask, place: Layout) -> None:
    from PIL import Image, ImageFilter

    if place.shadow_alpha <= 0 or place.shadow_blur <= 0:
        return
    step = 4  # drawn at a quarter of the size: its edge is soft anyway
    small = (max(1, -(-place.width // step)), max(1, -(-place.height // step)))
    shade = Image.new("L", small, 0)
    form = mask.resize((max(1, round(place.photo_width / step)), max(1, round(place.photo_height / step))), Image.BILINEAR)
    form = form.point(lambda value: round(value * place.shadow_alpha))
    shade.paste(form, (round(place.x / step), round((place.y + place.shadow_drop) / step)))
    shade = shade.filter(ImageFilter.GaussianBlur(place.shadow_blur / step))
    shade = shade.resize((small[0] * step, small[1] * step), Image.BICUBIC).crop((0, 0, place.width, place.height))
    canvas.paste(_SHADOW_COLOR, (0, 0), shade)


def _encode(canvas, comment: str) -> Rendered:
    from PIL import Image

    for attempt in range(_SHRINK_TRIES + 1):
        if attempt:
            size = (max(1, round(canvas.width * _SHRINK)), max(1, round(canvas.height * _SHRINK)))
            canvas = canvas.resize(size, Image.LANCZOS)
        out = io.BytesIO()
        canvas.save(out, "JPEG", quality=_QUALITY, subsampling=0, comment=comment.encode("ascii"))
        if out.tell() <= MAX_BYTES:
            return Rendered(out.getvalue(), canvas.width, canvas.height)
    raise RenderRefused("image_too_large")


def render(photo: bytes, background: bytes, *, shape: Shape, padding: float, corners: float, shadow: Shadow,
           comment: str) -> Rendered:
    """``photo`` on ``background``; raises :class:`RenderRefused` (a background that does not open
    raises it as :class:`BackgroundRefused`)."""
    from PIL import Image, ImageChops, ImageOps

    with _TURN:
        front = _open(photo, animated_ok=False)
        try:
            back = _open(background, animated_ok=True)
        except RenderRefused as exc:
            raise BackgroundRefused(exc.code) from exc
        place = layout(front.size, back.size, shape=shape, padding=padding, corners=corners, shadow=shadow)
        size = (place.width, place.height)
        if back.mode == "RGBA":  # a transparent design stands on white
            white = Image.new("RGB", back.size, (255, 255, 255))
            white.paste(back, (0, 0), back)
            back = white
        canvas = ImageOps.fit(back, size, Image.LANCZOS)
        del back
        box = (place.photo_width, place.photo_height)
        if front.size != box:
            front = front.resize(box, Image.LANCZOS)
        mask = _corner_mask(*box, place.radius)
        if front.mode == "RGBA":
            mask = ImageChops.multiply(mask, front.getchannel("A"))
        _cast_shadow(canvas, mask, place)
        canvas.paste(front.convert("RGB"), (place.x, place.y), mask)
        return _encode(canvas, comment)


class BackgroundRefused(RenderRefused):
    """The background, not the photo, is what cannot be read."""
