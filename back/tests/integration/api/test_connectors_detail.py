"""Connector detail endpoints.

`GET /accounts/{id}/detail` (and the platform-specific `/threads/detail`) render
the account insights panel. Two things matter: they must read every number from
the *stored* columns and never make a live platform call (a page view must not
re-bill the platform), and the platform-specific insight shape must be correct —
`shares` only exists for Threads, `posts_count` only for Bluesky, `tweet_count`
only for X. And, as everywhere, the id-bearing route is tenant-scoped.

Boundary: real router + DB. `mock_http` is present only to prove zero outbound
traffic — no route is registered.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.factories import (
    auth_headers,
    grant_channels,
    make_connection,
    make_paid_user,
    make_threads_connection,
    make_x_connection,
)

POST_METRICS = [
    {"views": 10, "likes": 5, "replies": 2, "reposts": 1, "quotes": 0, "shares": 3},
    {"views": 20, "likes": 7, "replies": 1, "reposts": 0, "quotes": 1, "shares": 4},
]


def test_threads_detail_sums_shares_and_reads_followers(client, db):
    """/threads/detail sums per-post `shares` and reads followers_count from the column."""
    user = make_paid_user(db, plan="pro")
    make_threads_connection(db, user, followers_count=1234, last_posts=POST_METRICS)

    resp = client.get("/api/accounts/threads/detail", headers=auth_headers(user))
    assert resp.status_code == 200
    insights = resp.json()["profile_insights"]
    assert insights["shares"] == 7  # 3 + 4, aggregated from stored posts
    assert insights["followers_count"] == 1234


def test_threads_detail_absent_is_404(client, db):
    """A user with no Threads connection → 404 from /threads/detail."""
    user = make_paid_user(db, plan="pro")
    make_x_connection(db, user)  # has an X row but no Threads
    assert client.get("/api/accounts/threads/detail", headers=auth_headers(user)).status_code == 404


def test_detail_by_id_cross_tenant_is_404(client, db):
    """A cannot read B's connection detail — 404."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    b_conn = make_x_connection(db, b)
    assert client.get(f"/api/accounts/{b_conn.id}/detail", headers=auth_headers(a)).status_code == 404


def test_detail_by_id_insights_shape_per_platform(client, db):
    """Insight fields are platform-specific — shares(threads) / tweet_count(x) / posts_count(bluesky)."""
    user = make_paid_user(db, plan="pro")
    grant_channels(db, user, 2)  # every channel usable: a paused one is a 404
    threads = make_threads_connection(db, user, last_posts=POST_METRICS)
    x = make_x_connection(db, user, last_posts=POST_METRICS)
    bsky = make_x_connection(db, user, platform="bluesky", auth_version="atproto_oauth", last_posts=POST_METRICS)
    hdr = auth_headers(user)

    t = client.get(f"/api/accounts/{threads.id}/detail", headers=hdr).json()["profile_insights"]
    x_ins = client.get(f"/api/accounts/{x.id}/detail", headers=hdr).json()["profile_insights"]
    b = client.get(f"/api/accounts/{bsky.id}/detail", headers=hdr).json()["profile_insights"]

    assert "shares" in t and "tweet_count" not in t and "posts_count" not in t
    assert "tweet_count" in x_ins and "shares" not in x_ins
    assert "posts_count" in b and "shares" not in b


def test_reposts_of_other_authors_do_not_raise_own_engagement(client, db):
    user = make_paid_user(db, plan="pro")
    grant_channels(db, user, 2)  # every channel usable: a paused one is a 404
    own = {"views": 10, "likes": 5, "replies": 2, "reposts": 1,
           "quotes": 0, "shares": 3,
           "timestamp": datetime.now(timezone.utc).isoformat()}
    other = {**own, "views": 100, "likes": 500, "replies": 200,
             "reposts": 100, "quotes": 20, "shares": 30, "is_repost": True}
    hdr = auth_headers(user)
    threads = make_threads_connection(db, user, last_posts=[own, other])
    x = make_x_connection(db, user, last_posts=[own, other])
    bluesky = make_x_connection(
        db, user, platform="bluesky", auth_version="atproto_oauth",
        last_posts=[own, other],
    )
    for connection in (threads, x, bluesky):
        resp = client.get(f"/api/accounts/{connection.id}/detail", headers=hdr)
        assert resp.status_code == 200
        insights = resp.json()["profile_insights"]
        assert insights["likes"] == 5
        assert insights["replies"] == 2
        assert insights["reposts"] == 1
    assert client.get("/api/accounts/threads/detail", headers=hdr).json()["profile_insights"]["shares"] == 3
    assert client.get("/api/accounts/bluesky/detail", headers=hdr).json()["profile_insights"]["likes"] == 5


def test_detail_by_id_linkedin_has_null_insights(client, db):
    """A LinkedIn connection has no insights model — profile_insights is null."""
    user = make_paid_user(db, plan="pro")
    conn = make_connection(db, user, platform="linkedin", auth_version="oauth2")
    resp = client.get(f"/api/accounts/{conn.id}/detail", headers=auth_headers(user))
    assert resp.status_code == 200
    assert resp.json()["profile_insights"] is None


def test_detail_by_id_returns_last_replies(client, db):
    """Only the by-id detail endpoint surfaces last_replies."""
    user = make_paid_user(db, plan="pro")
    replies = [{"id": "r1", "text": "a reply"}]
    conn = make_threads_connection(db, user, last_replies=replies)
    resp = client.get(f"/api/accounts/{conn.id}/detail", headers=auth_headers(user))
    assert resp.status_code == 200
    assert resp.json()["last_replies"] == replies


def test_detail_by_id_makes_no_live_call(client, db, mock_http):
    """Rendering the detail page issues zero outbound HTTP — insights are read from columns."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, last_posts=POST_METRICS)
    resp = client.get(f"/api/accounts/{conn.id}/detail", headers=auth_headers(user))
    assert resp.status_code == 200
    assert len(mock_http.calls) == 0  # never re-bills the platform on a page view
