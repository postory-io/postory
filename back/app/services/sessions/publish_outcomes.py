"""The settled outcome of a chat's Publish now receipts, for a read-only view of another user's chat.

A ``publish_status`` card (``graph/schedule_cards.build_cards``) names its deliveries: Publish now
tasks (``task_ids``, the ids ``GET /api/publish-tasks/status`` polls) and, for a queued post published
now, its calendar rows (``scheduled_post_ids``, read one by one at
``GET /api/v1/scheduled-posts/{id}``). Both reads are the caller's own, so a viewer opening another
user's chat (``routes/sessions.get_session_route``, ``foreign_access``) got nothing and the line said
"Publishing" forever. The session's GET, already authorized, answers them instead — only for a
non-owner read, only the ids this session's cards name, and only under the session owner's user id;
the two owner reads stay owner-only.

A Publish now task reads as ``publish.views.tasks_status`` gives it to its owner; a calendar row as the
web's ``rowAsTask`` (``PublishCards.tsx``) words its ``ScheduledPostResponse``. Blocking: call it
through ``run_off_loop``.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional
from uuid import UUID

from app.schemas.publish_tasks import PublishTaskStatus
from app.schemas.session import ChatMessage, SessionPost

logger = logging.getLogger(__name__)

#: Calendar statuses the receipt line reads as did not go out (``rowAsTask``).
_ROW_FAILED = ("failed", "cancelled", "skipped")


def _uuid(value) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def card_delivery_ids(messages: Iterable[ChatMessage]) -> tuple[list[str], list[UUID]]:
    """The Publish now task ids and calendar row ids the chat's ``publish_status`` cards name."""
    tasks: list[str] = []
    rows: list[UUID] = []
    for message in messages:
        for card in message.cards or []:
            if card.kind != "publish_status":
                continue
            tasks += [str(i) for i in card.task_ids or [] if i]
            rows += [r for r in (_uuid(i) for i in card.scheduled_post_ids or []) if r]
    return list(dict.fromkeys(tasks)), list(dict.fromkeys(rows))


def _row_outcome(sp) -> PublishTaskStatus:
    from app.services.scheduled_posts_serialize import _scheduled_post_to_response

    row = _scheduled_post_to_response(sp)
    status = "completed" if row.status == "published" else "failed" if row.status in _ROW_FAILED else "processing"
    failed = status == "failed"
    return PublishTaskStatus(
        task_id=str(row.id),
        status=status,
        platform=row.social_connection_platform or "",
        permalink=row.platform_post_url,
        failure_code=row.failure_code if failed else None,
        media_reason=row.media_reason if failed else None,
        published_part_count=row.published_part_count,
        part_count=len(row.post_parts),
        next_part_at=row.next_part.at if row.next_part else None,
        connection_id=row.social_connection_id,
        platform_username=row.social_connection_username,
        platform_deleted=row.platform_deleted,
    )


def read_publish_outcomes(owner_id, messages: Iterable[ChatMessage], posts: Iterable[SessionPost] = ()) -> list[PublishTaskStatus]:
    """Where each delivery the chat's receipts name, and each Publish now its board ``posts`` started
    from their own cards (``placement.publishes``), stands now, read as its owner (``owner_id``) reads it.

    Never a delivery another user owns, nor one no card of this chat names. A failed read answers
    nothing: the line then shows no false state, never the page's error."""
    from app.database import SessionLocal
    from app.models.scheduled_post import ScheduledPost
    from app.models.user import User
    from app.services.publish.views import tasks_status
    from app.services.scheduled_posts_serialize import prime_platform_deleted

    owner = _uuid(owner_id)
    task_ids, row_ids = card_delivery_ids(messages)
    task_ids = list(dict.fromkeys(task_ids + [p.task_id for post in posts if post.placement for p in post.placement.publishes]))
    if owner is None or not (task_ids or row_ids):
        return []
    db = SessionLocal()
    try:
        user = db.get(User, owner)
        if user is None:
            return []
        out: list[PublishTaskStatus] = []
        if task_ids:
            # The owner's status read also lists their other active publishes: only this chat's count.
            wanted = set(task_ids)
            out += [t for t in tasks_status(db, user, task_ids=",".join(task_ids)).tasks if t.task_id in wanted]
        if row_ids:
            rows = db.query(ScheduledPost).filter(
                ScheduledPost.user_id == owner, ScheduledPost.id.in_(row_ids),
            ).all()
            prime_platform_deleted(db, rows)
            out += [_row_outcome(sp) for sp in rows]
        return out
    except Exception:  # noqa: BLE001 — a read for a read-only view; the page stands without it
        logger.exception("[STUDIO] read-only publish outcomes read failed")
        db.rollback()
        return []
    finally:
        db.close()


__all__ = ["card_delivery_ids", "read_publish_outcomes"]
