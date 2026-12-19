"""Putting a delivery back in the queue, and refusing to pretend it worked.

Every route that revives a schedule row used to change that row and nothing
else, so three things stayed wrong: the parent post was still archived (the
Scheduled tab did not list it), the row's ``post_failed`` notification survived
and silenced every later failure of it (``notifications.upsert`` is ON CONFLICT
DO NOTHING), and "Publish now" ran no publish preflight at all — it answered 200
and the worker failed the delivery minutes later.

Covers A1-1 (re-arm un-archives the post), A1-2 (publish-now gates, and status
before the gates), A1-3 (cancel inside the retry window really cancels) and
A1-11 (POST /re-arm after a reconnect).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.models.user import User

from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
)
from tests.factories.credits import grant_channels


@pytest.fixture()
def funded_user(db: Session) -> User:
    """Not an admin: ``enforcement_active`` short-circuits for admins, which
    would make every credit gate in this file a silent no-op.

    Free includes one account, so the extra bought slots keep a second
    connection out of the plan-cap suspension that would 429 before the gate
    under test.
    """
    from decimal import Decimal


    user = make_user(db, name="Re-arm Test")
    make_credit_purchase(db, user, credits=100)
    for _ in range(2):
        grant_channels(db, user)
    db.flush()
    return user


def _alert(db: Session, user: User, sp: ScheduledPost) -> Notification:
    """The bell row publisher.notify_scheduled_failure writes for this row."""
    row = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        type="post_failed",
        title="Your post to @h (Threads) didn't publish",
        body="The platform rejected the post.",
        dedup_key=f"scheduled_post:{sp.id}",
        data={"post_id": str(sp.post_id)},
    )
    db.add(row)
    db.flush()
    return row


def _alerts(db: Session, user: User, sp: ScheduledPost) -> int:
    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == "post_failed",
            Notification.dedup_key == f"scheduled_post:{sp.id}",
        )
        .count()
    )


# ─── A1-1: re-arming a row un-archives its post ──────────────────────────────


def test_rescheduling_a_failed_row_puts_the_post_back_in_scheduled(
    client, db: Session, funded_user: User
):
    """The post was archived when the delivery settled. Re-timing the row makes
    it live again, so the post has to return to the Scheduled tab — otherwise
    the delivery exists and no list shows it."""
    conn = make_threads_connection(db, funded_user)
    post = make_post(db, funded_user, status="archived", content="fix me")
    sp = make_scheduled_post(
        db,
        funded_user,
        post,
        conn,
        status="failed",
        scheduled_at=datetime.now(timezone.utc) - timedelta(hours=2),
        last_error="boom",
        retry_count=3,
    )
    _alert(db, funded_user, sp)
    db.commit()

    resp = client.patch(
        f"/api/v1/scheduled-posts/{sp.id}",
        headers=auth_headers(funded_user),
        json={
            "scheduled_at": (
                datetime.now(timezone.utc) + timedelta(hours=3)
            ).isoformat()
        },
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, sp.id).status == "pending"
    assert db.get(ScheduledPost, sp.id).last_error is None
    db.refresh(post)
    assert post.status == "scheduled"
    # The stale alert is gone, so the NEXT failure of this row is announced.
    assert _alerts(db, funded_user, sp) == 0


# ─── A1-2: publish-now gates like a real publish ─────────────────────────────


def test_publish_now_refuses_an_account_that_needs_reconnecting(
    client, db: Session, funded_user: User, monkeypatch
):
    conn = make_threads_connection(db, funded_user, token_status="expired")
    post = make_post(db, funded_user, status="scheduled")
    sp = make_scheduled_post(db, funded_user, post, conn, status="pending")
    db.commit()
    dispatched: list = []
    monkeypatch.setattr(
        "app.tasks.publisher.publish_scheduled_post.delay",
        lambda *a, **kw: dispatched.append(a),
    )

    resp = client.post(
        f"/api/v1/scheduled-posts/{sp.id}/publish-now",
        headers=auth_headers(funded_user),
    )

    assert resp.status_code == 409, resp.text
    assert "Reconnect @" in resp.json()["detail"]
    # The client translates by the code and names the account by the field.
    assert resp.json()["code"] == "reconnect_required"
    assert resp.json()["handle"] == conn.platform_username
    assert dispatched == []
    db.expire_all()
    assert db.get(ScheduledPost, sp.id).status == "pending"


def test_publish_now_reports_a_settled_row_before_any_gate(
    client, db: Session, monkeypatch
):
    """A second click after the delivery already went out must say so. Running
    the gates first answered "out of credits" / "Reconnect @h" for a post that
    was live — the one thing the user could not act on."""
    user = make_user(db, name="Double Clicker")  # unfunded AND dead connection
    conn = make_threads_connection(db, user, token_status="expired")
    post = make_post(db, user, status="archived")
    sp = make_scheduled_post(
        db, user, post, conn, status="published",
        published_at=datetime.now(timezone.utc),
    )
    db.commit()
    dispatched: list = []
    monkeypatch.setattr(
        "app.tasks.publisher.publish_scheduled_post.delay",
        lambda *a, **kw: dispatched.append(a),
    )

    resp = client.post(
        f"/api/v1/scheduled-posts/{sp.id}/publish-now",
        headers=auth_headers(user),
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "Cannot publish; status changed"
    assert dispatched == []


def test_publish_now_rearms_a_failed_row_and_its_post(
    client, db: Session, funded_user: User, monkeypatch
):
    conn = make_threads_connection(db, funded_user)
    post = make_post(db, funded_user, status="archived")
    sp = make_scheduled_post(
        db, funded_user, post, conn, status="failed",
        retry_count=3, last_error="boom",
        next_retry_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    _alert(db, funded_user, sp)
    db.commit()
    dispatched: list = []
    monkeypatch.setattr(
        "app.tasks.publisher.publish_scheduled_post.delay",
        lambda *a, **kw: dispatched.append(a),
    )

    resp = client.post(
        f"/api/v1/scheduled-posts/{sp.id}/publish-now",
        headers=auth_headers(funded_user),
    )

    assert resp.status_code == 200, resp.text
    assert len(dispatched) == 1
    db.expire_all()
    row = db.get(ScheduledPost, sp.id)
    assert row.status == "publishing"
    # A retries-exhausted row got zero retries on the first transient error.
    assert row.retry_count == 0
    assert row.last_error is None
    assert row.next_retry_at is None
    db.refresh(post)
    assert post.status == "scheduled"
    assert _alerts(db, funded_user, sp) == 0


# ─── A1-3: cancel inside the retry window ────────────────────────────────────


def test_cancel_during_the_retry_window_cancels_outright(
    client, db: Session, funded_user: User
):
    """A 'publishing' row waiting out its backoff has no platform call in
    flight, so 202 "may still go live" was wrong: the Celery retry published the
    post minutes after the user stopped it."""
    conn = make_threads_connection(db, funded_user)
    post = make_post(db, funded_user, status="scheduled")
    sp = make_scheduled_post(
        db, funded_user, post, conn, status="publishing",
        next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=4),
    )
    db.commit()

    resp = client.patch(
        f"/api/v1/scheduled-posts/{sp.id}",
        headers=auth_headers(funded_user),
        json={"status": "cancelled"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    db.expire_all()
    row = db.get(ScheduledPost, sp.id)
    assert row.status == "cancelled"
    assert row.next_retry_at is None
    assert row.cancel_requested_at is not None


def test_cancel_mid_flight_is_still_best_effort(
    client, db: Session, funded_user: User
):
    """No retry pending ⇒ a platform call may be in flight right now. That case
    keeps the 202 and only records the request."""
    conn = make_threads_connection(db, funded_user)
    post = make_post(db, funded_user, status="scheduled")
    sp = make_scheduled_post(db, funded_user, post, conn, status="publishing")
    db.commit()

    resp = client.patch(
        f"/api/v1/scheduled-posts/{sp.id}",
        headers=auth_headers(funded_user),
        json={"status": "cancelled"},
    )

    assert resp.status_code == 202, resp.text
    db.expire_all()
    row = db.get(ScheduledPost, sp.id)
    assert row.status == "publishing"
    assert row.cancel_requested_at is not None


def test_cancel_of_a_partially_published_thread_stays_best_effort(
    client, db: Session, funded_user: User
):
    """Part 1 is already live and cannot be un-published, so the row must not be
    flipped to 'cancelled' even though a retry is pending."""
    conn = make_threads_connection(db, funded_user)
    post = make_post(db, funded_user, status="scheduled")
    sp = make_scheduled_post(
        db, funded_user, post, conn, status="publishing",
        next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=4),
        published_part_count=1, platform_post_ids=["live-1"],
    )
    db.commit()

    resp = client.patch(
        f"/api/v1/scheduled-posts/{sp.id}",
        headers=auth_headers(funded_user),
        json={"status": "cancelled"},
    )

    assert resp.status_code == 202, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, sp.id).status == "publishing"


# ─── A1-11: POST /re-arm after a reconnect ───────────────────────────────────


def test_re_arm_queues_every_failed_row_on_the_account(
    client, db: Session, funded_user: User
):
    conn = make_threads_connection(db, funded_user)
    other = make_threads_connection(db, funded_user)
    now = datetime.now(timezone.utc)
    overdue_post = make_post(db, funded_user, status="archived")
    future_post = make_post(db, funded_user, status="scheduled")
    overdue = make_scheduled_post(
        db, funded_user, overdue_post, conn, status="failed",
        scheduled_at=now - timedelta(days=2), last_error="Reconnect @h to publish.",
    )
    later = make_scheduled_post(
        db, funded_user, future_post, conn, status="failed",
        scheduled_at=now + timedelta(days=1),
    )
    # Untouched: a different account, and a row that did not fail.
    elsewhere = make_scheduled_post(
        db, funded_user, future_post, other, status="failed",
    )
    cancelled = make_scheduled_post(
        db, funded_user, future_post, conn, status="cancelled",
    )
    _alert(db, funded_user, overdue)
    db.commit()

    resp = client.post(
        "/api/v1/scheduled-posts/re-arm",
        headers=auth_headers(funded_user),
        json={"connection_id": str(conn.id)},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert {row["id"] for row in body["scheduled_posts"]} == {
        str(overdue.id), str(later.id),
    }
    db.expire_all()
    assert db.get(ScheduledPost, overdue.id).status == "pending"
    # Overdue rows are re-timed just ahead of now, so the scheduler picks them up
    # on its next tick and the user can still cancel.
    assert db.get(ScheduledPost, overdue.id).scheduled_at > now
    assert db.get(ScheduledPost, later.id).status == "pending"
    assert db.get(ScheduledPost, elsewhere.id).status == "failed"
    assert db.get(ScheduledPost, cancelled.id).status == "cancelled"
    db.refresh(overdue_post)
    assert overdue_post.status == "scheduled"
    assert _alerts(db, funded_user, overdue) == 0


def test_re_arm_refuses_while_the_account_still_needs_reconnecting(
    client, db: Session, funded_user: User
):
    """Re-arming into a dead account just re-fails every row on the next tick
    and alerts again."""
    conn = make_threads_connection(db, funded_user, token_status="expired")
    post = make_post(db, funded_user, status="archived")
    sp = make_scheduled_post(db, funded_user, post, conn, status="failed")
    db.commit()

    resp = client.post(
        "/api/v1/scheduled-posts/re-arm",
        headers=auth_headers(funded_user),
        json={"connection_id": str(conn.id)},
    )

    assert resp.status_code == 409, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, sp.id).status == "failed"


def test_re_arm_is_scoped_to_the_caller(client, db: Session, funded_user: User):
    other_user = make_user(db, name="Someone Else")
    conn = make_threads_connection(db, other_user)
    post = make_post(db, other_user, status="archived")
    sp = make_scheduled_post(db, other_user, post, conn, status="failed")
    db.commit()

    resp = client.post(
        "/api/v1/scheduled-posts/re-arm",
        headers=auth_headers(funded_user),
        json={"connection_id": str(conn.id)},
    )

    assert resp.status_code == 404, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, sp.id).status == "failed"
