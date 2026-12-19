"""Factories for posts, thread segments and post media.

Contract: session first,
everything else keyword-only, every field defaulted, uniqueness via uuid4,
``db.flush()`` never ``db.commit()``, ORM objects returned.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.user import User
from tests.factories.clock import created_stamp

__all__ = [
    "make_post",
    "make_thread_post",
    "make_post_media",
    "make_post_segment",
]

# media_type -> (mime_type, file extension)
_MEDIA_DEFAULTS: dict[str, tuple[str, str]] = {
    "image": ("image/jpeg", "jpg"),
    "video": ("video/mp4", "mp4"),
    "gif": ("image/gif", "gif"),
}


def make_post(
    db: Session,
    user: User,
    *,
    content: str = "hello world",
    status: str = "draft",
    social_connection_id: uuid.UUID | None = None,
    is_thread: bool = False,
    per_connection_settings: dict[str, Any] | None = None,
    topic_tag: str | None = None,
    is_ghost: bool = False,
    event_date: datetime | None = None,
    model: str | None = None,
    community_id: str | None = None,
    share_with_followers: bool = True,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    **extra: Any,
) -> Post:
    """A saved post. ``status`` is a plain VARCHAR(20) (draft/scheduled/posted/...)."""
    now = created_stamp()
    post = Post(
        id=uuid.uuid4(),
        user_id=user.id,
        content=content,
        status=status,
        model=model,
        social_connection_id=social_connection_id,
        topic_tag=topic_tag,
        community_id=community_id,
        share_with_followers=share_with_followers,
        per_connection_settings=(
            {} if per_connection_settings is None else per_connection_settings
        ),
        is_thread=is_thread,
        is_ghost=is_ghost,
        created_at=created_at or now,
        updated_at=updated_at or now,
        event_date=event_date or now,
        **extra,
    )
    db.add(post)
    db.flush()
    return post


def make_post_segment(
    db: Session,
    post: Post,
    *,
    content: str = "part",
    position: int = 0,
    user_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    **extra: Any,
) -> PostSegment:
    """One thread part 2..N.

    ``position`` is 1-indexed in production data (part 1 lives on ``Post.content``)
    and is UNIQUE per ``post_id`` — pass distinct values when creating several.
    """
    now = created_stamp()
    segment = PostSegment(
        id=uuid.uuid4(),
        post_id=post.id,
        user_id=user_id or post.user_id,
        position=position,
        content=content,
        created_at=created_at or now,
        updated_at=updated_at or now,
        **extra,
    )
    db.add(segment)
    db.flush()
    return segment


def make_thread_post(
    db: Session,
    user: User,
    *,
    parts: Sequence[str] | Iterable[str] = ("part one", "part two"),
    **kw: Any,
) -> Post:
    """A thread post: part 1 on ``Post.content``, parts 2..N as ``PostSegment`` rows.

    Segment positions are 1-indexed and follow the order of ``parts``, matching
    ``app/api/routes/posts.py`` (``for i, part in enumerate(parts[1:], start=1)``).
    """
    part_list = list(parts)
    if not part_list:
        part_list = ["part one"]

    kw.setdefault("content", part_list[0])
    kw["is_thread"] = kw.get("is_thread", True)
    post = make_post(db, user, **kw)

    for index, text in enumerate(part_list[1:], start=1):
        make_post_segment(db, post, content=text, position=index)

    db.flush()
    db.refresh(post)
    return post


def make_post_media(
    db: Session,
    post: Post,
    *,
    media_type: str = "image",
    r2_key: str | None = None,
    position: int = 0,
    segment_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    public_url: str | None = None,
    mime_type: str | None = None,
    file_size: int = 12_345,
    file_name: str | None = None,
    status: str = "uploaded",
    uploaded_at: datetime | None = None,
    expires_at: datetime | None = None,
    created_at: datetime | None = None,
    **extra: Any,
) -> PostMedia:
    """A media attachment. ``segment_id=None`` means part 1 (the parent post)."""
    now = created_stamp()
    suffix = uuid.uuid4().hex[:8]
    default_mime, ext = _MEDIA_DEFAULTS.get(media_type, ("application/octet-stream", "bin"))
    key = r2_key or f"media/{post.user_id}/{suffix}.{ext}"

    media = PostMedia(
        id=uuid.uuid4(),
        post_id=post.id,
        segment_id=segment_id,
        user_id=user_id or post.user_id,
        r2_key=key,
        public_url=public_url or f"https://cdn.test.postory/{key}",
        media_type=media_type,
        mime_type=mime_type or default_mime,
        file_size=file_size,
        file_name=file_name or f"file-{suffix}.{ext}",
        status=status,
        position=position,
        uploaded_at=uploaded_at or (now if status == "uploaded" else None),
        expires_at=expires_at,
        created_at=created_at or now,
        **extra,
    )
    db.add(media)
    db.flush()
    return media
