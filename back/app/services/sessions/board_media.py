"""The media and deliveries of a chat's board posts, for a read-only view of another user's chat.

A board card (``SessionPostCard``) reads its post's media at ``GET /api/posts/{id}/media``, a thread's
parts at ``GET /api/posts/{id}`` and its delivery rows at ``GET /api/v1/scheduled-posts?post_id={id}``;
all are the caller's own reads, so a viewer opening another user's chat
(``routes/sessions.get_session_route``, ``foreign_access``) got a 404 or an empty list: a text-only card with
no deliveries. The session's GET, already authorized, answers them instead — only for a non-owner
read, only the posts this session's board names (a post's shadow, its saved draft, the draft its
placement names), and only under the session owner's user id; the owner reads stay owner-only. The files
are the owner's own rows with their stored URLs: no new storage access. A card names its account by its
connector, which the viewer's own list cannot give: ``read_board_connections`` answers the owner's
accounts this chat names, their display fields only. Blocking: call each through
``run_off_loop``.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional
from uuid import UUID

from app.schemas.post_media import PostMediaResponse
from app.schemas.session import BoardConnection, BoardCover, BoardPostMedia, SessionPost

logger = logging.getLogger(__name__)

#: ``GET /api/v1/scheduled-posts``'s default page, the one a card reads.
_ROWS_PAGE = 100


def _uuid(value) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def board_post_ids(posts: Iterable[SessionPost]) -> list[UUID]:
    """Each post id the board's cards may read their media from (``cardMediaPostId``'s candidates)."""
    ids: list[UUID] = []
    for post in posts:
        placed = post.placement.post_id if post.placement else None
        ids += [i for i in (_uuid(v) for v in (post.db_post_id, post.saved_draft_id, placed) if v) if i]
    return list(dict.fromkeys(ids))


def _deliveries(db, owner: UUID, post_ids: list[UUID]) -> dict:
    """Each post's delivery rows as ``GET /api/v1/scheduled-posts?post_id=`` lists them to the owner."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.scheduled_posts_serialize import _scheduled_post_to_response, prime_page

    if not post_ids:
        return {}
    rows = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.user_id == owner, ScheduledPost.post_id.in_(post_ids))
        .order_by(ScheduledPost.scheduled_at.asc(), ScheduledPost.id.asc())
        .all()
    )
    # The card's read is the route's first page (its default limit): the earliest rows of each post.
    kept: dict = {}
    for sp in rows:
        if len(kept.setdefault(sp.post_id, [])) < _ROWS_PAGE:
            kept[sp.post_id].append(sp)
    prime_page(db, [sp for page in kept.values() for sp in page])
    return {pid: [_scheduled_post_to_response(sp) for sp in page] for pid, page in kept.items()}


def read_board_media(owner_id, posts: Iterable[SessionPost]) -> list[BoardPostMedia]:
    """The owner's media and delivery rows on each post the board names, read as the owner (``owner_id``) reads them.

    Never a post another user owns, nor one this board does not name. A failed read answers nothing:
    the cards then show their text, never the page's error."""
    from app.database import SessionLocal
    from app.models.post import Post
    from app.services.media import get_post_media
    from app.services.posts.serialize import post_to_response

    owner = _uuid(owner_id)
    ids = board_post_ids(posts)
    if owner is None or not ids:
        return []
    db = SessionLocal()
    try:
        rows = db.query(Post).filter(Post.user_id == owner, Post.id.in_(ids)).all()
        deliveries = _deliveries(db, owner, [post.id for post in rows])
        out: list[BoardPostMedia] = []
        for post in rows:
            media = get_post_media(db, post.id)
            # Its parts as GET /api/posts/{id} gives them (part 1's media, each part's own).
            shaped = post_to_response(post, None, media)
            out.append(BoardPostMedia(
                post_id=str(post.id),
                media=[PostMediaResponse.model_validate(m) for m in media],
                content=shaped.content,
                part_media=shaped.media,
                segments=shaped.segments,
                scheduled_posts=deliveries.get(post.id, []),
            ))
        return out
    except Exception:  # noqa: BLE001 — a read for a read-only view; the page stands without it
        logger.exception("[STUDIO] read-only board media read failed")
        db.rollback()
        return []
    finally:
        db.close()


