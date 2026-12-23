"""Public post preview links: create, revoke, resolve.

A link is made only on purpose — the web's "Share preview" button, MCP's
``share_preview: true`` or the public API's — and is the post's one LIVE link
(``models/post_share_link.py``). ``/p/<token>`` shows what each account of the
post would send, read through the one resolver of a post's parts
(``post_plan.effective_delivery_plan``), so the preview a client sees and what
goes out cannot disagree. An account whose queued delivery was confirmed
before it was queued (an MCP/API schedule: ``parts_confirmed_at``) sends its
frozen snapshot, not the still-editable draft, so its preview is that snapshot.

**What the public answer may carry.** Anyone with the URL reads it, so it is
built field by field here and never from a private serializer: per account the
platform, the display handle, display name, avatar and verified badge, and how
its network draws the post (``post_public_look``: the kind of post, a title, a
warning); per part its kind, text and media (URL, type, size, a video's length).
Never a user, post, connection or media id, the owner's email, a file name, a schedule or a delivery state.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from app.models.post import Post
from app.models.post_share_link import PostShareLink

#: 24 random bytes = 192 bits, 32 URL-safe characters.
TOKEN_BYTES = 24

#: A post status that is never shown: the chat composer's internal artifact
#: (``mcp/drafts_ops.HIDDEN_STATUS`` — hidden from the web posts list too).
_HIDDEN_STATUSES = frozenset({"session_shadow"})

#: Schedule rows that no longer target the account.
_DROPPED_SCHEDULE_STATUSES = ("cancelled", "skipped")

#: Schedule rows still to be sent: a confirmed one sends its snapshot.
_QUEUED_SCHEDULE_STATUSES = ("pending", "publishing")

_PLATFORM_ORDER = {"x": 0, "threads": 1, "bluesky": 2, "linkedin": 3}


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def share_url(token: str) -> str:
    from app.config import settings

    return f"{settings.frontend_url.rstrip('/')}/p/{token}"


def live_link(db: Session, post_id) -> Optional[PostShareLink]:
    return (
        db.query(PostShareLink)
        .filter(PostShareLink.post_id == post_id, PostShareLink.revoked_at.is_(None))
        .one_or_none()
    )


def create_link(db: Session, post: Post, user_id) -> PostShareLink:
    """The post's live link, made if it has none. Idempotent: a second call,
    or a race with another, answers the same link. Commits."""
    existing = live_link(db, post.id)
    if existing is not None:
        return existing
    link = PostShareLink(token=new_token(), post_id=post.id, created_by=user_id)
    db.add(link)
    try:
        db.commit()
    except IntegrityError:
        # Another request made the live link first (the partial unique index).
        db.rollback()
        existing = live_link(db, post.id)
        if existing is None:
            raise
        return existing
    db.refresh(link)
    return link


def revoke_link(db: Session, post_id) -> bool:
    """Revoke the post's live link. False when it had none. Commits."""
    link = live_link(db, post_id)
    if link is None:
        return False
    link.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return True


def preview_url_for(
    post: Post, *, db: Optional[Session] = None, create: bool = False
) -> Optional[str]:
    """The post's public preview URL, or None when it has no live link.

    ``create=True`` makes the link first (``share_preview: true`` on MCP's
    ``create_draft``/``schedule_draft`` and the public API's ``POST /posts``).
    ``db`` defaults to the session the post is loaded in. Creating commits.
    """
    db = db or object_session(post)
    if db is None:
        raise ValueError("preview_url_for needs a session: pass db= or a loaded post")
    link = create_link(db, post, post.user_id) if create else live_link(db, post.id)
    return share_url(link.token) if link is not None else None


# --------------------------------------------------------------------------- #
# Resolve: token -> the public preview
# --------------------------------------------------------------------------- #
def resolve(db: Session, token: str) -> Optional[dict[str, Any]]:
    """The public preview of the post behind a live token, or None (unknown,
    revoked, a hidden post, or a blocked owner — all one 404)."""
    from app.models.user import BLOCKED_STATUSES, User

    if not token or len(token) > 64:
        return None
    link = (
        db.query(PostShareLink)
        .filter(PostShareLink.token == token, PostShareLink.revoked_at.is_(None))
        .one_or_none()
    )
    if link is None:
        return None
    post = db.query(Post).filter(Post.id == link.post_id).one_or_none()
    if post is None or post.status in _HIDDEN_STATUSES:
        return None
    owner_status = db.query(User.status).filter(User.id == post.user_id).scalar()
    if owner_status is None or owner_status in BLOCKED_STATUSES:
        return None
    return {"accounts": _accounts(db, post)}


