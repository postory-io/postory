"""Every calendar write acts on the row it read (Codex).

* A move, Quick Reschedule or Retry sends the row's observed status and time;
  a row cancelled, moved or claimed since is refused (409 ``delivery_changed``)
  before any branch writes — a cancel branch too.
* Any re-arm refuses a second active row on the same (post, account).
* The calendar's Publish now never releases the copy approved in an AI app.
* A draft's move and Undo carry its observed date; Move to Drafts carries the
  delivery ids the user confirmed dropping.
"""

import uuid
from datetime import timedelta

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.test_calendar_move_preconditions import _approved, _read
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


def _patch(client, token, row, **body):
    for key, value in list(body.items()):
        if hasattr(value, "isoformat"):
            body[key] = value.isoformat()
    return client.patch(f"/api/v1/scheduled-posts/{row.id}", headers=_headers(token), json=body)


class TestObservedRead:
    def test_a_retry_of_a_failure_cancelled_since_does_not_rearm_it(
        self, client, db, user_token, test_user, test_post, connections
    ):
        seen_at = _future(1)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=seen_at, status="cancelled")
        resp = _patch(
            client, user_token, row,
            scheduled_at=_future(2), expect_status="failed", expect_scheduled_at=seen_at,
            keep_approved_copy=True,
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "delivery_changed"
        assert _read(db, row.id).status == "cancelled"

    def test_a_move_of_a_row_retimed_since_is_refused(
        self, client, db, user_token, test_user, test_post, connections
    ):
        seen_at, now_at = _future(1), _future(4)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=now_at)
        resp = _patch(
            client, user_token, row,
            scheduled_at=_future(2), expect_status="pending", expect_scheduled_at=seen_at,
        )
        assert resp.status_code == 409
        assert _read(db, row.id).scheduled_at == now_at

    def test_the_cancel_branches_check_the_read_first(
        self, client, db, user_token, test_user, test_post, connections
    ):
        """return_to_draft and a mid-publish cancel used to run before the check."""
        failed = _row(db, test_user, test_post, connections[0], scheduled_at=_future(1), status="failed")
        publishing = _row(db, test_user, test_post, connections[1], scheduled_at=_future(1), status="publishing")
        resp = _patch(
            client, user_token, failed,
            status="cancelled", return_to_draft=True, expect_status="pending",
        )
        assert resp.status_code == 409, resp.text
        resp = _patch(client, user_token, publishing, status="cancelled", expect_status="pending")
        assert resp.status_code == 409, resp.text
        assert _read(db, failed.id).status == "failed"
        assert _read(db, publishing.id).status == "publishing"

    def test_a_move_that_still_holds_goes_through(
        self, client, db, user_token, test_user, test_post, connections
    ):
        seen_at, to = _future(1), _future(2)
        row = _row(db, test_user, test_post, connections[0], scheduled_at=seen_at, status="failed")
        resp = _patch(
            client, user_token, row,
            scheduled_at=to, expect_status="failed", expect_scheduled_at=seen_at, keep_approved_copy=True,
        )
        assert resp.status_code == 200, resp.text
        moved = _read(db, row.id)
        assert moved.status == "pending" and moved.scheduled_at == to


class TestOneActiveRowPerAccount:
    def test_dragging_the_old_cancelled_row_beside_a_new_one_is_refused(
        self, client, db, user_token, test_user, test_post, connections
    ):
        """Cancel X, schedule X again for Friday, drag the old X row to Thursday."""
        old = _row(db, test_user, test_post, connections[0], scheduled_at=_future(24), status="cancelled")
        new = _row(db, test_user, test_post, connections[0], scheduled_at=_future(48))
        resp = _patch(client, user_token, old, scheduled_at=_future(30), keep_approved_copy=True)
        assert resp.status_code == 409, resp.text
        assert _read(db, old.id).status == "cancelled"
        assert _read(db, new.id).status == "pending"

    def test_the_plan_refuses_the_same_rearm(
        self, client, db, user_token, test_user, test_post, connections
    ):
        old = _row(db, test_user, test_post, connections[0], scheduled_at=_future(24), status="cancelled")
        _row(db, test_user, test_post, connections[0], scheduled_at=_future(48))
        resp = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "update": [{"scheduled_post_id": str(old.id), "scheduled_at": _future(30).isoformat()}],
                "keep_approved_copy": True,
            },
        )
        assert resp.status_code == 409, resp.text
        assert _read(db, old.id).status == "cancelled"

    def test_an_approved_retry_beside_a_pending_row_is_refused_not_reviewed(
        self, client, db, user_token, test_user, test_post, connections
    ):
        """The review opens the composer on the account, which would focus the other row."""
        failed = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1), status="failed"))
        _row(db, test_user, test_post, connections[0], scheduled_at=_future(48))
        resp = _patch(client, user_token, failed, scheduled_at=_future(2), keep_approved_copy=True)
        assert resp.status_code == 409, resp.text
        assert resp.json().get("code") != "approved_copy_review"
        assert _read(db, failed.id).parts_confirmed_at is not None


