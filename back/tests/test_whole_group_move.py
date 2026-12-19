"""A Plan card moves whole or not at all (``expect_whole_group``).

The mover names every delivery its card shows; another one of the post at the
time it moves from (an account added since, one already going out or failed)
refuses the plan (409 ``delivery_changed``) before anything is written. Without
the flag (the calendar) the same plan goes through as before.
"""

from datetime import timedelta

import pytest

from tests.test_calendar_move_preconditions import _read
from tests.test_scheduled_delivery_plan import (  # noqa: F401  (fixtures)
    _future,
    _headers,
    _row,
    connections,
    test_post,
    test_user,
    user_token,
)


@pytest.fixture(autouse=True)
def _no_token_probe(monkeypatch):
    async def _live(db, connections):
        return None

    monkeypatch.setattr("app.services.schedule_token_check._verify_live", _live)


def _move(client, token, post, rows, to, **body):
    return client.put(
        f"/api/v1/scheduled-posts/plans/{post.id}",
        headers=_headers(token),
        json={
            "update": [{
                "scheduled_post_id": str(row.id), "scheduled_at": to.isoformat(),
                "expect_status": "pending", "expect_scheduled_at": row.scheduled_at.isoformat(),
            } for row in rows],
            "keep_approved_copy": True, **body,
        },
    )


@pytest.mark.parametrize("status", ["pending", "publishing", "reminded", "published", "failed"])
def test_an_unnamed_delivery_at_the_source_time_refuses_the_move(
    client, db, user_token, test_user, test_post, connections, status
):
    at = _future(5)
    named = _row(db, test_user, test_post, connections[0], scheduled_at=at)
    other = _row(db, test_user, test_post, connections[1], scheduled_at=at, status=status)
    resp = _move(client, user_token, test_post, [named], _future(9), expect_whole_group=True)
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "delivery_changed"
    assert resp.json()["status"] == status
    assert _read(db, named.id).scheduled_at == at
    assert _read(db, other.id).scheduled_at == at


def test_the_calendar_still_moves_part_of_a_group(
    client, db, user_token, test_user, test_post, connections
):
    at, to = _future(5), _future(9)
    named = _row(db, test_user, test_post, connections[0], scheduled_at=at)
    other = _row(db, test_user, test_post, connections[1], scheduled_at=at)
    assert _move(client, user_token, test_post, [named], to).status_code == 200
    assert _read(db, named.id).scheduled_at == to
    assert _read(db, other.id).scheduled_at == at


def test_the_whole_group_moves_and_comes_back(
    client, db, user_token, test_user, test_post, connections
):
    """A cancelled row at that time and a row at another one are no part of the card."""
    at, to = _future(5), _future(9)
    rows = [_row(db, test_user, test_post, c, scheduled_at=at) for c in connections[:2]]
    cancelled = _row(db, test_user, test_post, connections[2], scheduled_at=at, status="cancelled")
    later = _row(db, test_user, test_post, connections[3], scheduled_at=at + timedelta(hours=1))
    for target in (to, at):
        rows = [_read(db, row.id) for row in rows]
        resp = _move(client, user_token, test_post, rows, target, expect_whole_group=True)
        assert resp.status_code == 200, resp.text
        assert [_read(db, row.id).scheduled_at for row in rows] == [target, target]
    assert _read(db, cancelled.id).status == "cancelled"
    assert _read(db, later.id).scheduled_at == at + timedelta(hours=1)


def test_a_stale_row_of_the_group_refuses_it_whole(
    client, db, user_token, test_user, test_post, connections
):
    at = _future(5)
    rows = [_row(db, test_user, test_post, c, scheduled_at=at) for c in connections[:2]]
    stale = client.put(
        f"/api/v1/scheduled-posts/plans/{test_post.id}",
        headers=_headers(user_token),
        json={
            "update": [
                {"scheduled_post_id": str(row.id), "scheduled_at": _future(9).isoformat(),
                 "expect_status": "pending", "expect_scheduled_at": seen.isoformat()}
                for row, seen in zip(rows, (at, at - timedelta(hours=2)))
            ],
            "keep_approved_copy": True, "expect_whole_group": True,
        },
    )
    assert stale.status_code == 409 and stale.json()["code"] == "delivery_changed"
    assert [_read(db, row.id).scheduled_at for row in rows] == [at, at]
