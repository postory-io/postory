"""The Archive holds every archived post Published cannot show.

A post that went out ends ``archived`` too; it lives in Published and All. The
Archive list and its "Remove All" never reach it: the FK cascade would take its
delivery history — the only record that it went live — and it would vanish from
Published (``post_status.ever_delivered_clause``). The single delete refuses a post
Published shows and one whose delete would drop a delivery record (a scheduled
delivery that went live). A post sent only to an account since disconnected
deletes: its ``publish_tasks`` row is no FK and outlives it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_publish_task, make_scheduled_post

pytestmark = pytest.mark.db


def _ids(client, headers, status):
    resp = client.get(f"/api/posts?status={status}", headers=headers)
    assert resp.status_code == 200, resp.text
    return {p["id"] for p in resp.json()["posts"]}


def _delivered(db, user, conn):
    """One archived post per way of having gone out."""
    past = datetime.now(timezone.utc) - timedelta(days=1)
    scheduled = make_post(db, user, status="archived", social_connection_id=conn.id)
    make_scheduled_post(db, user, scheduled, conn, status="published", scheduled_at=past, published_at=past)
    direct = make_post(db, user, status="archived", social_connection_id=conn.id)
    make_publish_task(db, user, post=direct, connection=conn, status="success", completed_at=past)
    partial = make_post(db, user, status="archived", social_connection_id=conn.id)
    make_scheduled_post(db, user, partial, conn, status="failed", scheduled_at=past, published_part_count=1)
    return [scheduled, direct, partial]


def test_archive_lists_what_published_cannot_show(client, db, user, as_user, x_connection):
    by_hand = make_post(db, user, status="archived")
    delivered = _delivered(db, user, x_connection)
    db.commit()

    # A post only partly out has no Published card, so it stays in the Archive.
    assert _ids(client, as_user, "archived") == {str(by_hand.id), str(delivered[2].id)}
    published = _ids(client, as_user, "published")
    assert {str(delivered[0].id), str(delivered[1].id)} <= published


def test_a_post_sent_only_to_a_disconnected_account_stays_in_the_archive(client, db, user, as_user, x_connection):
    """Disconnecting deletes the connection; its publish_task keeps no connection, so
    Published cannot show the post: the Archive does, and Remove All spares it."""
    past = datetime.now(timezone.utc) - timedelta(days=1)
    orphan = make_post(db, user, status="archived")
    task = make_publish_task(db, user, post=orphan, connection=x_connection, status="success", completed_at=past)
    task.social_connection_id = None
    db.commit()
    orphan_id = orphan.id

    assert str(orphan_id) in _ids(client, as_user, "archived")
    assert str(orphan_id) not in _ids(client, as_user, "published")
    assert client.delete("/api/posts?status=archived", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(Post, orphan_id) is not None


def test_remove_all_spares_posts_that_went_out(client, db, user, as_user, x_connection):
    by_hand = make_post(db, user, status="archived")
    delivered = _delivered(db, user, x_connection)
    db.commit()
    by_hand_id, kept = by_hand.id, [p.id for p in delivered]

    assert client.delete("/api/posts?status=archived", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(Post, by_hand_id) is None
    assert all(db.get(Post, pid) is not None for pid in kept)
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id.in_(kept)).count() == 2
    assert str(kept[0]) in _ids(client, as_user, "published")


@pytest.mark.parametrize("query", [
    "status=archived&q=launch", "status=archived&connection_id=none", "status=archived&label_id=x",
    "status=archived&date_from=2026-12-01T00:00:00Z", "status=draft", "status=scheduled", "",
])
def test_remove_all_refuses_what_it_cannot_apply(client, db, user, as_user, query):
    """A filter it would ignore, or another status, deletes nothing (review CALENDAR-01)."""
    kept = [make_post(db, user, status=s).id for s in ("archived", "draft", "scheduled")]
    db.commit()

    assert client.delete(f"/api/posts?{query}", headers=as_user).status_code == 422
    db.expire_all()
    assert all(db.get(Post, pid) is not None for pid in kept)


def test_archive_delete_refuses_a_post_published_shows_or_whose_delete_drops_a_delivery(
    client, db, user, as_user, x_connection
):
    """However stale the Archive card: a post Published shows (scheduled or direct to a
    connected account) stays there, and a part that went out keeps its record."""
    by_hand = make_post(db, user, status="archived")
    scheduled, direct, partial = _delivered(db, user, x_connection)
    db.commit()

    expected = {
        scheduled.id: "This post was published, so it stays in Published.",
        direct.id: "This post was published, so it stays in Published.",
        partial.id: "Part of this post went out, so it's kept with its delivery history.",
    }
    for post_id, detail in expected.items():
        resp = client.delete(f"/api/posts/{post_id}?undelivered_only=true", headers=as_user)
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "post_delivered"
        assert resp.json()["detail"] == detail
    assert client.delete(f"/api/posts/{by_hand.id}?undelivered_only=true", headers=as_user).status_code == 204
    db.expire_all()
    assert all(db.get(Post, pid) is not None for pid in expected)
    assert db.get(Post, by_hand.id) is None
    assert {str(scheduled.id), str(direct.id)} <= _ids(client, as_user, "published")

    # The Published card's own "Delete permanently" (no flag) still deletes.
    assert client.delete(f"/api/posts/{scheduled.id}", headers=as_user).status_code == 204


def test_archive_deletes_a_post_sent_only_to_a_disconnected_account(client, db, user, as_user, x_connection):
    """Published cannot show it and its publish_task is no FK: the Archive's delete
    removes the card and leaves the delivery record."""
    past = datetime.now(timezone.utc) - timedelta(days=1)
    orphan = make_post(db, user, status="archived")
    task = make_publish_task(db, user, post=orphan, connection=x_connection, status="success", completed_at=past)
    task.social_connection_id = None
    db.commit()
    orphan_id, task_id = orphan.id, task.id

    assert str(orphan_id) in _ids(client, as_user, "archived")
    resp = client.delete(f"/api/posts/{orphan_id}?undelivered_only=true", headers=as_user)
    assert resp.status_code == 204, resp.text
    db.expire_all()
    assert db.get(Post, orphan_id) is None
    assert db.get(PublishTask, task_id) is not None
    assert str(orphan_id) not in _ids(client, as_user, "archived")


def test_a_stale_archive_delete_refuses_a_post_moved_out_of_the_archive(client, db, user, as_user, x_connection):
    """A stale Archive card (the post since restored and rescheduled, or a plain
    Draft) never deletes it or its pending delivery; the composer's plain DELETE
    still does."""
    due = datetime.now(timezone.utc) + timedelta(days=14)
    rescheduled = make_post(db, user, status="scheduled", social_connection_id=x_connection.id)
    row = make_scheduled_post(db, user, rescheduled, x_connection, status="pending", scheduled_at=due)
    draft = make_post(db, user, status="draft")
    db.commit()
    rescheduled_id, row_id, draft_id = rescheduled.id, row.id, draft.id

    for post_id in (rescheduled_id, draft_id):
        resp = client.delete(f"/api/posts/{post_id}?undelivered_only=true", headers=as_user)
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "post_not_archived"
        assert resp.json()["detail"] == "This post was moved out of the Archive, so it wasn't deleted."
    db.expire_all()
    assert db.get(Post, rescheduled_id).status == "scheduled"
    assert db.get(ScheduledPost, row_id).status == "pending"
    assert db.get(Post, draft_id) is not None

    assert client.delete(f"/api/posts/{draft_id}", headers=as_user).status_code == 204
