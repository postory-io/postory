"""The list's Scheduled and Failed tabs, and their counts (#5).

``status=scheduled&delivery=waiting`` lists a post with a delivery still to go
out, ``delivery=failed`` one with a live failure; the date range and the account
read that delivery row. ``/scheduled-posts/counts`` counts the two apart.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.factories import make_post, make_scheduled_post

pytestmark = pytest.mark.db


def _ids(client, headers, **params):
    resp = client.get("/api/posts", params={"status": "scheduled", **params}, headers=headers)
    assert resp.status_code == 200, resp.text
    return {p["id"] for p in resp.json()["posts"]}


def test_scheduled_and_failed_tabs_split_by_delivery(client, db, user, as_user, x_connection):
    soon = datetime.now(timezone.utc) + timedelta(days=2)
    past = datetime.now(timezone.utc) - timedelta(days=2)
    waiting = make_post(db, user, status="scheduled", content="launch thread")
    make_scheduled_post(db, user, waiting, x_connection, status="pending", scheduled_at=soon)
    failed = make_post(db, user, status="scheduled", content="broken launch")
    make_scheduled_post(db, user, failed, x_connection, status="failed", scheduled_at=past)
    # A reminder already sent still waits on the user: Scheduled lists and counts it
    # (the badge's ``posts`` does not).
    reminded = make_post(db, user, status="scheduled", content="nudged")
    make_scheduled_post(db, user, reminded, x_connection, status="reminded", scheduled_at=past)
    cancelled = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, cancelled, x_connection, status="cancelled", scheduled_at=soon)
    db.commit()

    assert _ids(client, as_user, delivery="waiting") == {str(waiting.id), str(reminded.id)}
    assert _ids(client, as_user, delivery="failed") == {str(failed.id)}
    # No delivery: every scheduled post, as MCP's list_drafts reads it.
    assert _ids(client, as_user) == {str(waiting.id), str(failed.id), str(reminded.id), str(cancelled.id)}

    # Search and the date range work on the tab; the range reads the delivery's time.
    assert _ids(client, as_user, delivery="waiting", q="launch") == {str(waiting.id)}
    assert _ids(client, as_user, delivery="failed", q="launch") == {str(failed.id)}
    day = soon.replace(hour=0, minute=0, second=0, microsecond=0)
    in_range = {"date_from": day.isoformat(), "date_to": (day + timedelta(days=1)).isoformat()}
    assert _ids(client, as_user, delivery="waiting", **in_range) == {str(waiting.id)}
    assert _ids(client, as_user, delivery="failed", **in_range) == set()

    counts = client.get("/api/v1/scheduled-posts/counts", headers=as_user).json()
    assert counts["waiting_posts"] == 2 and counts["failed_posts"] == 1
    assert counts["posts"] == 2


def test_failed_publish_now_lists_under_failed_and_published(client, db, user, as_user):
    """A Publish now to three accounts, one failed — the post is
    archived (two went out), Published lists it, Failed lists it with the account
    it missed, the Archive never; an all-failed one (a draft) is under Failed
    too. A successful retry or a Dismiss takes it off Failed."""
    from tests.factories import make_publish_task
    from tests.factories.connections import make_connection

    x = make_connection(db, user, platform="x")
    bsky = make_connection(db, user, platform="bluesky")
    threads = make_connection(db, user, platform="threads")
    tried = datetime.now(timezone.utc) - timedelta(hours=1)
    partly = make_post(db, user, status="archived", content="three networks")
    for conn in (x, bsky):
        make_publish_task(db, user, post=partly, connection=conn, platform=conn.platform, status="success",
                          completed_at=tried, attempt_started_at=tried, attempted_at=tried)
    miss = make_publish_task(db, user, post=partly, connection=threads, platform="threads", status="failed",
                             failure_code="client_error", attempt_started_at=tried, attempted_at=tried)
    none_out = make_post(db, user, status="draft", content="nothing went out")
    make_publish_task(db, user, post=none_out, connection=x, platform="x", status="failed",
                      attempt_started_at=tried, attempted_at=tried)
    db.commit()

    resp = client.get("/api/posts", params={"status": "scheduled", "delivery": "failed"}, headers=as_user)
    posts = {p["id"]: p for p in resp.json()["posts"]}
    assert set(posts) == {str(partly.id), str(none_out.id)}
    [missed] = posts[str(partly.id)]["failed_deliveries"]
    assert missed["id"] == str(miss.id) and missed["social_connection_id"] == str(threads.id)
    assert missed["platform"] == "threads" and missed["failure_code"] == "client_error"
    assert _ids(client, as_user, delivery="waiting") == set()
    published = client.get("/api/posts", params={"status": "published"}, headers=as_user).json()["posts"]
    assert [p["id"] for p in published] == [str(partly.id)]
    assert {d["social_connection_id"] for d in published[0]["published_deliveries"]} == {str(x.id), str(bsky.id)}
    assert published[0]["failed_deliveries"] == []
    archive = client.get("/api/posts", params={"status": "archived"}, headers=as_user).json()["posts"]
    assert archive == []
    # Drafts and All carry a draft's failure too: the calendar shows it once, as Failed.
    for tab in ("draft", "all"):
        page = {p["id"]: p for p in client.get("/api/posts", params={"status": tab}, headers=as_user).json()["posts"]}
        assert [d["platform"] for d in page[str(none_out.id)]["failed_deliveries"]] == ["x"], tab

    # The account filter and the date range read the failed attempt.
    assert _ids(client, as_user, delivery="failed", connection_id=str(threads.id)) == {str(partly.id)}
    assert _ids(client, as_user, delivery="failed", connection_id=str(bsky.id)) == set()
    day = {"date_from": (tried - timedelta(minutes=5)).isoformat(), "date_to": (tried + timedelta(minutes=5)).isoformat()}
    assert _ids(client, as_user, delivery="failed", **day) == {str(partly.id), str(none_out.id)}
    later = {"date_from": (tried + timedelta(minutes=5)).isoformat()}
    assert _ids(client, as_user, delivery="failed", **later) == set()

    counts = client.get("/api/v1/scheduled-posts/counts", headers=as_user).json()
    assert counts["failed_posts"] == 2
    assert client.get(f"/api/v1/scheduled-posts/counts?connection_id={threads.id}", headers=as_user).json()[
        "failed_posts"] == 1
    # The badge's groups are the same posts.
    groups = client.get("/api/publish-tasks/failures", headers=as_user).json()["groups"]
    assert {g["post_id"] for g in groups} == {str(partly.id), str(none_out.id)}

    # A retry that went out replaces the failure; a Dismiss clears the other.
    retried = datetime.now(timezone.utc)
    make_publish_task(db, user, post=partly, connection=threads, platform="threads", status="success",
                      completed_at=retried, attempt_started_at=retried, attempted_at=retried)
    db.commit()
    resp = client.post("/api/publish-tasks/failures/dismiss", json={"post_id": str(none_out.id)}, headers=as_user)
    assert resp.status_code == 200, resp.text
    assert _ids(client, as_user, delivery="failed") == set()
    assert client.get("/api/v1/scheduled-posts/counts", headers=as_user).json()["failed_posts"] == 0
    drafts = client.get("/api/posts", params={"status": "draft"}, headers=as_user).json()["posts"]
    assert [p["failed_deliveries"] for p in drafts if p["id"] == str(none_out.id)] == [[]]
