"""Celery scan that creates ``scheduled_reminder`` notifications for overdue
reminder-mode scheduled posts.

A scheduled post in ``mode='reminder'`` is never auto-published — it stays
``status='pending'`` until the user publishes it on demand. Once it passes its
``scheduled_at`` nothing nudged the user. This beat task closes that gap: it
finds reminder posts that are now overdue, upserts one in-app notification per
post (which the notifications service also mirrors to Telegram), and flips the
row to ``status='reminded'`` — still active/user-actionable, but it now reads
as "Reminded" and drops out of the Scheduled-tab badge count.

Idempotency: the dedup_key embeds ``scheduled_at`` so a post is nudged once
while it stays at a given time, and re-arms a fresh nudge if the user
reschedules it. Age is not a filter — a row held back for months (paused or
cap-suspended account) is nudged on the first tick it becomes eligible. The
service-layer ``upsert`` relies on the ``(user_id, type, dedup_key)``
partial-unique index, so re-running the scan never duplicates a row or clobbers
``read_at``.

TZ: scheduled posts store ``scheduled_at`` as UTC. The notification body shows
the time in the user's persisted calendar timezone (``User.calendar_preferences.tz``,
the same value the calendar UI uses) so it reads naturally; users who never
loaded the calendar fall back to UTC.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from celery import shared_task
from sqlalchemy.orm import Session, lazyload, load_only

from app.database import SessionLocal
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import notifications as notif_svc
from app.services import plan_limits
from app.services.access import is_read_only
from app.services.networks.registry import shareable_handle


logger = logging.getLogger(__name__)


FALLBACK_TZ = "UTC"


def _user_tz(user: User | None) -> str:
    if user is None:
        return FALLBACK_TZ
    prefs = user.calendar_preferences or {}
    tz = prefs.get("tz") if isinstance(prefs, dict) else None
    return tz or FALLBACK_TZ


def _local(scheduled_at: datetime, tz_name: str) -> datetime:
    try:
        return scheduled_at.astimezone(ZoneInfo(tz_name))
    except Exception:
        return scheduled_at.astimezone(timezone.utc)


def _format_when(scheduled_at: datetime, tz_name: str) -> str:
    """Human time like "May 16 at 09:00" in the user's timezone."""
    return _local(scheduled_at, tz_name).strftime("%b %-d at %H:%M")


def reminder_cta(scheduled_at: datetime, tz_name: str) -> str:
    """Deep link to the calendar day the reminder is actually on.

    The bell row, the Telegram button and the Home bulletin all used to open a
    bare ``/calendar``, which restores the user's remembered view — so a reminder
    that went overdue on an earlier day was simply not on screen and they had to
    page back with no hint where to. The calendar already accepts ``?date=``.
    """
    return f"/calendar?date={_local(scheduled_at, tz_name).strftime('%Y-%m-%d')}"


