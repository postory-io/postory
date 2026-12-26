"""What of a post's deliveries still waits and can be stopped, and stopping it.

One writer for the web's "Stop" rows, the Postory Agent and the comment dialog, over the
two tables' own cancels (``cancel.cancel_publish_task``, ``cancel_scheduled_post``); an AI
app and ``/api/v1`` name the delivery to ``cancel_scheduled``, which runs the same cancels.

What waits (:func:`what_waits`):

* ``part`` — a thread between two of its parts: what is live stays, the rest never goes;
* ``upload`` — an upload the network holds nothing of yet (YouTube before its upload
  session, Snapchat before its send): nothing is posted. Once the network holds
  something of it, a cancel could only be recorded, so none is offered;
* ``comment`` — a comment added to a post that is already out (``added_comment``).
"""

from __future__ import annotations

from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services.publish import added_comment

PART, UPLOAD, COMMENT = "part", "upload", "comment"


def what_waits(row) -> Optional[str]:
    """What a stop of this delivery row ends (module docstring); None when nothing can be."""
    from app.services.publish.async_delivery import transfer_committed, transfer_started
    from app.tasks.publisher import chain

    if added_comment.is_open(row):
        return COMMENT
    if row.status != "publishing" or row.cancel_requested_at is not None:
        return None
    if (row.published_part_count or 0) > 0:
        return PART if chain.is_waiting(row) else None
    return UPLOAD if transfer_started(row) and not transfer_committed(row) else None


def _rows(db: Session, user_id, post_ids: Iterable) -> list:
    """The posts' delivery rows with something that waits, the user's own, oldest first."""
    ids = list(post_ids)
    if not ids:
        return []
    rows = [
        row
        for model in (ScheduledPost, PublishTask)
        for row in db.query(model).filter(
            model.user_id == user_id, model.post_id.in_(ids),
            or_(model.status == "publishing", model.next_part_at.isnot(None)),
        )
        if what_waits(row)
    ]
    return sorted(rows, key=lambda row: (row.created_at, str(row.id)))


def has_waiting(db: Session, user_id, post_id) -> bool:
    """Something of the post can still be stopped."""
    return bool(_rows(db, user_id, [post_id]))


def _faces(db: Session, rows: list) -> list[dict]:
    """Each delivery as its answer names it: its account, what waits, how far it got."""
    from app.services.publish.waiting import next_part

    ids = {row.social_connection_id for row in rows if row.social_connection_id}
    accounts = {c.id: c for c in db.query(SocialConnection).filter(SocialConnection.id.in_(ids))} if ids else {}
    out = []
    for row in rows:
        conn, wait = accounts.get(row.social_connection_id), next_part(row)
        out.append({
            "delivery_id": str(row.id),
            "post_id": str(row.post_id),
            "connection_id": str(conn.id) if conn is not None else None,
            "network": conn.platform if conn is not None else getattr(row, "platform", ""),
            "handle": (conn.platform_username or conn.platform_display_name) if conn is not None else None,
            "username": conn.platform_username if conn is not None else None,
            "display_name": conn.platform_display_name if conn is not None else None,
            "what": what_waits(row),
            "published_parts": int(row.published_part_count or 0),
            "next_part_at": wait.at.isoformat() if wait is not None else None,
        })
    return out


def waiting(db: Session, user, post_id) -> list[dict]:
    """The post's deliveries a stop can end, a comment's apart (its own dialog stops it)."""
    return [face for face in _faces(db, _rows(db, user.id, [post_id])) if face["what"] != COMMENT]


def _stop_one(db: Session, user, row) -> bool:
    """End what waits of one delivery. False: it was being sent, so the stop is only asked for."""
    from app.services.publish.cancel import cancel_publish_task, cancel_scheduled_post, lock_for_cancel
    from app.services.publish.locks import lock_post_delivery

    try:
        if isinstance(row, PublishTask):
            return cancel_publish_task(db, user, row.id)["status"] != "cancel_requested"
        # The post, the delivery lock, the row: every canceller's order.
        lock_post_delivery(db, user.id, row.post_id, row.social_connection_id, require_post=False)
        locked = lock_for_cancel(db, user, row.id)
        if locked is None or what_waits(locked) is None:
            db.rollback()
            return False
        return cancel_scheduled_post(db, user, locked, return_to_draft=True)["status"] != "cancel_requested"
    except (LookupError, ValueError, HTTPException):  # it ended between the read and the lock
        db.rollback()
        return False


def stop(
    db: Session, user, post_ids: Iterable, delivery_ids: Iterable = (), *,
    connection_ids: Optional[Iterable] = None, only: Iterable[str] = (PART, UPLOAD, COMMENT),
) -> dict:
    """What waits of the posts never goes out, on the named deliveries, the named accounts
    or all of them: ``{"stopped": [face], "sending": [face]}``, the latter those already on
    their way. Commits. Only the user's own rows are read."""
    named, kinds = {str(i) for i in delivery_ids}, set(only)
    accounts = None if connection_ids is None else {str(i) for i in connection_ids}
    rows = [
        row for row in _rows(db, user.id, post_ids)
        if what_waits(row) in kinds and (not named or str(row.id) in named)
        and (accounts is None or str(row.social_connection_id) in accounts)
    ]
    out: dict = {"stopped": [], "sending": []}
    for row, face in list(zip(rows, _faces(db, rows))):
        out["stopped" if _stop_one(db, user, row) else "sending"].append(face)
    return out


__all__ = ["COMMENT", "PART", "UPLOAD", "has_waiting", "stop", "waiting", "what_waits"]
