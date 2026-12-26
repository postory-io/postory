"""peer-tenant isolation on the content surfaces.

Every isolation case here uses `second_user` as the peer tenant.

Every assertion is **404, not 403**: each helper in §94.6 answers a foreign id exactly the
way it answers a nonexistent one, so the status code is not an existence oracle. A test
asserting 403 here would enshrine the leak it is supposed to forbid.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import inspect as sa_inspect

from app.models.post import Post
from tests.factories import auth_headers, make_post
from tests.support.time import NOW


def _snapshot(db, model, row_id) -> dict | None:
    """Every mapped column of a row, re-read from the database."""
    db.expire_all()
    row = db.query(model).filter(model.id == row_id).one_or_none()
    if row is None:
        return None
    return {attr.key: getattr(row, attr.key) for attr in sa_inspect(model).mapper.column_attrs}


# ─── T6 · posts ───────────────────────────────────────────────────────────────


def test_no_post_route_is_served_to_a_peer_tenant(client, db, user, second_user):
    # "scheduled": the one status unschedule would accept, so a lost owner check
    # answers 200 there, never its own 4xx.
    post = make_post(db, second_user, content="B's private draft", status="scheduled")
    post_id = post.id
    headers = auth_headers(user)
    before = _snapshot(db, Post, post_id)

    for method, suffix, body in (
        ("GET", "", None),
        ("PUT", "", {"content": "hijacked by A"}),
        ("PATCH", "/status", {"status": "archived"}),
        ("POST", "/duplicate", None),
        ("POST", "/unschedule", None),
        ("DELETE", "", None),
    ):
        response = client.request(method, f"/api/posts/{post_id}{suffix}", json=body, headers=headers)
        assert response.status_code == 404, (method, suffix)
        assert _snapshot(db, Post, post_id) == before, (method, suffix)

    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


# ─── T7 · the pagination cursor (§94.7 regression) ────────────────────────────


def test_post_list_ignores_a_cursor_pointing_at_another_users_post(
    client, db, user, second_user
):
    for day in range(1, 6):
        make_post(db, user, content=f"A-{day}", event_date=NOW - timedelta(days=day))
    # Older than every one of A's posts: used as a cursor it filters A's page to nothing,
    # which is how the unscoped lookup leaked B's event_date (posts.py:442).
    foreign = make_post(db, second_user, content="B", event_date=NOW - timedelta(days=400))

    unpaged = client.get("/api/posts", headers=auth_headers(user))
    forged = client.get(f"/api/posts?cursor={foreign.id}", headers=auth_headers(user))

    assert forged.status_code == 200
    assert [p["id"] for p in forged.json()["posts"]] == [
        p["id"] for p in unpaged.json()["posts"]
    ]
    assert len(forged.json()["posts"]) == 5
