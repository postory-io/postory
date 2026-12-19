"""The calendar's time-only writes act on what it read (Codex B, D).

* An Undo writes a row back only while it is still where its move left it:
  ``expect_status`` and ``expect_scheduled_at`` are checked under the write's
  delivery lock, and a group's Undo is one plan write — one stale row refuses
  it all (409 ``delivery_changed``), so a group is never split.
* A drag, Reschedule or Retry that would re-arm a row approved in an AI app
  (and so release its approved copy) is refused with 409
  ``approved_copy_review`` when the caller sends ``keep_approved_copy``: the
  owner reviews the copy in the composer first.
"""

from datetime import datetime, timezone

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
    """The fake tokens are never probed: these pin the write's preconditions."""

    async def _live(db, connections):
        return None

    monkeypatch.setattr("app.services.schedule_token_check._verify_live", _live)


def _read(db, row_id) -> ScheduledPost:
    db.expire_all()
    return db.get(ScheduledPost, row_id)


def _approved(db, row: ScheduledPost) -> ScheduledPost:
    row.parts_confirmed_at = datetime.now(timezone.utc)
    row.resolved_parts = [{"text": "approved copy", "media_ids": []}]
    db.commit()
    return row


class TestUndoPreconditions:
    def test_a_group_undo_moves_both_rows_while_both_are_where_the_move_left_them(
        self, client, db, user_token, test_user, test_post, connections
    ):
        moved_to, back_to = _future(5), _future(3)
        a = _row(db, test_user, test_post, connections[0], scheduled_at=moved_to)
        b = _row(db, test_user, test_post, connections[1], scheduled_at=moved_to)
        resp = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "update": [
                    {
                        "scheduled_post_id": str(r.id),
                        "scheduled_at": back_to.isoformat(),
                        "expect_status": "pending",
                        "expect_scheduled_at": moved_to.isoformat(),
                    }
                    for r in (a, b)
                ],
                "keep_approved_copy": True,
            },
        )
        assert resp.status_code == 200, resp.text
        assert _read(db, a.id).scheduled_at == back_to
        assert _read(db, b.id).scheduled_at == back_to

    def test_one_row_cancelled_since_refuses_the_whole_group_undo(
        self, client, db, user_token, test_user, test_post, connections
    ):
        moved_to, back_to = _future(5), _future(3)
        a = _row(db, test_user, test_post, connections[0], scheduled_at=moved_to)
        b = _row(db, test_user, test_post, connections[1], scheduled_at=moved_to, status="cancelled")
        resp = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "update": [
                    {
                        "scheduled_post_id": str(r.id),
                        "scheduled_at": back_to.isoformat(),
                        "expect_status": "pending",
                        "expect_scheduled_at": moved_to.isoformat(),
                    }
                    for r in (a, b)
                ]
            },
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "delivery_changed"
        # Nothing moved, and the cancelled row was not re-armed.
        assert _read(db, a.id).scheduled_at == moved_to
        row_b = _read(db, b.id)
        assert row_b.status == "cancelled" and row_b.scheduled_at == moved_to

    def test_a_row_undo_refuses_a_row_moved_or_cancelled_since(
        self, client, db, user_token, test_user, test_post, connections
    ):
        moved_to, elsewhere, back_to = _future(5), _future(7), _future(3)
        moved = _row(db, test_user, test_post, connections[0], scheduled_at=elsewhere)
        cancelled = _row(db, test_user, test_post, connections[1], scheduled_at=moved_to, status="cancelled")
        for row in (moved, cancelled):
            resp = client.patch(
                f"/api/v1/scheduled-posts/{row.id}",
                headers=_headers(user_token),
                json={
                    "scheduled_at": back_to.isoformat(),
                    "expect_status": "pending",
                    "expect_scheduled_at": moved_to.isoformat(),
                },
            )
            assert resp.status_code == 409, resp.text
            assert resp.json()["code"] == "delivery_changed"
        assert _read(db, moved.id).scheduled_at == elsewhere
        row = _read(db, cancelled.id)
        assert row.status == "cancelled" and row.scheduled_at == moved_to

    def test_a_row_undo_goes_through_while_it_holds(
        self, client, db, user_token, test_user, test_post, connections
    ):
        moved_to, back_to = _future(5), _future(3)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=moved_to)
        resp = client.patch(
            f"/api/v1/scheduled-posts/{row.id}",
            headers=_headers(user_token),
            json={
                "scheduled_at": back_to.isoformat(),
                "expect_status": "pending",
                "expect_scheduled_at": moved_to.isoformat(),
                "keep_approved_copy": True,
            },
        )
        assert resp.status_code == 200, resp.text
        assert _read(db, row.id).scheduled_at == back_to


class TestApprovedCopy:
    def test_a_time_only_retry_of_an_approved_failed_row_asks_for_review(
        self, client, db, user_token, test_user, test_post, connections
    ):
        row = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1), status="failed"))
        resp = client.patch(
            f"/api/v1/scheduled-posts/{row.id}",
            headers=_headers(user_token),
            json={"scheduled_at": _future(2).isoformat(), "keep_approved_copy": True},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "approved_copy_review"
        kept = _read(db, row.id)
        assert kept.status == "failed" and kept.parts_confirmed_at is not None
        assert kept.resolved_parts == [{"text": "approved copy", "media_ids": []}]

    def test_a_group_move_with_an_approved_settled_row_asks_for_review(
        self, client, db, user_token, test_user, test_post, connections
    ):
        row = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1), status="cancelled"))
        resp = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "update": [{"scheduled_post_id": str(row.id), "scheduled_at": _future(2).isoformat()}],
                "keep_approved_copy": True,
            },
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "approved_copy_review"
        kept = _read(db, row.id)
        assert kept.status == "cancelled" and kept.parts_confirmed_at is not None

    def test_a_pending_approved_row_moves_and_keeps_its_copy(
        self, client, db, user_token, test_user, test_post, connections
    ):
        row = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1)))
        to = _future(2)
        resp = client.patch(
            f"/api/v1/scheduled-posts/{row.id}",
            headers=_headers(user_token),
            json={"scheduled_at": to.isoformat(), "keep_approved_copy": True},
        )
        assert resp.status_code == 200, resp.text
        moved = _read(db, row.id)
        assert moved.scheduled_at == to and moved.parts_confirmed_at is not None

    def test_without_the_flag_the_composer_retry_still_releases_as_before(
        self, client, db, user_token, test_user, test_post, connections
    ):
        """The composer shows the copy it sends: its Retry keeps working."""
        row = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1), status="failed"))
        resp = client.patch(
            f"/api/v1/scheduled-posts/{row.id}",
            headers=_headers(user_token),
            json={"scheduled_at": _future(2).isoformat()},
        )
        assert resp.status_code == 200, resp.text
        rearmed = _read(db, row.id)
        assert rearmed.status == "pending" and rearmed.parts_confirmed_at is None