class TestPublishNowKeepsApprovedCopy:
    def test_the_calendar_publish_now_asks_for_review(
        self, client, db, user_token, test_user, test_post, connections, monkeypatch
    ):
        monkeypatch.setattr("app.services.delivery_rearm.gate_publish_now", lambda db, user, sp: None)
        row = _approved(db, _row(db, test_user, test_post, connections[0], scheduled_at=_future(1)))
        resp = client.post(
            f"/api/v1/scheduled-posts/{row.id}/publish-now?keep_approved_copy=true",
            headers=_headers(user_token),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "approved_copy_review"
        kept = _read(db, row.id)
        assert kept.status == "pending" and kept.parts_confirmed_at is not None
        assert kept.resolved_parts == [{"text": "approved copy", "media_ids": []}]


@pytest.fixture()
def draft(db, test_user, connections) -> Post:
    post = Post(
        id=uuid.uuid4(),
        user_id=test_user.id,
        content="draft",
        status="draft",
        social_connection_id=connections[0].id,
        event_date=_future(5),
    )
    db.add(post)
    db.commit()
    return post


class TestDrafts:
    def test_a_draft_undo_refuses_a_date_moved_since(self, client, db, user_token, draft):
        seen = draft.event_date - timedelta(hours=1)
        resp = client.put(
            f"/api/posts/{draft.id}",
            headers=_headers(user_token),
            json={
                "event_date": _future(9).isoformat(),
                "expect_status": "draft",
                "expect_event_date": seen.isoformat(),
            },
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "post_changed"

    def test_a_draft_move_with_its_date_as_read_goes_through(self, client, db, user_token, draft):
        to = _future(9)
        resp = client.put(
            f"/api/posts/{draft.id}",
            headers=_headers(user_token),
            json={
                "event_date": to.isoformat(),
                "expect_status": "draft",
                # A browser's Date carries milliseconds only.
                "expect_event_date": draft.event_date.isoformat(timespec="milliseconds"),
            },
        )
        assert resp.status_code == 200, resp.text
        db.expire_all()
        assert db.get(Post, draft.id).event_date == to


class TestMoveToDraftsAndRemove:
    def test_move_to_drafts_refuses_a_sibling_scheduled_after_the_read(
        self, client, db, user_token, test_user, test_post, connections
    ):
        seen = _row(db, test_user, test_post, connections[0], scheduled_at=_future(1))
        later = _row(db, test_user, test_post, connections[1], scheduled_at=_future(2))
        resp = client.post(
            f"/api/posts/{test_post.id}/unschedule",
            headers=_headers(user_token),
            json={"expect_delivery_ids": [str(seen.id)]},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "delivery_changed"
        assert _read(db, seen.id) is not None and _read(db, later.id) is not None

    def test_move_to_drafts_with_the_confirmed_set_goes_through(
        self, client, db, user_token, test_user, test_post, connections
    ):
        a = _row(db, test_user, test_post, connections[0], scheduled_at=_future(1))
        b = _row(db, test_user, test_post, connections[1], scheduled_at=_future(2), status="failed")
        resp = client.post(
            f"/api/posts/{test_post.id}/unschedule",
            headers=_headers(user_token),
            json={"expect_delivery_ids": [str(a.id), str(b.id)]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "draft"
        db.expire_all()
        assert db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).count() == 0

    def test_remove_rereads_the_row_and_refuses_one_retried_since(
        self, client, db, user_token, test_user, test_post, connections
    ):
        row = _row(db, test_user, test_post, connections[0], scheduled_at=_future(1))
        resp = client.delete(f"/api/v1/scheduled-posts/{row.id}", headers=_headers(user_token))
        assert resp.status_code == 400, resp.text
        assert _read(db, row.id) is not None