@shared_task(
    name="app.tasks.reminder_notifications.scan_reminder_overdue",
    ignore_result=True,
)
def scan_reminder_overdue() -> dict:
    """Create notifications for reminder posts that are now overdue."""
    db = SessionLocal()
    created = 0
    scanned = 0
    try:
        now = datetime.now(timezone.utc)
        posts = (
            db.query(ScheduledPost)
            # The scan reads columns only — never sp.post / sp.social_connection —
            # so suppress the model's eager loaders (post is lazy="selectin" and
            # drags in media + segments) instead of loading a graph per sweep.
            .options(
                lazyload(ScheduledPost.post),
                lazyload(ScheduledPost.social_connection),
            )
            .filter(
                ScheduledPost.mode == "reminder",
                ScheduledPost.status == "pending",
                ScheduledPost.scheduled_at < now,
                # No lower bound on age. There used to be a 14-day one, and rows
                # skipped for longer than that (a paused account, a cap-suspended
                # one) aged out of the query for good: they stayed 'pending',
                # kept counting on the Scheduled badge and the Home overdue
                # bulletin, and were never nudged again. The status filter above
                # is what stops repeats — every nudged row flips to 'reminded'.
            )
            .all()
        )

        # Bulk-load connections + users once so the Telegram "@handle (Platform)"
        # line and the local-time body render without per-post round-trips.
        conn_ids = {p.social_connection_id for p in posts if p.social_connection_id}
        conn_map: dict = {}
        if conn_ids:
            rows = (
                db.query(SocialConnection)
                .options(
                    load_only(
                        SocialConnection.platform,
                        SocialConnection.platform_username,
                        SocialConnection.is_plan_paused,
                    )
                )
                .filter(SocialConnection.id.in_(conn_ids))
                .all()
            )
            conn_map = {r.id: r for r in rows}

        user_ids = {p.user_id for p in posts}
        user_map: dict = {}
        if user_ids:
            rows = db.query(User).filter(User.id.in_(user_ids)).all()
            user_map = {r.id: r for r in rows}

        # Per-user cache of plan-cap-suspended connection ids (computed on demand).
        suspended_by_user: dict = {}

        for post in posts:
            scanned += 1
            try:
                conn = conn_map.get(post.social_connection_id)
                # Don't nudge for accounts whose plan is paused — the user has
                # explicitly silenced this account in the calendar.
                if conn is not None and getattr(conn, "is_plan_paused", False):
                    continue
                # Nor for accounts suspended by the plan cap — they can't publish.
                post_user = user_map.get(post.user_id)
                # Nor for read-only (lapsed) accounts: "publish it now" is an
                # action they cannot take, so the nudge is pure noise.
                if post_user is not None and is_read_only(post_user, now):
                    continue
                if conn is not None and post_user is not None:
                    susp = suspended_by_user.get(post.user_id)
                    if susp is None:
                        susp = plan_limits.suspended_connection_ids(db, post_user)
                        suspended_by_user[post.user_id] = susp
                    if post.social_connection_id in susp:
                        continue
                tz_name = _user_tz(user_map.get(post.user_id))
                when = _format_when(post.scheduled_at, tz_name)

                dedup_key = (
                    f"scheduled_post:{post.id}:{post.scheduled_at.isoformat()}"
                )
                title = "Time to post your reminder"
                body = f"Scheduled for {when} — publish it now"
                data = {
                    "scheduled_post_id": str(post.id),
                    "post_id": str(post.post_id),
                    "social_connection_id": (
                        str(post.social_connection_id)
                        if post.social_connection_id
                        else None
                    ),
                    "social_connection_platform": (
                        conn.platform if conn is not None else None
                    ),
                    "social_connection_username": (
                        shareable_handle(conn.platform, conn.platform_username)
                        if conn is not None else None
                    ),
                    "scheduled_at": post.scheduled_at.isoformat(),
                    # telegram_send._cta_path and NotificationItem both prefer a
                    # stored cta over the per-type default.
                    "cta": reminder_cta(post.scheduled_at, tz_name),
                    "i18n": notif_svc.i18n(
                        "scheduled_reminder",
                        scheduled_at=post.scheduled_at.isoformat(),
                        tz=tz_name,
                    ),
                }
                inserted = notif_svc.upsert(
                    db,
                    post.user_id,
                    type="scheduled_reminder",
                    dedup_key=dedup_key,
                    title=title,
                    body=body,
                    data=data,
                )
                if inserted is not None:
                    created += 1
                # Flip the row to 'reminded': it stops counting in the Scheduled
                # badge and reads as "Reminded". Unconditional (even on the dedup
                # path) so a row notified on a prior run but not yet flipped
                # self-heals. upsert() already committed the notification; commit
                # the status change too. The query only selects status='pending',
                # so a flipped row is never re-scanned.
                post.status = "reminded"
                db.commit()
            except Exception:
                # Discard the aborted transaction before moving on. A failed commit()
                # (deadlock / overlapping beat tick) leaves psycopg2's transaction in
                # an aborted state; without this rollback every later row in the same
                # sweep raises InFailedSqlTransaction on its first statement and one
                # transient fault silently drops the whole remaining batch. The
                # rollback also discards the uncommitted status flip, so no post is
                # marked 'reminded' without a notification.
                db.rollback()
                logger.error(
                    "reminder_notifications.scan_reminder_overdue: failed for "
                    "scheduled_post %s",
                    post.id,
                    exc_info=True,
                )
                continue
    finally:
        db.close()

    logger.info(
        "reminder_notifications.scan_reminder_overdue: scanned=%d created=%d",
        scanned,
        created,
    )
    return {"scanned": scanned, "created": created}
