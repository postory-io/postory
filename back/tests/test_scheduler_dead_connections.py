"""The scheduler stops firing posts at accounts it already knows are dead.

``check_due_posts``' claim SQL never read ``social_connections.token_status``, so
a connection whose token died days before ``scheduled_at`` still had every queued
row claimed at its own time. Each one hit the connector's 401/403 gate, failed as
an auth error and produced its own bell row plus Telegram/email: five queued
posts on a revoked account meant one reconnect alert and then five separate
failure alerts spread over five days.

Second half: a cancel the user asked for while the row sat in the retry window
must not be lost when the worker dies and the stuck-post recovery re-dispatches.

Runs the real task against the test transaction (asking for ``db`` is what binds
every application-opened ``SessionLocal`` to it), with the clock unfrozen: the
claim predicate is evaluated by Postgres, so due-ness is an explicit offset from
real wall-clock time.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.tasks import scheduler as scheduler_mod
from tests.factories import (
    make_connection,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)

PAST_DUE = datetime.now(timezone.utc) - timedelta(minutes=5)


class _FakeLock:
    def acquire(self, blocking=False):
        return True

    def release(self):
        return None


class _FakeRedis:
    def lock(self, *args, **kwargs):
        return _FakeLock()


@pytest.fixture()
def dispatched(monkeypatch) -> list[str]:
    from app.config import settings
    from app.tasks import publisher as publisher_mod

    calls: list[str] = []
    monkeypatch.setattr(settings, "publisher_enabled", True, raising=False)
    monkeypatch.setattr(scheduler_mod, "get_redis", lambda: _FakeRedis())
    monkeypatch.setattr(publisher_mod.publish_scheduled_post, "delay", calls.append)
    return calls


@pytest.fixture()
def channels(monkeypatch) -> dict:
    sent: dict = {"telegram": [], "email": []}
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *a, **kw: sent["telegram"].append(a),
    )
    monkeypatch.setattr(
        "app.services.publish_failure_alert._deliver_email",
        lambda *a, **kw: sent["email"].append(a) or True,
    )
    return sent


def _mine(dispatched: list[str], *seeded: uuid.UUID) -> list[str]:
    wanted = {str(sp_id) for sp_id in seeded}
    return [sp_id for sp_id in dispatched if sp_id in wanted]


def _row(db: Session, sp_id) -> ScheduledPost:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).one()


def _due_row(db: Session, user, *, connection=None, **kw) -> ScheduledPost:
    connection = connection or make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    kw.setdefault("scheduled_at", PAST_DUE)
    return make_scheduled_post(db, user, post, connection, **kw)


def _dead_alerts(db: Session, user) -> list[Notification]:
    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == "post_failed",
            Notification.dedup_key.like("connection_dead_deliveries:%"),
        )
        .all()
    )


def _stall(db: Session, sp_id) -> None:
    db.query(ScheduledPost).filter(ScheduledPost.id == sp_id).update(
        {"updated_at": text("now() - interval '15 minutes'")}, synchronize_session=False
    )
    db.flush()


# ─── dead connections are failed once, not fired N times ──────────────────────


@pytest.mark.parametrize("dead_status", ["expired", "revoked", "refresh_failed"])
def test_due_rows_on_a_dead_connection_are_failed_before_the_claim(
    db: Session, user, dispatched, channels, dead_status
):
    conn = make_threads_connection(db, user, token_status=dead_status)
    first = _due_row(db, user, connection=conn, status="pending", mode="auto")
    second = _due_row(db, user, connection=conn, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, first.id, second.id) == []
    assert _row(db, first.id).status == "failed"
    assert _row(db, second.id).status == "failed"
    assert f"@{conn.platform_username}" in _row(db, first.id).last_error


def test_a_youtube_channels_due_post_names_no_handle(db: Session, user, dispatched, channels):
    """The stored reason outlives a rename (privacy §14k)."""
    conn = make_connection(db, user, platform="youtube", platform_username="old_handle",
                           platform_display_name="Old Title", token_status="expired")
    due = _due_row(db, user, connection=conn, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _row(db, due.id).last_error == "Reconnect your YouTube channel to publish."


def test_two_due_rows_produce_one_alert_for_the_account(
    db: Session, user, dispatched, channels
):
    conn = make_threads_connection(db, user, token_status="expired")
    _due_row(db, user, connection=conn, status="pending", mode="auto")
    _due_row(db, user, connection=conn, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    rows = _dead_alerts(db, user)
    assert len(rows) == 1
    assert rows[0].title == f"@{conn.platform_username} needs reconnecting"
    assert rows[0].body == "2 scheduled post(s) can't publish until you reconnect."
    assert rows[0].data["cta"] == "/accounts"
    assert len(channels["telegram"]) == 1


def test_a_second_sweep_on_the_same_day_does_not_re_alert(
    db: Session, user, dispatched, channels
):
    conn = make_threads_connection(db, user, token_status="expired")
    _due_row(db, user, connection=conn, status="pending", mode="auto")
    scheduler_mod.check_due_posts()
    _due_row(db, user, connection=conn, status="pending", mode="auto")
    scheduler_mod.check_due_posts()

    assert len(_dead_alerts(db, user)) == 1


def test_healthy_connection_rows_are_untouched(db: Session, user, dispatched, channels):
    healthy = _due_row(db, user, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, healthy.id) == [str(healthy.id)]
    assert _row(db, healthy.id).status == "publishing"
    assert _dead_alerts(db, user) == []


def test_future_row_on_a_dead_connection_stays_pending(
    db: Session, user, dispatched, channels
):
    """Reconnecting before ``scheduled_at`` must still publish it normally."""
    conn = make_threads_connection(db, user, token_status="expired")
    future = _due_row(
        db, user, connection=conn, status="pending", mode="auto",
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
    )

    scheduler_mod.check_due_posts()

    assert _row(db, future.id).status == "pending"
    assert _dead_alerts(db, user) == []


def test_reminder_row_on_a_dead_connection_stays_pending(
    db: Session, user, dispatched, channels
):
    """Reminder mode is never auto-published, so there is nothing to fail."""
    conn = make_threads_connection(db, user, token_status="expired")
    row = _due_row(db, user, connection=conn, status="pending", mode="reminder")

    scheduler_mod.check_due_posts()

    assert _row(db, row.id).status == "pending"


def test_paused_plan_row_is_held_not_failed(db: Session, user, dispatched, channels):
    """A pause is resumed deliberately; it must not become a terminal failure."""
    conn = make_threads_connection(
        db, user, token_status="expired", is_plan_paused=True
    )
    row = _due_row(db, user, connection=conn, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _row(db, row.id).status == "pending"
    assert _dead_alerts(db, user) == []


def test_legacy_oauth1_x_connection_counts_as_dead(
    db: Session, user, dispatched, channels
):
    """The X publish path answers 409 before touching X, so the row can only fail."""
    conn = make_x_connection(db, user, auth_version="oauth1", token_status="valid")
    row = _due_row(db, user, connection=conn, status="pending", mode="auto")

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, row.id) == []
    assert _row(db, row.id).status == "failed"


# ─── a cancel is not lost by stuck-post recovery ──────────────────────────────


def test_stuck_row_with_a_cancel_request_is_cancelled_not_re_dispatched(
    db: Session, user, dispatched, channels
):
    row = _due_row(
        db, user, status="publishing", mode="auto",
        cancel_requested_at=datetime.now(timezone.utc) - timedelta(minutes=12),
        published_part_count=0,
    )
    _stall(db, row.id)

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, row.id) == []
    assert _row(db, row.id).status == "cancelled"


def test_stuck_partially_published_row_still_resumes_despite_a_cancel(
    db: Session, user, dispatched, channels
):
    """Part 1 is live on the platform and cannot be un-published — finishing the
    chain is the only coherent outcome, so the cancel stays best-effort."""
    conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(
        db, user, post, conn,
        scheduled_at=PAST_DUE,
        status="publishing",
        mode="auto",
        cancel_requested_at=datetime.now(timezone.utc) - timedelta(minutes=12),
        published_part_count=1,
        platform_post_ids=["live-1"],
        platform_post_id="live-1",
        resolved_parts=[
            {"text": "one", "media_ids": []},
            {"text": "two", "media_ids": []},
        ],
    )
    _stall(db, row.id)

    scheduler_mod.check_due_posts()

    # Recovered to 'pending' and re-claimed in the same tick, so the publisher
    # resumes the chain (and logs the honoured-too-late cancel).
    assert _mine(dispatched, row.id) == [str(row.id)]
    assert _row(db, row.id).status == "publishing"


def test_cancelling_a_stuck_row_reconciles_its_parent_post(
    db: Session, user, dispatched, channels
):
    """The cancelled row was the post's last active delivery, and a sibling had
    already published — so the post has to land in Archive. Without the
    reconcile it stayed 'scheduled' with nothing live: counted by the Scheduled
    badge, missing from Archive, until something else tripped the self-heal.
    """
    from app.models.post import Post

    conn = make_threads_connection(db, user)
    sibling_conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, sibling_conn,
        scheduled_at=PAST_DUE - timedelta(hours=1),
        status="published",
        published_at=PAST_DUE - timedelta(hours=1),
        platform_post_id="live-sibling",
    )
    row = make_scheduled_post(
        db, user, post, conn,
        scheduled_at=PAST_DUE,
        status="publishing",
        mode="auto",
        cancel_requested_at=datetime.now(timezone.utc) - timedelta(minutes=12),
        published_part_count=0,
    )
    _stall(db, row.id)

    scheduler_mod.check_due_posts()

    assert _mine(dispatched, row.id) == []
    assert _row(db, row.id).status == "cancelled"
    db.expire_all()
    assert db.query(Post).filter(Post.id == post.id).one().status == "archived"
