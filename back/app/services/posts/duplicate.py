"""Duplicate a post into a new independent draft.

Moved out of ``app/api/routes/posts.py`` so that module fits under the 500-line
cap. The web's Duplicate and the MCP ``duplicate_draft`` tool
(``/api/v1/drafts/{post_id}/duplicate``) copy through it and
fire the same events (:func:`capture_duplicated`: ``post_created`` source
``duplicate`` and ``post_repurposed``). An agent's copy carries its provenance
and grant and an ``idempotency_key``, replayed as ``create_post`` replays one.
"""

from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.media import copy_post_media, get_post_media
from app.services.media_library_attach import MediaCopyFailed

from .copying import copy_post
from .ownership import load_connection


@dataclass
class DuplicatedPost:
    """Everything the route needs for the response and the two analytics events."""

    post: Post
    connection: SocialConnection | None
    media_list: list
    source: Post
    part_count: int
    #: An ``idempotency_key`` already used: the copy it made, nothing new written.
    replayed: bool = False
    #: Source files this call did not copy: no longer stored (expired, removed). Every
    #: stored one is. A replay carries 0: the first answer's count is not recorded, and
    #: the copy's present files are no record of it (a file removed from the
    #: copy since would read as one never copied).
    not_copied: int = 0


def _replay(db: Session, user: User, src: Post, idempotency_key: Optional[UUID]) -> Optional[DuplicatedPost]:
    """The copy ``idempotency_key`` already made of ``src``, or None. A key that made
    another post is an ``IdempotencyConflict``."""
    from .crud import _find_replay

    found = _find_replay(db, user.id, idempotency_key)
    if found is None:
        return None
    if found.source_post_id != src.id:
        raise IdempotencyConflict()
    return DuplicatedPost(
        post=found, connection=load_connection(db, user.id, found.social_connection_id),
        media_list=get_post_media(db, found.id), source=src,
        part_count=1 + len(found.segments), replayed=True,
    )


#: A storage failure mid-copy: retryable, and nothing was saved.
STORAGE_COPY_FAILED = "File storage could not copy this post's media, so no copy was saved. Try again in a minute."


class IdempotencyConflict(Exception):
    """The ``idempotency_key`` already made a different post."""


def duplicate_post(
    db: Session,
    user: User,
    post_id: UUID,
    *,
    created_via: str = "duplicate",
    idempotency_key: Optional[UUID] = None,
    mcp_grant_id: Optional[UUID] = None,
) -> DuplicatedPost:
    """Copy a post (``copying.copy_post``) and its per-part media into a fresh draft. Commits.

    Used by the calendar card's "Duplicate" action to repurpose a post
    (server-side R2 copy); the new post is always a fresh ``draft`` with no
    schedule and no reply target. ``created_via``/``mcp_grant_id``: an agent's copy
    (MCP ``duplicate_draft``); ``idempotency_key``: a retry answers the copy the
    key made (``replayed``). Every stored file is copied or nothing is saved:
    storage failing a copy is a 503 ``storage_unavailable``, no library room its
    ``LimitExceeded``; a source file no longer stored is not copied
    (``not_copied``, counted by the call that copied, never by a replay).
    """
    from app.services.publish.mcp_authorization import grant_stopped, hold_grant

    src = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user.id)
        .first()
    )
    if not src:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    replay = _replay(db, user, src, idempotency_key)
    if replay is not None:
        return replay

    # An app's plug is copied only while that app may publish. Its grant is held to
    # the commit, so a revoke either is seen here or then finds the copy's plug.
    plug_grant = src.plug_mcp_grant_id
    if plug_grant is not None:
        hold_grant(db, user_id=user.id, grant_id=plug_grant)
    with_plug = plug_grant is None or not grant_stopped(db, user_id=user.id, grant_id=plug_grant)

    try:
        post, segment_id_map = copy_post(
            db, src, with_plug=with_plug,
            source_post_id=src.id,
            source_type="post",
            created_via=created_via,
            idempotency_key=idempotency_key,
            mcp_grant_id=mcp_grant_id,
        )
        # Clone media, mapping source segments → the new draft's segments by position
        # (part-1 media, segment_id NULL, is copied onto part 1). One commit with the
        # post: a file storage cannot copy, or no library room, saves no copy
        # at all — no half draft, no idempotency key left to replay it.
        not_copied = copy_post_media(db, src.id, post.id, user.id, segment_id_map, whole=True)
        db.commit()
    except IntegrityError:
        # A concurrent retry with the same key won the unique index.
        db.rollback()
        replay = _replay(db, user, src, idempotency_key)
        if replay is None:
            raise
        return replay
    except MediaCopyFailed:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "storage_unavailable", "message": STORAGE_COPY_FAILED},
        ) from None
    except BaseException:
        # LimitExceeded (``media_library_full``) and the rest: nothing saved.
        db.rollback()
        raise
    db.refresh(post)

    return DuplicatedPost(
        post=post,
        connection=load_connection(db, user.id, post.social_connection_id),
        media_list=get_post_media(db, post.id),
        source=src,
        part_count=1 + len(segment_id_map),
        not_copied=not_copied,
    )


def capture_duplicated(db: Session, user: User, dup: DuplicatedPost, *, created_via: Optional[str] = None) -> None:
    """The web Duplicate's events, after the commit: ``post_created`` (source
    ``duplicate``; ``created_via`` only for an agent's copy, as an MCP create sends
    it) and ``post_repurposed``, with its conversion. A replay fires nothing."""
    if dup.replayed:
        return
    from app.services.analytics import capture as analytics_capture

    from .created_event import capture_post_created

    post, media_list = dup.post, dup.media_list
    capture_post_created(
        db=db, user=user, post=post, source="duplicate",
        connection=dup.connection, media_count=len(media_list or []), created_via=created_via,
    )
    analytics_capture(
        distinct_id=user.id,
        event="post_repurposed",
        properties={
            "source_post_id": dup.source.id,
            "post_id": post.id,
            "source_status": dup.source.status,
            "has_media": bool(media_list),
            "part_count": dup.part_count,
        },
    )


__all__ = ["STORAGE_COPY_FAILED", "DuplicatedPost", "IdempotencyConflict", "capture_duplicated", "duplicate_post"]