def _target_connections(db: Session, post: Post) -> list:
    """The owner's live accounts this post is for: its draft targets (primary
    first), then every account it is scheduled or delivered to."""
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.services.post_variants import draft_target_ids
    from app.services.posts.serialize import load_delivered_connection_ids

    connections = {
        str(conn.id): conn
        for conn in db.query(SocialConnection).filter(SocialConnection.user_id == post.user_id)
    }
    ids = draft_target_ids(post, connections)
    scheduled = [
        str(row[0])
        for row in db.query(ScheduledPost.social_connection_id)
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.status.notin_(_DROPPED_SCHEDULE_STATUSES),
        )
        .all()
    ]
    delivered = [str(cid) for cid in load_delivered_connection_ids(db, [post.id]).get(post.id, [])]
    extra = sorted(
        {cid for cid in scheduled + delivered if cid in connections and cid not in ids},
        key=lambda cid: (
            _PLATFORM_ORDER.get(connections[cid].platform, 9),
            (connections[cid].platform_username or "").lower(),
            cid,
        ),
    )
    return [connections[cid] for cid in ids + extra]


def _accounts(db: Session, post: Post) -> list[dict[str, Any]]:
    from app.services.post_plan import effective_delivery_plan
    from app.services.threads_util import get_thread_parts_media

    canonical = get_thread_parts_media(db, post)
    targets = _target_connections(db, post)
    confirmed = _confirmed_snapshots(db, post)
    plans = [
        (conn, confirmed.get(conn.id) or effective_delivery_plan(db, post, conn, canonical=canonical))
        for conn in targets
    ]
    if not plans:
        # A draft with no account yet: its shared copy, as written.
        plans = [(None, [plain_part(text, ids) for text, ids in canonical])]
    media = media_rows(db, post, [mid for _, plan in plans for part in plan for mid in part[1] or []])
    return [account_view(db, conn, plan, media) for conn, plan in plans]


def _confirmed_snapshots(db: Session, post: Post) -> dict:
    """Per account, the snapshot its queued confirmed delivery will send (the
    publisher's rule, ``tasks/publisher/parts.resolve_scheduled_parts``); the
    latest-timed row when an account has several."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.post_plan import plan_from_snapshot

    rows = (
        db.query(ScheduledPost.social_connection_id, ScheduledPost.resolved_parts)
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.status.in_(_QUEUED_SCHEDULE_STATUSES),
            ScheduledPost.parts_confirmed_at.isnot(None),
            ScheduledPost.resolved_parts.isnot(None),
        )
        .order_by(ScheduledPost.scheduled_at.asc())
        .all()
    )
    out: dict = {}
    for connection_id, snapshot in rows:
        plan = plan_from_snapshot(snapshot)
        if plan:
            out[connection_id] = plan
    return out


def plain_part(text, media_ids):
    from app.services.post_plan import PlannedPart

    return PlannedPart(text or "", media_ids)


def media_rows(db: Session, post: Post, media_ids: list) -> dict[str, Any]:
    from app.models.post_media import PostMedia

    if not media_ids:
        return {}
    rows = (
        db.query(PostMedia)
        .filter(
            PostMedia.id.in_(set(media_ids)),
            PostMedia.user_id == post.user_id,
            PostMedia.status == "uploaded",
        )
        .all()
    )
    return {str(row.id): row for row in rows}


def account_view(db: Session, conn, plan, media: dict) -> dict[str, Any]:
    from app.services import post_public_look

    return {
        "platform": conn.platform if conn is not None else None,
        "handle": conn.platform_username if conn is not None else None,
        "display_name": conn.platform_display_name if conn is not None else None,
        "avatar_url": conn.platform_avatar_url if conn is not None else None,
        "verified_type": conn.verified_type if conn is not None else None,
        **post_public_look.of(db, conn, plan, media),
        "parts": [
            {
                "kind": getattr(part, "kind", "thread"),
                "text": part[0] or "",
                "media": [media_view(media[str(mid)]) for mid in part[1] or [] if str(mid) in media],
            }
            for part in plan
        ],
    }


def media_view(row) -> dict[str, Any]:
    return {
        "url": row.public_url,
        "media_type": row.media_type,
        "mime_type": row.mime_type,
        "width": row.width,
        "height": row.height,
        # A video tile shows its length, as the networks do.
        "duration_seconds": row.duration_seconds,
    }


__all__ = [
    "account_view",
    "create_link",
    "live_link",
    "media_rows",
    "media_view",
    "new_token",
    "plain_part",
    "preview_url_for",
    "resolve",
    "revoke_link",
    "share_url",
]
