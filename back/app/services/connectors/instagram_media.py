"""The URLs Instagram fetches a post's media from, made at delivery.

Instagram takes JPEG photos only (Meta's Content Publishing spec): a PNG or WebP
attachment is converted here to a temporary JPEG for this delivery
and handed over as a presigned GET URL — the same
path Threads uses (r2.dev public URLs are blocked by Meta). The derived file
is deleted once Instagram has processed its container (:func:`drop_derived`).

A feed photo (a post or a carousel item) must be between 4:5 and 1.91:1: one
outside is refused with the reason, never cropped. Its size comes from the
upload when known, else from the file's head (``media_image_size``).
"""

from __future__ import annotations

import asyncio
import io
import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, status

from app.services import publish_failure_codes as failure_codes
from app.services.media_image_size import TooLargeToSend
from app.services.networks.instagram import FEED_ASPECT_MAX, FEED_ASPECT_MIN, aspect_ok
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

JPEG = "image/jpeg"
_JPEG_QUALITY = 92


@dataclass(frozen=True)
class SendMedia:
    """One attachment as Instagram receives it."""

    id: UUID
    is_video: bool
    url: str
    alt_text: str | None
    derived_key: str | None = None


def _aspect_refusal() -> HTTPException:
    return with_failure_code(HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=(
            "Instagram feed photos must be between 4:5 (portrait) and 1.91:1 (landscape). "
            "Crop the photo, or post it as a story."
        ),
    ), failure_codes.CLIENT_ERROR)


def _too_large_refusal() -> HTTPException:
    return with_failure_code(HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=(
            "One of your images is too large to send to Instagram (over 40 megapixels). "
            "Replace it with a smaller one and try again."
        ),
    ), failure_codes.CLIENT_ERROR)


def _to_jpeg(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """A JPEG of ``data`` (turned as its EXIF says, transparency on white) and its size."""
    from PIL import Image, ImageOps

    from app.services.media_image_size import open_to_send

    with open_to_send(data) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
        return out.getvalue(), img.size


def _prepare_sync(items: list, dims: dict, *, feed: bool, owner_id: UUID) -> list[SendMedia]:
    from app.services import r2_storage
    from app.services.media_image_size import stored_image_size

    made: list[str] = []
    out: list[SendMedia] = []
    try:
        for item in items:
            if item.media_type == "video":
                out.append(SendMedia(item.id, True, r2_storage.generate_presigned_get_url(item.r2_key), None))
                continue
            if (item.mime_type or JPEG) == JPEG:
                size = dims.get(item.id) or (stored_image_size(item.r2_key, item.file_size or 0) if feed else None)
                if feed and size and not aspect_ok(size, FEED_ASPECT_MIN, FEED_ASPECT_MAX):
                    raise _aspect_refusal()
                out.append(SendMedia(item.id, False, r2_storage.generate_presigned_get_url(item.r2_key), item.alt_text))
                continue
            buf = io.BytesIO()
            r2_storage.download_fileobj(item.r2_key, buf)
            try:
                data, size = _to_jpeg(buf.getvalue())
            except TooLargeToSend:
                raise _too_large_refusal() from None
            if feed and not aspect_ok(size, FEED_ASPECT_MIN, FEED_ASPECT_MAX):
                raise _aspect_refusal()
            # A second delivery may be fetching this same original. Each conversion
            # has its own key in the one-hour staging sweep, including after a crash.
            key = r2_storage.staging_key(owner_id, f"instagram-{uuid4()}.jpg")
            made.append(key)
            r2_storage.upload_bytes(key, data, JPEG)
            out.append(SendMedia(item.id, False, r2_storage.generate_presigned_get_url(key), item.alt_text, key))
    except BaseException:
        _drop_sync(made)
        raise
    return out


def _drop_sync(keys: list[str]) -> None:
    if not keys:
        return
    from app.services import r2_storage

    try:
        left = r2_storage.delete_objects(keys)
    except Exception:
        logger.error("Instagram: derived JPEGs not deleted", exc_info=True)
        return
    if left:
        logger.error("Instagram: %d derived JPEGs survived the delete", len(left))


async def prepare_media(items: list, dims: dict, *, feed: bool, owner_id: UUID) -> list[SendMedia]:
    """Each attachment's URL for Instagram (PNG/WebP converted to JPEG), in order.

    ``items`` are ``media_selection.PublishMedia``; ``dims`` maps an image's id to
    its known ``(width, height)``. ``feed``: a post or carousel (the aspect rule
    applies), not a story or reel. Off the event loop: it reads and writes R2.
    """
    return await asyncio.to_thread(_prepare_sync, list(items), dict(dims), feed=feed, owner_id=owner_id)


async def drop_derived(media: list[SendMedia]) -> None:
    """Delete the JPEGs made for this send (best effort: a failure is logged)."""
    keys = [m.derived_key for m in media if m.derived_key]
    if keys:
        await asyncio.to_thread(_drop_sync, keys)
