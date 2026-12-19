"""Tenant isolation across scheduling and calendar.

Every case has the same shape: user **B** (``second_user``) owns the row, user **A**
sends the request. The expected answer is **404, never 403** — a peer's row has to be
indistinguishable from one that never existed, otherwise the status code itself is an
existence oracle.

``second_user`` is used on purpose and ``admin`` never is: admins deliberately cross
tenants on several code paths, so standing an admin in for "the other user" inverts the
assertion silently (§94.12/H2).

Each case is also built so that deleting the ownership filter it targets makes the
request *succeed* (200/201/204) rather than fail differently — a peer row whose status
already blocks the mutation would turn a missing owner check into a 400 and the test
would stay green for the wrong reason.
"""

from __future__ import annotations

from datetime import timedelta

from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    auth_headers,
    make_connection,
    make_post,
    make_scheduled_post,
)
from tests.support.time import NOW, freeze

# ─────────────────────────────────────────────────────────────────────────────
# /api/v1/scheduled-posts
# ─────────────────────────────────────────────────────────────────────────────


def _peer_delivery(db, peer, *, status: str = "pending") -> ScheduledPost:
    """A scheduled delivery fully owned by B: post, connection and schedule row."""
    connection = make_connection(db, peer)
    post = make_post(db, peer, status="scheduled")
    return make_scheduled_post(db, peer, post, connection, status=status)


def test_scheduled_post_patch_by_peer_returns_404(client, db, user, as_user, second_user):
    delivery = _peer_delivery(db, second_user)

    response = client.patch(
        f"/api/v1/scheduled-posts/{delivery.id}",
        json={"status": "cancelled"},
        headers=as_user,
    )

    assert response.status_code == 404


def test_scheduled_post_delete_by_peer_returns_404(client, db, user, as_user, second_user):
    delivery = _peer_delivery(db, second_user, status="cancelled")

    response = client.delete(
        f"/api/v1/scheduled-posts/{delivery.id}", headers=as_user
    )

    assert response.status_code == 404


def test_scheduled_post_publish_now_by_peer_returns_404(
    client, db, user, as_user, second_user
):
    delivery = _peer_delivery(db, second_user)

    response = client.post(
        f"/api/v1/scheduled-posts/{delivery.id}/publish-now", headers=as_user
    )

    assert response.status_code == 404


def test_scheduled_post_publish_now_by_peer_leaves_status_unchanged(
    client, db, user, as_user, second_user
):
    delivery = _peer_delivery(db, second_user)

    client.post(f"/api/v1/scheduled-posts/{delivery.id}/publish-now", headers=as_user)

    db.expire(delivery)
    assert delivery.status == "pending"


def test_delivery_plan_put_by_peer_returns_404(client, db, user, second_user):
    peer_post = make_post(db, second_user, status="scheduled")
    own_connection = make_connection(db, user)

    with freeze():
        # Minted inside the frozen clock: a token issued at the real time is
        # from the future at NOW and answers 401 before the ownership check.
        as_user = auth_headers(user)
        response = client.put(
            f"/api/v1/scheduled-posts/plans/{peer_post.id}",
            json={
                "create": [
                    {
                        "social_connection_id": str(own_connection.id),
                        "scheduled_at": (NOW + timedelta(days=1)).isoformat(),
                    }
                ]
            },
            headers=as_user,
        )

    assert response.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# /api/v1/calendar
# ─────────────────────────────────────────────────────────────────────────────

def test_published_feed_scoped_to_peer_connection_returns_404(
    client, db, as_user, second_user
):
    """A asks for the Published feed of B's account: refused as unknown."""
    peer_connection = make_connection(db, second_user)

    response = client.get(
        "/api/v1/calendar/history/publications",
        params={"social_connection_id": str(peer_connection.id)},
        headers=as_user,
    )

    assert response.status_code == 404
