"""Guards around a post whose deliveries are live, in flight, or half-live.

A1-5  a failed row holding already-published thread parts is the ONLY record of
      those parts, so it can't be deleted or dropped from the plan, and
      unschedule / Back to Draft keep it instead of deleting it.
A1-7  Back to Draft is refused mid-publish, and a post that dropped no row is
      anchored today instead of at a stale creation date.
A1-12 deleting a post — one or a whole tab — is refused while a row is
      publishing, because the FK cascade would pull it out from under the worker.
A1-13 a partially published post ends 'archived' after unschedule.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.post import Post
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

LIVE_PARTS_DETAIL = (
    "Part of this thread is already live. Cancel it instead to keep the record."
)
MID_PUBLISH_DETAIL = (
    "A delivery is publishing right now. Wait for it to finish, then try again."
)


@pytest.fixture()
def guard_user(db: Session) -> User:
    user = make_user(db, name="Delivery Guard")
    make_credit_purchase(db, user, credits=100)
    return user


def _half_published(db: Session, user: User, post: Post, conn) -> ScheduledPost:
    """A failed thread row that already landed part 1."""
    return make_scheduled_post(
        db,
        user,
        post,
        conn,
        status="failed",
        scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
        published_part_count=1,
        platform_post_ids=["live-1"],
        platform_post_id="live-1",
        last_error="part two failed",
    )


# ─── A1-5 ────────────────────────────────────────────────────────────────────


def test_delete_row_refused_while_it_holds_live_thread_parts(
    client, db: Session, guard_user: User
):
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = _half_published(db, guard_user, post, conn)
    db.commit()

    resp = client.delete(
        f"/api/v1/scheduled-posts/{sp.id}", headers=auth_headers(guard_user)
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == LIVE_PARTS_DETAIL
    assert resp.json()["code"] == "thread_part_live"
    db.expire_all()
    assert db.get(ScheduledPost, sp.id) is not None


def test_plan_cannot_drop_a_row_holding_live_thread_parts(
    client, db: Session, guard_user: User
):
    """Unchecking the account in the composer goes through the delivery plan and
    must refuse for the same reason as DELETE."""
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = _half_published(db, guard_user, post, conn)
    db.commit()

    resp = client.put(
        f"/api/v1/scheduled-posts/plans/{post.id}",
        headers=auth_headers(guard_user),
        json={"create": [], "update": [], "remove_ids": [str(sp.id)]},
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == LIVE_PARTS_DETAIL
    db.expire_all()
    assert db.get(ScheduledPost, sp.id) is not None


def test_delete_row_still_works_for_a_failed_row_with_nothing_live(
    client, db: Session, guard_user: User
):
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    row_id = make_scheduled_post(db, guard_user, post, conn, status="failed").id
    db.commit()

    resp = client.delete(
        f"/api/v1/scheduled-posts/{row_id}", headers=auth_headers(guard_user)
    )

    assert resp.status_code == 204, resp.text
    db.expire_all()
    assert db.query(ScheduledPost).filter(ScheduledPost.id == row_id).count() == 0


def test_back_to_draft_keeps_the_row_that_holds_live_parts(
    client, db: Session, guard_user: User
):
    """Deleting it would orphan the live parts on the platform and let a later
    publish re-post part 1, so Back to Draft keeps it — exactly like a published
    row."""
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = _half_published(db, guard_user, post, conn)
    db.commit()

    resp = client.patch(
        f"/api/posts/{post.id}/status",
        headers=auth_headers(guard_user),
        json={"status": "draft"},
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(ScheduledPost, sp.id) is not None


# ─── A1-13 (and A1-5 on the unschedule path) ─────────────────────────────────


def test_unschedule_archives_a_partially_published_post(
    client, db: Session, guard_user: User
):
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = _half_published(db, guard_user, post, conn)
    db.commit()

    resp = client.post(
        f"/api/posts/{post.id}/unschedule", headers=auth_headers(guard_user)
    )

    assert resp.status_code == 200, resp.text
    # The FE reads the outcome straight off the response.
    assert resp.json()["status"] == "archived"
    db.expire_all()
    assert db.get(Post, post.id).status == "archived"
    assert db.get(ScheduledPost, sp.id) is not None


def test_unschedule_of_a_clean_schedule_returns_the_post_to_draft(
    client, db: Session, guard_user: User
):
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    row_id = make_scheduled_post(db, guard_user, post, conn, status="pending").id
    db.commit()

    resp = client.post(
        f"/api/posts/{post.id}/unschedule", headers=auth_headers(guard_user)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "draft"
    db.expire_all()
    assert db.query(ScheduledPost).filter(ScheduledPost.id == row_id).count() == 0


# ─── A1-7 ────────────────────────────────────────────────────────────────────


def test_back_to_draft_is_refused_mid_publish(client, db: Session, guard_user: User):
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = make_scheduled_post(db, guard_user, post, conn, status="publishing")
    db.commit()

    resp = client.patch(
        f"/api/posts/{post.id}/status",
        headers=auth_headers(guard_user),
        json={"status": "draft"},
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == MID_PUBLISH_DETAIL
    assert resp.json()["code"] == "delivery_publishing"
    db.expire_all()
    assert db.get(Post, post.id).status == "scheduled"
    assert db.get(ScheduledPost, sp.id).status == "publishing"


def test_archive_is_refused_mid_publish_with_its_code(client, db: Session, guard_user: User):
    """The composer's Archive translates the refusal by its code."""
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    sp = make_scheduled_post(db, guard_user, post, conn, status="publishing")
    db.commit()

    resp = client.patch(
        f"/api/posts/{post.id}/status",
        headers=auth_headers(guard_user),
        json={"status": "archived"},
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == MID_PUBLISH_DETAIL
    assert resp.json()["code"] == "delivery_publishing"
    db.expire_all()
    assert db.get(Post, post.id).status == "scheduled"
    assert db.get(ScheduledPost, sp.id).status == "publishing"


def test_archive_files_a_moved_post_under_the_day_its_delivery_was_on(
    client, db: Session, guard_user: User
):
    """A delivery moved in the calendar changes its row, not the post's
    event_date; the archived post sits on the day the user last placed it."""
    conn = make_threads_connection(db, guard_user)
    first_day = datetime.now(timezone.utc) + timedelta(days=1)
    moved_to = (first_day + timedelta(days=3)).replace(microsecond=0)
    post = make_post(db, guard_user, status="scheduled", event_date=first_day)
    make_scheduled_post(db, guard_user, post, conn, status="pending", scheduled_at=moved_to)
    db.commit()

    resp = client.patch(
        f"/api/posts/{post.id}/status",
        headers=auth_headers(guard_user),
        json={"status": "archived"},
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    archived = db.get(Post, post.id).event_date
    if archived.tzinfo is None:
        archived = archived.replace(tzinfo=timezone.utc)
    assert archived == moved_to


def test_back_to_draft_with_nothing_dropped_anchors_today(
    client, db: Session, guard_user: User
):
    """A published-only post restored to Drafts used to land on its creation
    date — weeks back on the timeline, out of sight."""
    conn = make_threads_connection(db, guard_user)
    old = datetime.now(timezone.utc) - timedelta(days=30)
    post = make_post(db, guard_user, status="archived", event_date=old)
    make_scheduled_post(
        db, guard_user, post, conn, status="published",
        scheduled_at=old, published_at=old,
    )
    db.commit()

    resp = client.patch(
        f"/api/posts/{post.id}/status",
        headers=auth_headers(guard_user),
        json={"status": "draft"},
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    anchored = db.get(Post, post.id).event_date
    if anchored.tzinfo is None:
        anchored = anchored.replace(tzinfo=timezone.utc)
    assert anchored > datetime.now(timezone.utc) - timedelta(minutes=5)


# ─── A1-12 ───────────────────────────────────────────────────────────────────


def test_delete_post_is_refused_mid_publish(client, db: Session, guard_user: User):
    """The cascade would drop the row the worker is checkpointing into, leaving
    the post live on the platform with no record of it."""
    conn = make_threads_connection(db, guard_user)
    post = make_post(db, guard_user, status="scheduled")
    make_scheduled_post(db, guard_user, post, conn, status="publishing")
    db.commit()

    resp = client.delete(f"/api/posts/{post.id}", headers=auth_headers(guard_user))

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == MID_PUBLISH_DETAIL
    db.expire_all()
    assert db.get(Post, post.id) is not None


def test_clear_all_by_status_is_refused_mid_publish(
    client, db: Session, guard_user: User
):
    conn = make_threads_connection(db, guard_user)
    live = make_post(db, guard_user, status="scheduled")
    other = make_post(db, guard_user, status="scheduled")
    make_scheduled_post(db, guard_user, live, conn, status="publishing")
    db.commit()

    resp = client.delete(
        "/api/posts?status=scheduled", headers=auth_headers(guard_user)
    )

    assert resp.status_code == 409, resp.text
    db.expire_all()
    # All-or-nothing: the innocent post is not deleted either.
    assert db.get(Post, live.id) is not None
    assert db.get(Post, other.id) is not None
