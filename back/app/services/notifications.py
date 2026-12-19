"""Notification service — pure logic, no FastAPI deps.

The service is the single write path for notifications. Background scans
(Celery) and any future trigger sites all go through ``upsert`` so the
``(user_id, type, dedup_key)`` partial-unique index can keep them idempotent.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.notification import Notification


def i18n(key: str, **params: Any) -> dict[str, Any]:
    """The structured copy a row's ``title``/``body`` were formatted from.

    Stored as ``data["i18n"]`` so the bell and /notifications render the row in
    the viewer's locale: the front maps ``key`` to its en/uk messages
    (``front/src/components/notifications/notificationCopy.ts``) and fills them
    from ``params``. The English ``title``/``body`` stay on the row for Telegram,
    English-only views and rows the front has no messages for. ``params`` hold facts
    (numbers, handles, codes, ISO dates), never English prose — except text that
    is the user's own or already in their language (a task label, a summary).
    """
    return {"key": key, "params": params}


def _base_query(db: Session, user_id: UUID):
    return db.query(Notification).filter(Notification.user_id == user_id)


def list_for_user(
    db: Session,
    user_id: UUID,
    *,
    page: int = 1,
    page_size: int = 20,
    unread_only: bool = False,
) -> tuple[list[Notification], int, int]:
    """Return ``(items, total, unread_count)`` for the given user."""
    page = max(1, page)
    page_size = max(1, min(100, page_size))

    q = _base_query(db, user_id)
    if unread_only:
        q = q.filter(Notification.read_at.is_(None))

    total = q.count()
    items = (
        q.order_by(Notification.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    unread_count = count_unread(db, user_id)
    return items, total, unread_count


def list_recent(
    db: Session, user_id: UUID, *, limit: int = 5
) -> list[Notification]:
    """Latest N notifications regardless of read state — used by the bell popup."""
    return (
        _base_query(db, user_id)
        .order_by(Notification.created_at.desc())
        .limit(limit)
        .all()
    )


def count_unread(db: Session, user_id: UUID) -> int:
    return (
        db.query(func.count(Notification.id))
        .filter(Notification.user_id == user_id, Notification.read_at.is_(None))
        .scalar()
        or 0
    )


def mark_read(
    db: Session, user_id: UUID, ids: Optional[Iterable[UUID]] = None
) -> int:
    """Mark notifications as read. ``ids=None`` ⇒ all unread for the user."""
    q = _base_query(db, user_id).filter(Notification.read_at.is_(None))
    if ids is not None:
        ids = list(ids)
        if not ids:
            return 0
        q = q.filter(Notification.id.in_(ids))
    now = datetime.now(timezone.utc)
    updated = q.update({Notification.read_at: now}, synchronize_session=False)
    db.commit()
    return int(updated)


def mark_unread(db: Session, user_id: UUID, ids: Iterable[UUID]) -> int:
    ids = list(ids)
    if not ids:
        return 0
    updated = (
        _base_query(db, user_id)
        .filter(Notification.id.in_(ids))
        .update({Notification.read_at: None}, synchronize_session=False)
    )
    db.commit()
    return int(updated)


def delete(
    db: Session, user_id: UUID, ids: Optional[Iterable[UUID]] = None
) -> int:
    """Delete notifications. ``ids=None`` ⇒ all for the user."""
    q = _base_query(db, user_id)
    if ids is not None:
        ids = list(ids)
        if not ids:
            return 0
        q = q.filter(Notification.id.in_(ids))
    deleted = q.delete(synchronize_session=False)
    db.commit()
    return int(deleted)


def clear_notification(
    db: Session, user_id: UUID, *, type: str, dedup_key: str
) -> int:
    """Delete the rows matching ``(user_id, type, dedup_key)``. Returns the count.

    Re-arms ``upsert``'s dedup for that key. ``upsert`` is
    ``ON CONFLICT DO NOTHING``, so a schedule row that failed once and was then
    retried / rescheduled / published-now stayed permanently silent: every later
    terminal failure hit the surviving row and produced no bell entry, no
    Telegram message and no email. Every path that re-arms a delivery clears its
    alert first, so the next failure is announced again.

    Does NOT commit — the caller does, so the clear lands in the same
    transaction as the re-arm and can't leave the alert deleted for a re-arm that
    was rolled back.
    """
    deleted = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.type == type,
            Notification.dedup_key == dedup_key,
        )
        .delete(synchronize_session=False)
    )
    return int(deleted)


def upsert(
    db: Session,
    user_id: UUID,
    *,
    type: str,
    dedup_key: Optional[str],
    title: str,
    body: Optional[str] = None,
    data: Optional[dict[str, Any]] = None,
) -> Optional[Notification]:
    """Insert a notification or no-op if one with the same dedup_key exists.

    Uses Postgres ``ON CONFLICT (user_id, type, dedup_key) DO NOTHING`` so
    re-running a scan never resets ``read_at`` on an already-delivered row.
    Returns the inserted row, or ``None`` when the conflict path was taken.
    """
    stmt = (
        pg_insert(Notification)
        .values(
            user_id=user_id,
            type=type,
            title=title,
            body=body,
            data=data,
            dedup_key=dedup_key,
        )
        .on_conflict_do_nothing(
            index_elements=[
                Notification.user_id,
                Notification.type,
                Notification.dedup_key,
            ],
            index_where=Notification.dedup_key.isnot(None),
        )
        .returning(Notification.id)
    )
    inserted_id = db.execute(stmt).scalar_one_or_none()
    db.commit()
    if inserted_id is None:
        return None

    # Fan out to Telegram via Celery. Best-effort: a broker hiccup must never
    # break the in-app notification we just committed.
    try:
        from app.tasks.telegram_send import enqueue_notification

        enqueue_notification(str(user_id), type, title, body, data)
    except Exception:
        import logging

        logging.getLogger(__name__).error(
            "Failed to enqueue Telegram notification (user=%s type=%s)",
            user_id,
            type,
            exc_info=True,
        )

    return db.get(Notification, inserted_id)
