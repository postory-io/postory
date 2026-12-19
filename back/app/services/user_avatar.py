"""The user's own photo (Settings → General): shown wherever Postory draws its user.

``users.avatar_url`` also holds the picture Google or X signs the user in with. One uploaded here is
told from those by where it lives, ``{user_id}/avatar/`` in our storage (:func:`own_avatar_key`), and
a provider's picture never replaces it. It goes with the account: erasure deletes the whole
``{user_id}/`` prefix (``tasks/user_purge``).
"""

from __future__ import annotations

import io
import logging
import uuid
from typing import Optional

from fastapi import status
from sqlalchemy.orm import Session

from app.config import settings
from app.models.user import User
from app.services import r2_storage
from app.services.coded_http_error import CodedHTTPException
from app.services.images.generate import MAX_PIXELS
from app.services.media_image_size import UPLOADABLE_FORMATS
from app.services.media_upload_events import UNREADABLE_IMAGE

logger = logging.getLogger(__name__)

#: The stored square's side: the widest place it shows is 80 px, at 3x density.
AVATAR_SIDE = 512
_WEBP_QUALITY = 88


def own_avatar_key(user: User) -> Optional[str]:
    """The storage key of the photo the user uploaded; None for a provider's picture or none."""
    prefix = f"{user.id}/avatar/"
    base = f"{settings.r2_public_url}/" if settings.r2_public_url else None
    url = user.avatar_url
    if not base or not url or not url.startswith(base + prefix):
        return None
    return url[len(base):]


def _square(data: bytes) -> bytes:
    """The photo upright, cut to its centre square and written again as WebP with no metadata:
    the storage is public, so a phone photo's GPS must not survive."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in UPLOADABLE_FORMATS or img.width * img.height > MAX_PIXELS:
                raise ValueError("not an image we take")
            img.load()
            upright = ImageOps.exif_transpose(img).convert("RGBA")
            square = ImageOps.fit(upright, (AVATAR_SIDE, AVATAR_SIDE), Image.Resampling.LANCZOS)
            square.info = {}
            out = io.BytesIO()
            square.save(out, format="WEBP", quality=_WEBP_QUALITY)
            return out.getvalue()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This image file is damaged or not a real image. Try exporting it again.",
            code=UNREADABLE_IMAGE,
        ) from None


def _drop(key: Optional[str]) -> None:
    """Delete a photo no account shows any more. A failure costs one stray file, never the request."""
    if key is None:
        return
    try:
        r2_storage.delete_object(key)
    except Exception:
        logger.warning("A replaced avatar was not deleted", exc_info=True,
                       extra={"failure_kind": "avatar_delete_failed"})


def set_avatar(db: Session, user: User, data: bytes) -> User:
    """Store ``data`` as the user's photo in place of whatever showed. Commits."""
    body = _square(data)
    replaced = own_avatar_key(user)
    # A new address each time: every cache on the way keeps the old one's bytes.
    key = f"{user.id}/avatar/{uuid.uuid4()}.webp"
    r2_storage.upload_bytes(key, body, "image/webp")
    user.avatar_url = f"{settings.r2_public_url}/{key}"
    db.commit()
    _drop(replaced)
    return user


def remove_avatar(db: Session, user: User) -> User:
    """Take the user's own photo off; a provider's picture is not ours to remove. Commits."""
    key = own_avatar_key(user)
    if key is not None:
        user.avatar_url = None
        db.commit()
        _drop(key)
    return user
