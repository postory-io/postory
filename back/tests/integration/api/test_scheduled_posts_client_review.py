"""``client_review`` on the calendar's scheduled-posts feed (S2-C):
a scheduled row's card shows the post's approval badge as a draft's does, and a
page of rows reads every review in one query — the fingerprint only for posts
that have a request."""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.services.post_review import snapshot as snapshots
from tests.factories import auth_headers, make_post, make_scheduled_post, make_user, make_x_connection

pytestmark = pytest.mark.db

FEED = "/api/v1/scheduled-posts"


def _scheduled(db, user, conn, n: int) -> list:
    posts = []
    for i in range(n):
        post = make_post(db, user, content=f"Post {i}", status="scheduled", social_connection_id=conn.id)
        make_scheduled_post(db, user, post, conn)
        posts.append(post)
    return posts


def _ask_review(client, user, post) -> None:
    r = client.post(f"/api/posts/{post.id}/review-request", headers=auth_headers(user))
    assert r.status_code == 200, r.text


def test_a_scheduled_row_carries_its_posts_client_review(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    reviewed, plain = _scheduled(db, user, conn, 2)
    _ask_review(client, user, reviewed)

    r = client.get(FEED, headers=auth_headers(user))

    assert r.status_code == 200, r.text
    rows = {row["post_id"]: row for row in r.json()["scheduled_posts"]}
    assert rows[str(reviewed.id)]["client_review"] == {"status": "waiting", "changed_since": False, "decided_at": None}
    assert rows[str(plain.id)]["client_review"] is None


def test_twenty_rows_read_their_reviews_in_one_query(client, db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user)
    posts = _scheduled(db, user, conn, 20)
    for post in posts[:3]:
        _ask_review(client, user, post)

    fingerprinted: list = []
    real = snapshots.fingerprint
    monkeypatch.setattr(snapshots, "fingerprint", lambda db_, post, *rest: fingerprinted.append(post.id) or real(db_, post, *rest))
    review_selects: list = []

    def grab(_conn, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("SELECT") and "post_review_requests" in statement:
            review_selects.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", grab)
    try:
        r = client.get(FEED, headers=auth_headers(user))
    finally:
        event.remove(engine, "before_cursor_execute", grab)

    assert r.status_code == 200, r.text
    rows = r.json()["scheduled_posts"]
    assert len(rows) == 20
    assert sum(row["client_review"] is not None for row in rows) == 3
    assert len(review_selects) == 1
    assert sorted(map(str, fingerprinted)) == sorted(str(p.id) for p in posts[:3])
