"""The durable status of one delivery — never Redis.

``GET /publish-tasks/status`` reads ``publish:result:{task_id}`` because it
serves a composer that polls every second and wants the permalink the moment it
exists. That payload has a five-minute TTL, which makes it useless to an agent:
the whole point of ``get_publish_status`` is that a model can come back tomorrow
and still be told what happened. So this reads the rows, and only the rows.

Both kinds answer through one shape because an agent holds one id and does not
care which table it came from: ``publish_draft`` hands back a ``PublishTask`` id
and ``schedule_draft`` a ``ScheduledPost`` id, and ``kind`` says which.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session, lazyload, load_only

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.publish import added_comment
from app.services.publish.error_summary import public_delivery_error


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _archive_recorded(db: Session, connection_id, tweet_ids: list[str]) -> bool:
    """Whether part 1 is in the account's archive yet.

    ``x_data/writeback`` is insert-only and never raises, so "we published" and
    "the archive knows" are genuinely two different facts — an agent that just
    published and then searched its own posts needs to be able to tell them
    apart instead of concluding the search is broken.
    """
    if not connection_id or not tweet_ids:
        return False
    from app.models.x_import import XImportedPost

    return (
        db.query(XImportedPost.id)
        .filter(
            XImportedPost.social_connection_id == connection_id,
            XImportedPost.platform_post_id == str(tweet_ids[0]),
        )
        .first()
        is not None
    )


def _connection(db: Session, connection_id) -> Optional[SocialConnection]:
    if not connection_id:
        return None
    return (
        db.query(SocialConnection)
        # Five columns, not the row: ``last_posts`` / ``last_replies`` carry the
        # account's post/reply JSON (~1 MB on an active account) and this read is
        # the tool an agent polls. These are every attribute anything downstream
        # touches — ``platform_username`` here, ``platform`` / ``token_status``
        # / ``auth_version`` in ``connection_needs_reconnect``. Nothing on this
        # path writes or commits, so a deferred column is never faulted back in.
        .options(
            load_only(
                SocialConnection.id,
                SocialConnection.platform,
                SocialConnection.platform_username,
                SocialConnection.token_status,
                SocialConnection.auth_version,
            )
        )
        .filter(SocialConnection.id == connection_id)
        .first()
    )


def _reuse_connection(db: Session, connection_id, supplied) -> Optional[SocialConnection]:
    """The caller's connection when it is the row's, otherwise a fresh read."""
    if supplied is not None and connection_id and supplied.id == connection_id:
        return supplied
    return _connection(db, connection_id)


def _mark_waiting(body: dict, row) -> dict:
    """A chain waiting between parts (``publishing`` with a part cursor,
    ``tasks/publisher/chain.py``) answers ``waiting``, when its next part goes
    out and about when each remaining one follows — not ``publishing``, which
    reads as "a worker is sending it now" for what may be hours of waiting.

    Only once a part is out: an async upload (YouTube, TikTok) parks on the same
    cursor while the network processes it, and nothing is live yet — that stays
    ``publishing`` (the web's progress says the same, ``views.py``)."""
    live = added_comment.is_open(row)  # a comment added to a post that went out: it stays published
    if (row.status != "publishing" and not live) or row.next_part_at is None or not row.published_part_count:
        return body
    from app.services.post_plan import remaining_schedule

    next_at = row.next_part_at if row.next_part_at.tzinfo else row.next_part_at.replace(tzinfo=timezone.utc)
    if not live:
        body["status"] = "waiting"
    body["next_part_at"] = _iso(next_at)
    body["remaining_parts"] = remaining_schedule(
        row.resolved_parts, int(row.published_part_count or 0), next_at
    )
    return body


def _add_note(body: dict, row) -> dict:
    """``delivery_note`` on a delivery that went out with one (``async_delivery.note``)."""
    from app.services.publish import async_delivery

    note = async_delivery.note(row) if row.status in ("success", "published") else None
    return {**body, "delivery_note": note} if note else body


def delivery_status(
    db: Session,
    user: User,
    task_id: UUID,
    *,
    row=None,
    conn: Optional[SocialConnection] = None,
) -> Optional[dict]:
    """One delivery's durable state, or ``None`` when the id is not the user's.

    ``PublishTask`` first, then ``ScheduledPost``: the ids are UUIDs from
    different tables and a collision is not a thing, so the order is only about
    which lookup is more likely.

    ``row`` and ``conn`` are for a caller that has ALREADY loaded and authorised
    both — ``mcp/delivery_ops.run_get_status`` reads the row to scope it and the
    connection to check it is in scope — so the same two SELECTs do not run
    twice. ``row`` is a ``PublishTask`` or a ``ScheduledPost``; which table it
    came from is which ``kind`` this is. A ``conn`` that does not belong to the
    row is ignored rather than trusted.
    """
    from app.services.delivery_rearm import connection_needs_reconnect
    # Lazy: importing the `x_data` package runs its whole `__init__`.
    from app.services.x_data.classify import ARCHIVE_PLATFORMS

    task = row if isinstance(row, PublishTask) else None
    sp = row if isinstance(row, ScheduledPost) else None
    if row is None:
        task = (
            db.query(PublishTask)
            .filter(PublishTask.id == task_id, PublishTask.user_id == user.id)
            .first()
        )
    if task is not None:
        row = task
        ids = [str(value) for value in (row.platform_post_ids or [])]
        conn = _reuse_connection(db, row.social_connection_id, conn)
        body = {
            "kind": "publish",
            "id": str(row.id),
            "platform": row.platform,
            "post_id": str(row.post_id),
            "connection_id": (
                str(row.social_connection_id) if row.social_connection_id else None
            ),
            "handle": conn.platform_username if conn else None,
            "status": row.status,
            "permalink": row.platform_post_url,
            "platform_post_ids": ids,
            "published_part_count": row.published_part_count or 0,
            "part_count": len(list(row.resolved_parts or [])) or None,
            "last_error": public_delivery_error(
                row.failure_code, row.last_error, row.status, row.media_reason, comment=added_comment.failed(row),
            ),
            "failure_code": row.failure_code,
            "media_reason": row.media_reason,
            "needs_reconnect": connection_needs_reconnect(conn),
            "created_at": _iso(row.created_at),
            "started_at": _iso(row.attempt_started_at),
            "completed_at": _iso(row.completed_at),
            "created_via": row.created_via,
        }
        # X, Threads and Bluesky keep an archive (`classify.ARCHIVE_PLATFORMS`).
        if row.platform in ARCHIVE_PLATFORMS:
            body["archive"] = {"recorded": _archive_recorded(db, row.social_connection_id, ids)}
        return _mark_waiting(_add_note(body, row), row)

    if row is None:
        sp = (
            db.query(ScheduledPost)
            # The row's ``social_connection`` is ``selectin`` for the calendar,
            # which makes a second query on a relationship this shape never
            # reads — the connection it reports comes from ``_connection``.
            .options(lazyload(ScheduledPost.social_connection))
            .filter(ScheduledPost.id == task_id, ScheduledPost.user_id == user.id)
            .first()
        )
    if sp is None:
        return None
    ids = [str(value) for value in (sp.platform_post_ids or [])]
    conn = _reuse_connection(db, sp.social_connection_id, conn)
    platform = conn.platform if conn else None
    body = {
        "kind": "schedule",
        "id": str(sp.id),
        "platform": platform,
        "post_id": str(sp.post_id),
        "connection_id": str(sp.social_connection_id),
        "handle": conn.platform_username if conn else None,
        "status": sp.status,
        "mode": sp.mode,
        "scheduled_at": _iso(sp.scheduled_at),
        "permalink": sp.platform_post_url,
        "platform_post_ids": ids,
        "published_part_count": sp.published_part_count or 0,
        "part_count": len(list(sp.resolved_parts or [])) or None,
        "last_error": public_delivery_error(
            sp.failure_code, sp.last_error, sp.status, sp.media_reason, comment=added_comment.failed(sp),
        ),
        "failure_code": sp.failure_code,
        "media_reason": sp.media_reason,
        "needs_reconnect": connection_needs_reconnect(conn),
        "created_at": _iso(sp.created_at),
        "published_at": _iso(sp.published_at),
        "created_via": sp.created_via,
    }
    if platform in ARCHIVE_PLATFORMS:
        body["archive"] = {"recorded": _archive_recorded(db, sp.social_connection_id, ids)}
    return _mark_waiting(_add_note(body, sp), sp)
