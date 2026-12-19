"""A stale composer's mode change or removal acts only on what it read.

Every update entry the composer sends carries its read of the row, a mode-only
one too, and a removal carries it in ``expect_removed`` beside ``remove_ids``.
Checked under the plan's locks: a row moved, re-timed or re-armed in another
tab since refuses the whole plan (409 ``delivery_changed``), nothing applied.
``remove_ids`` alone still removes (an old front, the calendar).
"""

import pytest

from app.models.scheduled_post import ScheduledPost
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
    """The fake tokens are never probed: these pin the plan's preconditions."""

    async def _live(db, connections):
        return None

    monkeypatch.setattr("app.services.schedule_token_check._verify_live", _live)


def _read(db, row_id) -> ScheduledPost | None:
    db.expire_all()
    return db.get(ScheduledPost, row_id)


def _put(client, token, post, body):
    return client.put(
        f"/api/v1/scheduled-posts/plans/{post.id}", headers=_headers(token), json=body
    )


def _rows_for(db, post, connection) -> list[ScheduledPost]:
    db.expire_all()
    return (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.social_connection_id == connection.id,
        )
        .all()
    )


class TestModeChange:
    def test_a_mode_change_of_a_delivery_moved_since_refuses_the_whole_plan(
        self, client, db, user_token, test_user, test_post, connections
    ):
        read_at, moved_to = _future(24), _future(96)
        # Tab A read it pending at read_at; tab B moved it to moved_to.
        row = _row(db, test_user, test_post, connections[0], scheduled_at=moved_to)
        resp = _put(client, user_token, test_post, {
            "create": [{
                "social_connection_id": str(connections[1].id),
                "scheduled_at": _future(30).isoformat(),
                "mode": "auto",
            }],
            "update": [{
                "scheduled_post_id": str(row.id),
                "mode": "reminder",
                "expect_status": "pending",
                "expect_scheduled_at": read_at.isoformat(),
            }],
        })
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "delivery_changed"
        kept = _read(db, row.id)
        assert kept.mode == "auto" and kept.scheduled_at == moved_to
        assert _rows_for(db, test_post, connections[1]) == []

    def test_a_mode_change_goes_through_while_its_read_holds(
        self, client, db, user_token, test_user, test_post, connections
    ):
        at = _future(24)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=at)
        resp = _put(client, user_token, test_post, {
            "update": [{
                "scheduled_post_id": str(row.id),
                "mode": "reminder",
                "expect_status": "pending",
                "expect_scheduled_at": at.isoformat(),
            }],
        })
        assert resp.status_code == 200, resp.text
        assert _read(db, row.id).mode == "reminder"


class TestRemoval:
    def test_a_removal_of_a_delivery_changed_since_is_refused_and_kept(
        self, client, db, user_token, test_user, test_post, connections
    ):
        read_at, elsewhere = _future(24), _future(96)
        # Tab A read it failed at read_at; since then it was retried at
        # another time (failed again there), and the other was re-armed.
        failed_again = _row(
            db, test_user, test_post, connections[0], scheduled_at=elsewhere, status="failed"
        )
        rearmed = _row(db, test_user, test_post, connections[1], scheduled_at=elsewhere)
        for row in (failed_again, rearmed):
            resp = _put(client, user_token, test_post, {
                "remove_ids": [str(row.id)],
                "expect_removed": [{
                    "scheduled_post_id": str(row.id),
                    "expect_status": "failed",
                    "expect_scheduled_at": read_at.isoformat(),
                }],
            })
            assert resp.status_code == 409, resp.text
            assert resp.json()["code"] == "delivery_changed"
        assert _read(db, failed_again.id).status == "failed"
        kept = _read(db, rearmed.id)
        assert kept is not None and kept.status == "pending" and kept.scheduled_at == elsewhere

    def test_one_stale_removal_applies_nothing_else_in_the_plan(
        self, client, db, user_token, test_user, test_post, connections
    ):
        read_at = _future(24)
        stale = _row(db, test_user, test_post, connections[0], scheduled_at=_future(96), status="cancelled")
        fine = _row(db, test_user, test_post, connections[1], scheduled_at=read_at, status="failed")
        resp = _put(client, user_token, test_post, {
            "remove_ids": [str(stale.id), str(fine.id)],
            "expect_removed": [
                {"scheduled_post_id": str(r.id), "expect_status": r.status,
                 "expect_scheduled_at": read_at.isoformat()}
                for r in (stale, fine)
            ],
        })
        assert resp.status_code == 409, resp.text
        assert _read(db, stale.id) is not None
        assert _read(db, fine.id) is not None

    def test_a_removal_goes_through_while_its_read_holds(
        self, client, db, user_token, test_user, test_post, connections
    ):
        at = _future(24)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=at, status="failed")
        resp = _put(client, user_token, test_post, {
            "remove_ids": [str(row.id)],
            "expect_removed": [{
                "scheduled_post_id": str(row.id),
                "expect_status": "failed",
                "expect_scheduled_at": at.isoformat(),
            }],
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["removed_ids"] == [str(row.id)]
        assert _read(db, row.id) is None

    def test_remove_ids_alone_still_removes(
        self, client, db, user_token, test_user, test_post, connections
    ):
        """An old front, the calendar: no expectations, as before."""
        row = _row(db, test_user, test_post, connections[0], scheduled_at=_future(24), status="cancelled")
        resp = _put(client, user_token, test_post, {"remove_ids": [str(row.id)]})
        assert resp.status_code == 200, resp.text
        assert _read(db, row.id) is None

    def test_an_expectation_for_a_row_not_removed_is_rejected(
        self, client, db, user_token, test_user, test_post, connections
    ):
        row = _row(db, test_user, test_post, connections[0], scheduled_at=_future(24), status="failed")
        other = _row(db, test_user, test_post, connections[1], scheduled_at=_future(24), status="failed")
        resp = _put(client, user_token, test_post, {
            "remove_ids": [str(row.id)],
            "expect_removed": [{"scheduled_post_id": str(other.id), "expect_status": "failed"}],
        })
        assert resp.status_code == 422, resp.text
        assert _read(db, row.id) is not None
