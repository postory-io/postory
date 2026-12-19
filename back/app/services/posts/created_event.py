"""The ``post_created`` event — one emitter for every route that creates a draft.

Lived in ``routes/posts.py``; moved here when MCP draft creates (which never
passed through that route) needed the same event, so a deleted MCP draft is no
longer invisible to ``activated_7d``. Callers skip replayed
creates themselves: ``CreatedPost.replayed`` means the event already fired — so
a caller captures right after the create commits, before any later step that can
raise (a reply draft never captured, and a retry replays the key).
One exception: Postory's chat reply drafts (``reply_plan_ops._draft_for`` for an
in-app caller) fire once the offer or click has deleted the drafts its card cannot
send — a system-made, system-deleted draft is no post the user had (
``studio_replies._capture_kept``).

One product analytics event per post: its ``uuid`` is :func:`event_uuid` and its
``timestamp`` the post's ``created_at``, so a re-send (a backfill) is the same
event (the ``services/payment_events`` pattern).
"""

import logging
import uuid

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.analytics import capture as analytics_capture

logger = logging.getLogger(__name__)

#: Fixed namespace of the event uuids; never change it.
_NAMESPACE = uuid.UUID("0c6a3f1e-2b7d-5e49-8a13-9d4f6b2c7e05")


def event_uuid(post_id) -> uuid.UUID:
    """The ``post_created`` event's product analytics uuid for this post."""
    return uuid.uuid5(_NAMESPACE, f"post_created:{post_id}")


def capture_post_created(
    *,
    db: Session,
    user: User,
    post: Post,
    source: str,
    connection: SocialConnection | None,
    media_count: int = 0,
    session_id: str | None = None,
    created_via: str | None = None,
) -> None:
    """Fire ``post_created`` with full context, then record the conversion.

    ``session_shadow`` posts (media holders inside chat sessions) are not
    user-created drafts yet and are excluded. ``created_via`` is sent only when
    given (MCP), so web properties are unchanged.
    """
    if post.status == "session_shadow":
        return
    content = post.content or ""
    properties = {
        "post_id": post.id,
        "source": source,
        "session_id": session_id,
        "char_count": len(content),
        "platform": connection.platform if connection else None,
        "connection_id": connection.id if connection else None,
        "model": post.model,
        "has_topic_tag": bool(post.topic_tag),
        "media_count": media_count,
    }
    if created_via:
        properties["created_via"] = created_via
    analytics_capture(
        distinct_id=user.id,
        event="post_created",
        properties=properties,
        timestamp=post.created_at,
        uuid=event_uuid(post.id),
    )
    from app.services.email_attribution import record_conversion

    if record_conversion(
        db, user_id=user.id, event="post_created", source_event_id=str(post.id)
    ):
        db.commit()


def capture_post_created_safe(**kwargs) -> None:
    """Best-effort twin for paths whose response must never depend on analytics."""
    try:
        capture_post_created(**kwargs)
    except Exception:
        logger.warning("post_created capture failed", exc_info=True)
