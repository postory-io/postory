"""``scan_reminder_overdue`` nudges overdue reminder posts — and nothing else.

The task (``app/tasks/reminder_notifications.py``) selects every ``ScheduledPost``
with ``mode='reminder'``, ``status='pending'`` and ``scheduled_at`` in the past
(at any age), upserts one ``scheduled_reminder`` notification per row (fanning it
out to Telegram) and flips the row to ``status='reminded'``.

Two things make that worth pinning row by row: the query is global — it walks
*every* user's rows, not the caller's — and the status flip mutates real user
data. So each test seeds a deliberate spread of near-miss rows (wrong mode, not
yet due, already terminal, too old, another tenant's) and asserts that exactly
one of them moved.

The clock is frozen for arrange AND act: the factories stamp ``created_at`` from
``datetime.now(timezone.utc)`` and the task compares against its own ``now``, so a
row built outside the frozen block lands at real wall-clock time and the
due-ness assertions pass or fail for the wrong reason.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from tests.factories import (
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
)
from tests.support.assertions import count_queries
from tests.support.time import NOW, freeze

OVERDUE = NOW - timedelta(minutes=5)
NOT_YET_DUE = NOW + timedelta(hours=2)
# Long forgotten: there used to be a 14-day lower bound that excluded this row.
ANCIENT = NOW - timedelta(days=30)


@pytest.fixture()
def telegram_calls(monkeypatch):
    """Capture the Telegram fan-out instead of letting it reach the broker.

    ``notifications.upsert`` does a lazy ``from app.tasks.telegram_send import
    enqueue_notification`` inside the function body, so the module attribute is
    the only patchable seam. Never let the real helper run: it calls ``.delay()``.
    """
    calls: list[dict] = []

    def _record(user_id, notif_type, title, body=None, data=None):
        calls.append(
            {
                "user_id": str(user_id),
                "type": notif_type,
                "title": title,
                "body": body,
                "data": data,
            }
        )

    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", _record)
    return calls


def _seed_spread(db: Session, user: User) -> dict[str, ScheduledPost]:
    """One user, five schedule rows. Exactly one of them is eligible."""
    post = make_post(db, user, content="reminder me", status="draft")
    conn = make_threads_connection(db, user)

    def _row(**kw) -> ScheduledPost:
        return make_scheduled_post(db, user, post, conn, **kw)

    return {
        # ELIGIBLE: overdue reminder, still pending.
        "eligible": _row(scheduled_at=OVERDUE, status="pending", mode="reminder"),
        # auto-mode overdue -> the scheduler publishes these, we must not nudge.
        "auto": _row(scheduled_at=OVERDUE, status="pending", mode="auto"),
        # reminder, but not yet due.
        "not_yet_due": _row(scheduled_at=NOT_YET_DUE, status="pending", mode="reminder"),
        # reminder already published.
        "published": _row(scheduled_at=OVERDUE, status="published", mode="reminder"),
        # reminder cancelled.
        "cancelled": _row(scheduled_at=OVERDUE, status="cancelled", mode="reminder"),
    }


def _reminders(db: Session, user: User) -> list[Notification]:
    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == "scheduled_reminder",
        )
        .all()
    )


def _statuses(db: Session, user: User) -> dict:
    """Fresh ``{scheduled_post_id: status}`` for a user, straight from the DB."""
    db.expire_all()
    return {
        row.id: row.status
        for row in db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id)
    }


def test_scan_reminder_overdue_notifies_only_the_overdue_reminder_row(
    db: Session, telegram_calls: list
):
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        rows = _seed_spread(db, user)
        result = scan_reminder_overdue()

    assert result == {"scanned": 1, "created": 1}

    notifications = _reminders(db, user)
    assert len(notifications) == 1
    notification = notifications[0]
    assert notification.data["scheduled_post_id"] == str(rows["eligible"].id)
    assert notification.data["scheduled_at"] == OVERDUE.isoformat()
    # The UTC moment and the zone the English body was worded in, for the
    # viewer's-locale render (front notificationCopy.ts).
    assert notification.data["i18n"] == {
        "key": "scheduled_reminder",
        "params": {"scheduled_at": OVERDUE.isoformat(), "tz": "UTC"},
    }
    assert notification.dedup_key == (
        f"scheduled_post:{rows['eligible'].id}:{OVERDUE.isoformat()}"
    )

    statuses = _statuses(db, user)
    assert statuses[rows["eligible"].id] == "reminded"
    assert statuses[rows["auto"].id] == "pending"
    assert statuses[rows["not_yet_due"].id] == "pending"
    assert statuses[rows["published"].id] == "published"
    assert statuses[rows["cancelled"].id] == "cancelled"

    assert len(telegram_calls) == 1
    assert telegram_calls[0]["user_id"] == str(user.id)
    assert telegram_calls[0]["type"] == "scheduled_reminder"


def test_scan_reminder_overdue_does_not_renotify_on_a_second_run(
    db: Session, telegram_calls: list
):
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        rows = _seed_spread(db, user)
        first = scan_reminder_overdue()
        second = scan_reminder_overdue()

    assert first["created"] == 1
    assert second["created"] == 0
    assert len(_reminders(db, user)) == 1
    assert _statuses(db, user)[rows["eligible"].id] == "reminded"
    assert len(telegram_calls) == 1


def test_scan_reminder_overdue_nudges_a_long_forgotten_reminder(
    db: Session, telegram_calls: list
):
    """Age is no longer a filter.

    There used to be a 14-day lower bound, and a row skipped for longer than that
    (a paused account, one suspended by the plan cap) aged out of the query for
    good: it stayed 'pending', kept counting on the Scheduled badge and the Home
    overdue bulletin, and was never nudged again. The status filter is what stops
    repeats — the row flips to 'reminded' on the first eligible tick.
    """
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        post = make_post(db, user, content="forgotten", status="draft")
        conn = make_threads_connection(db, user)
        ancient = make_scheduled_post(
            db, user, post, conn,
            scheduled_at=ANCIENT, status="pending", mode="reminder",
        )
        first = scan_reminder_overdue()
        second = scan_reminder_overdue()

    assert first == {"scanned": 1, "created": 1}
    assert second == {"scanned": 0, "created": 0}
    assert len(_reminders(db, user)) == 1
    assert _statuses(db, user)[ancient.id] == "reminded"
    assert len(telegram_calls) == 1


def test_scan_reminder_overdue_deep_links_to_the_rows_own_day(
    db: Session, telegram_calls: list
):
    """The bell row, the Telegram button and the Home bulletin all followed a bare
    "/calendar", which opens the remembered view — not the day the reminder is
    on."""
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        post = make_post(db, user, content="nudge me", status="draft")
        conn = make_threads_connection(db, user)
        row = make_scheduled_post(
            db, user, post, conn,
            scheduled_at=OVERDUE, status="pending", mode="reminder",
        )
        scan_reminder_overdue()

    notif = _reminders(db, user)[0]
    expected = f"/calendar?date={row.scheduled_at.strftime('%Y-%m-%d')}"
    assert notif.data["cta"] == expected


def test_scan_reminder_overdue_rolls_back_a_poisoned_row_and_keeps_going(
    db: Session, monkeypatch, telegram_calls: list
):
    """A per-row failure that aborts the DB transaction must be rolled back so
    the rest of the sweep still runs.

    Two eligible reminder rows. The FIRST ``upsert`` call issues a real failing
    statement (``SELECT 1/0``), leaving psycopg2's transaction aborted exactly as an
    overlapping-beat commit deadlock would. With the fix, the task ``db.rollback()``s
    and continues, so the second row still fires. Without it, the second row's first
    statement would raise ``InFailedSqlTransaction`` and be silently dropped —
    ``created`` would be 0 and no notification would exist.

    Which of the two rows is processed first is not deterministic, so the poison keys
    off the call *count*, and the assertions only require that exactly one row fired.
    """
    from sqlalchemy import text

    from app.services import notifications as notif_svc
    from app.tasks import reminder_notifications

    real_upsert = notif_svc.upsert
    calls = {"n": 0}

    def flaky_upsert(session, user_id, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            session.execute(text("SELECT 1/0"))  # aborts this transaction
        return real_upsert(session, user_id, **kwargs)

    monkeypatch.setattr(reminder_notifications.notif_svc, "upsert", flaky_upsert)

    with freeze():
        user = make_user(db)
        post = make_post(db, user, content="reminder me", status="draft")
        conn = make_threads_connection(db, user)
        row_a = make_scheduled_post(
            db, user, post, conn, scheduled_at=OVERDUE, status="pending", mode="reminder"
        )
        row_b = make_scheduled_post(
            db, user, post, conn,
            scheduled_at=OVERDUE - timedelta(minutes=1), status="pending", mode="reminder",
        )
        result = reminder_notifications.scan_reminder_overdue()

    # Both scanned; the poisoned one was discarded, the other still nudged.
    assert calls["n"] == 2
    assert result == {"scanned": 2, "created": 1}
    assert len(_reminders(db, user)) == 1
    assert len(telegram_calls) == 1

    statuses = _statuses(db, user)
    reminded = [rid for rid, st in statuses.items() if st == "reminded"]
    pending = [rid for rid, st in statuses.items() if st == "pending"]
    assert {row_a.id, row_b.id} == set(reminded) | set(pending)
    assert len(reminded) == 1, "the surviving row should have been flipped to 'reminded'"
    assert len(pending) == 1, "the poisoned row must be rolled back, not flipped"


def test_scan_reminder_overdue_does_not_load_the_scheduled_post_graph(
    db: Session, telegram_calls: list
):
    """The sweep reads ``scheduled_posts`` columns only — pin that it stays that way.

    ``ScheduledPost.post`` and ``.social_connection`` are ``lazy="selectin"``, and
    ``Post`` in turn joins its media and selectin-loads its segments. Left
    unsuppressed, every sweep hydrates that whole graph — plus a Fernet decrypt of
    each connection's tokens — for a loop that only ever touches
    ``social_connection_id`` / ``user_id`` / ``scheduled_at`` / ``post_id`` / ``status``.

    ``count_queries`` listens on the connection the test transaction owns, so the
    task's own ``SessionLocal`` is captured too.
    """
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        _seed_spread(db, user)
        with count_queries(db) as q:
            result = scan_reminder_overdue()

    assert result == {"scanned": 1, "created": 1}
    assert q.matching("from posts") == [], q.report()
    assert q.matching("from post_segments") == [], q.report()
    # The connection lookup survives, but projected — no encrypted token columns.
    conn_selects = q.matching("from social_connections")
    assert conn_selects, q.report()
    assert all("access_token" not in s for s in conn_selects), q.report()


def test_scan_reminder_overdue_leaves_another_tenants_ineligible_rows_pending(
    db: Session, second_user: User, telegram_calls: list
):
    """The scan is global — it walks every user's rows. A second tenant whose only
    rows are ineligible must come out of it completely untouched: no notification,
    and neither row flipped to 'reminded'."""
    from app.tasks.reminder_notifications import scan_reminder_overdue

    with freeze():
        user = make_user(db)
        rows = _seed_spread(db, user)

        other_post = make_post(db, second_user, content="theirs", status="draft")
        other_conn = make_threads_connection(db, second_user)
        other_auto = make_scheduled_post(
            db, second_user, other_post, other_conn,
            scheduled_at=OVERDUE, status="pending", mode="auto",
        )
        # A terminal reminder row: ineligible whatever its age (the age bound is
        # gone — a long-forgotten row is nudged now, so it can't be the near miss).
        other_cancelled = make_scheduled_post(
            db, second_user, other_post, other_conn,
            scheduled_at=ANCIENT, status="cancelled", mode="reminder",
        )

        result = scan_reminder_overdue()

    assert result["created"] == 1
    assert len(_reminders(db, user)) == 1
    assert _reminders(db, second_user) == []

    other_statuses = _statuses(db, second_user)
    assert other_statuses[other_auto.id] == "pending"
    assert other_statuses[other_cancelled.id] == "cancelled"
    assert _statuses(db, user)[rows["eligible"].id] == "reminded"

    assert [c["user_id"] for c in telegram_calls] == [str(user.id)]
