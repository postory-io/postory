"""Another picture in an attachment's place: the same row, id, part, position and alt text.

The one swap of every surface that puts an image on a background (``services/backdrops``) while it is
on a post. It holds no lock and commits nothing: the caller locks the post and brings its surface's
guards — ``posts.update.update_post`` (the owner's save; ``copy_edit.reconcile`` sees the new file as a
changed copy), the chat's ``chat_attachments.attach._locked``, the MCP tools' drafts-only check.
"""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from fastapi import status
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import media_library
from app.services.coded_http_error import CodedHTTPException
from app.services.media_types import is_library_key

#: The attachment or the picture is gone, or is no image: nothing was changed.
MEDIA_SWAP_GONE = "media_swap_gone"


def _refused() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_409_CONFLICT, "This image was changed or removed in the meantime. Reload to see it.",
        code=MEDIA_SWAP_GONE,
    )


def swap_media(
    db: Session, user: User, post_id: UUID, media_id: UUID, asset_id: UUID, *, file_name: str | None = None,
) -> PostMedia:
    """The post's image ``media_id`` shows the library image ``asset_id`` from now on. Flushes."""
    # What the caller set before (the same save's part of this very row) is written first: the fresh
    # read below takes the row from the database, and sessions here do not autoflush.
    db.flush()
    media = db.query(PostMedia).filter(
        PostMedia.id == media_id, PostMedia.post_id == post_id, PostMedia.user_id == user.id,
        PostMedia.status == "uploaded", PostMedia.media_type == "image",
    ).populate_existing().first()
    asset = media_library._live(db, user.id).filter(
        MediaAsset.id == asset_id, MediaAsset.media_type == "image").first()
    if media is None or asset is None:
        raise _refused()
    if media.r2_key == asset.r2_key:
        return media
    if not is_library_key(media.r2_key):
        # Its own object, from before the gallery held every file: the gallery keeps it.
        media_library.link_post_file(db, user, media, explicit=False)
    media.r2_key, media.public_url, media.asset_id = asset.r2_key, asset.public_url, asset.id
    media.mime_type, media.file_size = asset.mime_type, asset.file_size
    media.width, media.height = asset.width, asset.height
    media.file_name = file_name or asset.file_name
    db.flush()
    return media


def apply_swaps(db: Session, user: User, post: Post, swaps: Iterable) -> None:
    """A save's ``media_swaps`` (``schemas.media_swap.MediaSwap``), all or none (the caller rolls back).
    A post that went out keeps the pictures it went out with."""
    if post.status == "published":
        raise _refused()
    for swap in swaps:
        swap_media(db, user, post.id, swap.media_id, swap.asset_id)
