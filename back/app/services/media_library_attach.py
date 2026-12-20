"""Attach a reference to a gallery asset to an editable post."""

from __future__ import annotations

import logging

from botocore.exceptions import BotoCoreError, ClientError
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services.media_library import asset_for_storage_key, clean_alt, owned_asset

#: The statuses a post takes new media in (``media.request_upload``'s list).
logger = logging.getLogger(__name__)
_EDITABLE_POST_STATUSES = ("draft", "scheduled", "session_shadow", "archived")


def _segment_for(post: Post, part: int) -> Optional[UUID]:
    segments = sorted(post.segments or [], key=lambda s: s.position)
    if part < 1 or part - 1 > len(segments):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "part_out_of_range", "message": "That part does not exist."},
        )
    return None if part == 1 else segments[part - 2].id


def require_segment(post: Post, segment_id: Optional[UUID]) -> None:
    """``segment_id`` (``None``: part 1) is one of ``post``'s parts, else
    :func:`_segment_for`'s 422 ``part_out_of_range``."""
    if segment_id is not None and not any(s.id == segment_id for s in post.segments or []):
        _segment_for(post, 0)


def placement(post: Post, segment_id: Optional[UUID], unplaced: bool) -> tuple[Optional[UUID], bool]:
    """Where a composer's new file lands: ``(segment_id, unplaced)`` for its row.

    The composer names a part the server already has by its segment id — the file
    is on that part at once — and a part only the composer has (a new, unsaved one)
    by ``unplaced``: on no part until a save lists its id. A
    segment id that is not this post's (removed by another save since the composer
    opened, or another post's) is a part the server does not have: unplaced, never
    part 1. Neither: part 1.
    """
    if segment_id is not None:
        if any(s.id == segment_id for s in post.segments or []):
            return segment_id, False
        return None, True
    return None, bool(unplaced)


def attach_from_library(
    db: Session, user: User, post_id: UUID, asset_id: UUID, *, part: int = 1,
    alt_text: Optional[str] = None, chat_photo=None, file_name: str | None = None,
    segment_id: Optional[UUID] = None, unplaced: bool = False,
) -> PostMedia:
    """Copy a library file onto a post (part 1 unless ``part`` names another;
    ``segment_id`` / ``unplaced``, when given, place it as :func:`placement` does).

    Shared files take no additional gallery space. The same editability rules as a web upload (``media.request_upload``): the caller's
    post in an editable status, the per-post cap and the rolling upload
    quota. The new attachment starts with the file's alt unless one is given.
    """
    from app.services.media import MAX_MEDIA_PER_THREAD_POST, RETENTION_DAYS
    from app.services.posts.locking import lock_post

    if not lock_post(db, user.id, post_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).one()
    if post.status not in _EDITABLE_POST_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Can only upload media to draft, scheduled, or archived posts",
        )
    from app.services import post_generation_receipts as receipts

    change = receipts.begin(db, post_id)  # a generation's run changes drafts alone
    # Read fresh under the library lock: an audio's length the worker stored since a
    # caller loaded the file is the one copied (``media_audio``).
    asset = owned_asset(db, user.id, asset_id, lock=True)
    if segment_id is not None or unplaced:
        segment_id, unplaced = placement(post, segment_id, unplaced)
    else:
        segment_id = _segment_for(post, part)
    current = (
        db.query(PostMedia)
        .filter(PostMedia.post_id == post.id, PostMedia.status.in_(["pending", "uploaded"]))
        .all()
    )
    if len(current) >= MAX_MEDIA_PER_THREAD_POST:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Maximum {MAX_MEDIA_PER_THREAD_POST} media per post",
        )
    source = chat_photo or asset
    if chat_photo and (chat_photo.source_asset_id != asset.id or chat_photo.status != "uploaded"
                       or chat_photo.user_id != user.id
                       or asset_for_storage_key(db, user.id, chat_photo.r2_key) is not asset):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Photo not found")
    media_id = uuid4()
    now = datetime.now(timezone.utc)
    media = PostMedia(
        id=media_id,
        post_id=post.id,
        segment_id=segment_id,
        unplaced=unplaced,
        user_id=user.id,
        r2_key=source.r2_key,
        public_url=source.public_url,
        media_type=asset.media_type,
        mime_type=source.mime_type,
        file_size=source.file_size,
        file_name=file_name or asset.file_name,
        status="uploaded",
        position=max((m.position for m in current), default=-1) + 1,
        duration_seconds=asset.duration_seconds,
        width=source.width,
        height=source.height,
        frame_rate=asset.frame_rate,
        uploaded_at=now,
        expires_at=now + timedelta(days=RETENTION_DAYS),
        alt_text=asset.alt_text if alt_text is None else clean_alt(alt_text),
        asset_id=asset.id,
    )
    from app.services import media_video
    try:
        needs_faststart = media_video.inspect_upload(media, media.file_size)
    except media_video.UnreadableVideo:  # saved before the confirm refused one: attached as it is
        needs_faststart = False
    db.add(media)
    asset.last_used_at = now
    receipts.end(db, change)
    db.commit()
    db.refresh(media)
    if needs_faststart:
        media_video.queue_faststart(media.id)
    return media


