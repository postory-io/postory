"""``GET /api/home/attention`` — what each key counts, so a row's number is the
length of the list its link opens.

* ``failed_posts`` counts POSTS, not delivery rows: a post that failed on three
  accounts is one thing to fix, and a failed direct publish (never on the
  Scheduled tab the row opens) is not counted at all;
* ``overdue_reminders`` is not time-bounded;
* ``failed_replies`` is the Data page's own ``answer=failed`` filter.

Real router, real DB session, rolled back at teardown.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models.x_received_reply import XReceivedReply
from tests.factories import (
    auth_headers,
    grant_channels,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)
from tests.support.assertions import assert_status

ATTENTION = "/api/home/attention"
NOW = datetime.now(timezone.utc)


def _attention(client, user, **params):
    resp = client.get(ATTENTION, headers=auth_headers(user), params=params or None)
    assert_status(resp, 200)
    body = resp.json()
    return {item["key"]: item["count"] for item in body["attention"]}, body


def _keys(client, user, **params):
    return _attention(client, user, **params)[0]


def _past(hours: int = 1) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


# ------------------------------------------------------------- failed posts


def test_one_post_failing_on_three_accounts_is_one_failed_post(client, db, user):
    post = make_post(db, user, status="scheduled")
    for _ in range(3):
        conn = make_x_connection(db, user)
        make_scheduled_post(db, user, post, conn, status="failed", scheduled_at=_past())

    assert _keys(client, user)["failed_posts"] == 1


def test_two_different_failed_posts_still_count_separately(client, db, user):
    conn = make_x_connection(db, user)
    for _ in range(2):
        post = make_post(db, user, status="scheduled")
        make_scheduled_post(db, user, post, conn, status="failed", scheduled_at=_past())

    assert _keys(client, user)["failed_posts"] == 2


def test_a_failed_direct_publish_stays_out_of_the_count(client, db, user):
    """A failed direct publish (a "publish now", or a chat send) is not on the
    Scheduled tab: the post stays a draft, or has no posts-page home at all. It
    keeps its own recovery path — the app-wide "N failed publishes" button and
    its retry dialog — so it is not counted here."""
    batch = uuid.uuid4()
    post_id = uuid.uuid4()
    for _ in range(3):
        conn = make_x_connection(db, user)
        make_publish_task(
            db, user, connection=conn, status="failed", post_id=post_id, batch_id=batch,
        )

    assert "failed_posts" not in _keys(client, user)


def test_a_direct_publish_failure_does_not_inflate_the_scheduled_count(client, db, user):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, conn, status="failed", scheduled_at=_past())
    make_publish_task(db, user, connection=conn, status="failed")

    assert _keys(client, user)["failed_posts"] == 1


def test_a_failure_older_than_the_window_is_not_counted(client, db, user):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, conn, status="failed", scheduled_at=NOW - timedelta(days=30),
    )

    assert "failed_posts" not in _keys(client, user)


def test_the_scoped_view_only_counts_that_accounts_failures(client, db, user):
    grant_channels(db, user)
    first = make_x_connection(db, user)
    second = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, first, status="failed", scheduled_at=_past())

    assert "failed_posts" not in _keys(client, user, connection_id=str(second.id))
    assert _keys(client, user, connection_id=str(first.id))["failed_posts"] == 1


# ------------------------------------------------------- reminders, reconnect


def test_an_old_overdue_reminder_still_asks_for_attention(client, db, user):
    """Overdue work does not age out: it stays actionable until it is moved,
    published or cancelled."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, conn, mode="reminder", status="reminded",
        scheduled_at=NOW - timedelta(days=20),
    )

    assert _keys(client, user)["overdue_reminders"] == 1


def test_a_dead_token_asks_to_reconnect(client, db, user):
    make_threads_connection(db, user, token_status="expired")

    keys, body = _attention(client, user)

    assert body["accounts"][0]["needs_reconnect"] is True
    assert keys["reconnect"] == 1


# ------------------------------------------------------------- failed answers


def _reply_post(db, user, conn, reply_to: str, *, created_at=None):
    return make_post(
        db, user, content=f"answer to {reply_to}", status="scheduled",
        social_connection_id=conn.id, reply_to_platform_post_id=reply_to,
        created_at=created_at,
    )


def _received(db, conn, pid: str, *, hours: float) -> None:
    db.add(XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id="100", parent_post_id="100", parent_kind="post",
        parent_text="my post", root_is_mine=True, author_id="900",
        author_username="fan", author_display_name="Fan", text=f"reply {pid}",
        posted_at=NOW - timedelta(hours=hours),
    ))
    db.flush()


def test_failed_answers_count_exactly_what_the_review_link_lists(client, db, user):
    conn = make_x_connection(db, user, platform_username="owner")
    # r1: its only answer failed — to fix.
    _received(db, conn, "r1", hours=1)
    bad = _reply_post(db, user, conn, "r1")
    make_scheduled_post(db, user, bad, conn, status="failed", scheduled_at=NOW - timedelta(hours=1))
    # r2: an old failed answer, replaced by a newer healthy queued one — handled.
    _received(db, conn, "r2", hours=2)
    old = _reply_post(db, user, conn, "r2", created_at=NOW - timedelta(hours=3))
    make_scheduled_post(db, user, old, conn, status="failed", scheduled_at=NOW - timedelta(hours=2))
    new = _reply_post(db, user, conn, "r2", created_at=NOW - timedelta(minutes=5))
    make_scheduled_post(db, user, new, conn, scheduled_at=NOW + timedelta(hours=1))
    # r3: one delivery failed but a retry row is still pending — not failed yet.
    _received(db, conn, "r3", hours=3)
    retrying = _reply_post(db, user, conn, "r3")
    make_scheduled_post(db, user, retrying, conn, status="failed", scheduled_at=NOW - timedelta(hours=1))
    make_scheduled_post(db, user, retrying, conn, scheduled_at=NOW + timedelta(minutes=10))

    keys, body = _attention(client, user)

    assert body["failed_replies"] == [
        {"connection_id": str(conn.id), "handle": "owner", "platform": "x", "count": 1}
    ]
    assert keys["failed_replies"] == 1
    # A failed answer is not a failed post: the Scheduled tab hides replies.
    assert "failed_posts" not in keys

    resp = client.get(
        f"/api/accounts/{conn.id}/data/content",
        headers=auth_headers(user),
        params={"stream": "received_replies", "answer": "failed"},
    )
    assert_status(resp, 200)
    page = resp.json()
    assert [i["id"] for i in page["items"]] == ["r1"]
    assert page["coverage"]["total"] == 1


def test_an_unknown_answer_filter_is_rejected(client, db, user):
    conn = make_x_connection(db, user)
    resp = client.get(
        f"/api/accounts/{conn.id}/data/content",
        headers=auth_headers(user),
        params={"stream": "received_replies", "answer": "sent"},
    )
    assert resp.status_code == 422