def board_connection_ids(detail, board_media: Iterable[BoardPostMedia] = ()) -> list[UUID]:
    """Each account this chat names: its default ("Write for") and its posts' accounts, every board post's own
    (its main one, its versions, its placement's, its sent ones) and each delivery row ``board_media`` read."""
    raw: list = [detail.social_connection_id, *detail.social_connection_ids, *detail.posts_connection_ids]
    for post in detail.posts:
        raw += [post.social_connection_id, *(post.per_connection_settings or {}).keys()]
        if post.placement:
            raw += [*post.placement.connection_ids, *post.placement.sent.keys(),
                    *(t.connection_id for t in post.placement.times)]
    for media in board_media:
        raw += [row.social_connection_id for row in media.scheduled_posts]
    return list(dict.fromkeys(i for i in (_uuid(v) for v in raw if v) if i))


def read_board_connections(owner_id, ids: Iterable[UUID]) -> list[BoardConnection]:
    """The owner's accounts among ``ids``, their display fields only, read under ``owner_id``.

    A board card names its account by its connector; the viewer's own would be wrong, so the read-only view
    gets these. Never another user's account, nor one this chat does not name. A failed read answers
    nothing: the cards then show the owner's name, never the page's error."""
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    owner = _uuid(owner_id)
    ids = list(ids)
    if owner is None or not ids:
        return []
    db = SessionLocal()
    try:
        rows = (
            db.query(SocialConnection)
            .filter(SocialConnection.user_id == owner, SocialConnection.id.in_(ids))
            .all()
        )
        order = {i: n for n, i in enumerate(ids)}
        return [
            BoardConnection(
                id=str(c.id),
                platform=c.platform,
                platform_user_id=c.platform_user_id,
                platform_username=c.platform_username,
                platform_display_name=c.platform_display_name,
                platform_avatar_url=c.platform_avatar_url,
                verified_type=c.verified_type,
            )
            for c in sorted(rows, key=lambda c: order[c.id])
        ]
    except Exception:  # noqa: BLE001 — a read for a read-only view; the page stands without it
        logger.exception("[STUDIO] read-only board connections read failed")
        db.rollback()
        return []
    finally:
        db.close()


#: The per-account setting that names a video's cover (any network's), one of the owner's library files.
_COVER_KEY = "thumbnail_media_id"


def read_board_covers(owner_id, posts: Iterable[SessionPost]) -> list[BoardCover]:
    """The owner's library files the board's posts name as a video's cover, read under ``owner_id``.

    A card reads its cover at ``GET /api/media-library/{id}``, an owner-only read, so the read-only view
    showed a video frame instead (PROJECT signal admin-preview-youtube-cover-404). Never another user's file,
    nor one the board does not name. A failed read answers nothing: the card then shows the frame."""
    from app.database import SessionLocal
    from app.models.media_asset import MediaAsset
    from app.services.media_library import _live

    owner = _uuid(owner_id)
    ids = list(dict.fromkeys(
        i for i in (
            _uuid(entry.get(_COVER_KEY))
            for post in posts
            for entry in (post.per_connection_settings or {}).values()
            if isinstance(entry, dict) and entry.get(_COVER_KEY)
        ) if i
    ))
    if owner is None or not ids:
        return []
    db = SessionLocal()
    try:
        rows = _live(db, owner).filter(MediaAsset.id.in_(ids)).all()
        return [BoardCover(id=str(a.id), url=a.public_url, file_name=a.file_name) for a in rows]
    except Exception:  # noqa: BLE001 — a read for a read-only view; the page stands without it
        logger.exception("[STUDIO] read-only board covers read failed")
        db.rollback()
        return []
    finally:
        db.close()


__all__ = ["board_connection_ids", "board_post_ids", "read_board_connections", "read_board_covers", "read_board_media"]