def copy_post_media(
    db: Session,
    source_post_id: UUID,
    dest_post_id: UUID,
    dest_user_id: UUID,
    segment_id_map: dict[UUID, UUID] | None = None,
    *,
    whole: bool = False,
) -> int:
    """Copy all media from one post to another using server-side R2 copy.

    For thread posts, ``segment_id_map`` translates source segment ids to the
    destination's freshly-created segment ids so per-part media lands on the
    right part. Source media whose segment isn't in the map (or part-1 media,
    segment_id NULL) is copied as part-1 media on the destination.

    Returns how many source files were not copied: not ``uploaded`` (expired,
    removed) or, unless ``whole``, a copy storage failed. ``whole`` (the
    Duplicate): every uploaded file or none — a storage
    failure raises :class:`MediaCopyFailed` and the library limit its
    ``LimitExceeded``, the objects already copied are deleted, nothing is
    committed (the caller rolls back and commits); a file whose stored object is
    gone counts as not copied.
    """
    from app.services.media import get_post_media

    source_media = get_post_media(db, source_post_id)
    segment_id_map = segment_id_map or {}
    # The clone is a brand-new blob, so it gets a fresh retention window. Cloning
    # the source's stamps would hand a duplicate of nearly-expired media an expiry
    # that is hours away (or already past) and the GC would reclaim it immediately.
    now = datetime.now(timezone.utc)
    skipped = 0
    copied_keys: list[str] = []
    try:
        for m in source_media:
            if m.status != "uploaded":
                skipped += 1
                continue
            if not _copy_one(db, m, dest_post_id, dest_user_id, segment_id_map, now, copied_keys, whole):
                skipped += 1
    except BaseException:
        if whole and copied_keys:
            from app.services import r2_storage

            for key in copied_keys:  # best effort: the hourly orphan sweep is the backstop
                r2_storage.delete_object(key)
        raise
    if not whole:
        db.commit()
    return skipped


class MediaCopyFailed(RuntimeError):
    """Storage could not copy a post's file (``copy_post_media(whole=True)``): retryable."""


def _object_gone(exc: BaseException) -> bool:
    """Storage answered that the source object does not exist (a provider code, not a message)."""
    if not isinstance(exc, ClientError):
        return False
    error = exc.response.get("Error", {}) if hasattr(exc, "response") else {}
    return str(error.get("Code")) in {"NoSuchKey", "404", "NotFound"}


def _copy_one(db, m: PostMedia, dest_post_id, dest_user_id, segment_id_map, now, copied_keys, whole) -> bool:
    """One source file onto the destination post; False when it was not copied."""
    from app.services.media import RETENTION_DAYS
    from app.services.media_library import copy_into_library
    from app.services.media_types import is_library_key

    new_id = uuid4()
    if m.asset_id and m.user_id == dest_user_id and is_library_key(m.r2_key):
        new_r2_key, public_url, asset_id = m.r2_key, m.public_url, m.asset_id
    else:
        try:
            asset, twin = copy_into_library(
                db, db.get(User, dest_user_id), source_key=m.r2_key, file_size=m.file_size,
                media_type=m.media_type, mime_type=m.mime_type, file_name=m.file_name,
                width=m.width, height=m.height, duration_seconds=m.duration_seconds,
                frame_rate=m.frame_rate, alt_text=m.alt_text, explicit=False,
            )
        except (OSError, BotoCoreError, ClientError, RuntimeError) as exc:
            if not whole:
                logger.exception("Failed to copy media %s, skipping", m.id)
                return False
            if _object_gone(exc):
                logger.warning("Media %s has no stored object; not copied", m.id)
                return False
            logger.exception("Failed to copy media %s", m.id)
            raise MediaCopyFailed(f"storage could not copy media {m.id}") from exc
        if not twin:
            copied_keys.append(asset.r2_key)
        new_r2_key, public_url, asset_id = asset.r2_key, asset.public_url, asset.id

    db.add(PostMedia(
        id=new_id,
        post_id=dest_post_id,
        segment_id=segment_id_map.get(m.segment_id) if m.segment_id else None,
        user_id=dest_user_id,
        r2_key=new_r2_key,
        public_url=public_url,
        media_type=m.media_type,
        mime_type=m.mime_type,
        file_size=m.file_size,
        file_name=m.file_name,
        status=m.status,
        position=m.position,
        duration_seconds=m.duration_seconds,
        width=m.width,
        height=m.height,
        frame_rate=m.frame_rate,
        alt_text=m.alt_text,
        asset_id=asset_id,
        copied_from_id=m.id,
        uploaded_at=now,
        expires_at=now + timedelta(days=RETENTION_DAYS),
    ))
    return True
