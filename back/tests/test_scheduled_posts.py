"""Tests for the scheduled posts API.

Covers:
- Creating scheduled posts
- Listing scheduled posts
- Cancelling a scheduled post
- Re-scheduling an archived post (un-archives it)
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.database import SessionLocal
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User


@pytest.fixture(autouse=True)
def _funded(db: Session, test_user: User) -> None:
    """Scheduling costs a credit per delivery on Free, and this file is about
    scheduling mechanics rather than billing — without a balance every case here
    would stop at the credit gate and prove nothing about its own subject."""
    from tests.factories import make_credit_purchase

    make_credit_purchase(db, test_user, credits=100)


@pytest.fixture()
def test_post(db: Session, test_user: User) -> Post:
    """Create a draft post for scheduling."""
    post = Post(
        id=uuid.uuid4(),
        user_id=test_user.id,
        content="test-sched post content",
        status="draft",
    )
    db.add(post)
    db.flush()
    return post


@pytest.fixture()
def test_connection(db: Session, test_user: User) -> SocialConnection:
    """Create a social connection for scheduling."""
    conn = SocialConnection(
        id=uuid.uuid4(),
        user_id=test_user.id,
        platform="threads",
        platform_username=f"sched_{uuid.uuid4().hex[:8]}",
        access_token="fake-token",
    )
    db.add(conn)
    db.flush()
    return conn


class TestCreateScheduledPost:
    def test_create_scheduled_post(
        self,
        client: TestClient,
        user_token: str,
        db: Session,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Creating a scheduled post should return 201, set the row to pending,
        and move the parent post into the 'scheduled' state."""
        future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        resp = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "post_id": str(test_post.id),
                "entries": [
                    {
                        "social_connection_id": str(test_connection.id),
                        "scheduled_at": future_time,
                    }
                ],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["total"] == 1
        sp = data["scheduled_posts"][0]
        assert sp["status"] == "pending"
        assert sp["post_content"] == "test-sched post content"

        db.refresh(test_post)
        assert test_post.status == "scheduled"


class TestListScheduledPosts:
    def test_list_scheduled_posts(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Listing scheduled posts should return at least the one we created."""
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
            status="pending",
        )
        db.add(sp)
        db.commit()

        resp = client.get(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1

    def test_a_window_lists_what_went_out_by_when_it_did(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """The calendar draws a published row at its real time (review
        CALENDAR-03): the window finds it there and not at its plan, in that
        order; any other row, and one with no time recorded, stays at its plan."""
        day = datetime(2026, 7, 10, tzinfo=timezone.utc)
        far = day + timedelta(days=20)
        noon = day + timedelta(hours=12)

        def row(status: str, plan: datetime, out: datetime | None = None) -> str:
            sp = ScheduledPost(
                post_id=test_post.id, social_connection_id=test_connection.id, user_id=test_user.id,
                scheduled_at=plan, published_at=out, status=status,
            )
            db.add(sp)
            db.commit()
            return str(sp.id)

        marked_early = row("published", far, noon + timedelta(hours=1))
        row("published", noon, far)
        crossed_midnight = row("published", day - timedelta(minutes=1), day)
        unrecorded = row("published", noon)
        failed = row("failed", noon + timedelta(hours=2))

        resp = client.get(
            "/api/v1/scheduled-posts/",
            params={"date_from": day.isoformat(), "date_to": (day + timedelta(days=1, seconds=-1)).isoformat()},
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        assert [r["id"] for r in resp.json()["scheduled_posts"]] == [crossed_midnight, unrecorded, marked_early, failed]
        assert resp.json()["total"] == 4

    def test_failed_row_carries_its_code_never_the_raw_error(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Signal 7fbed5: the planner showed ``last_error`` verbatim — the
        platform's own words or ``str(exc)``. The row's code goes out instead
        and the web app words it."""
        raw = "502: upstream said <html>Bad Gateway</html> token=abc"
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="failed",
            failure_code="retries_exhausted",
            last_error=raw,
        )
        db.add(sp)
        db.commit()

        resp = client.get(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        row = next(r for r in resp.json()["scheduled_posts"] if r["id"] == str(sp.id))
        assert row["failure_code"] == "retries_exhausted"
        assert "last_error" not in row
        assert "Bad Gateway" not in resp.text


class TestCancelScheduledPost:
    def test_cancel_scheduled_post(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Cancelling a pending scheduled post should set status to cancelled."""
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
            status="pending",
        )
        db.add(sp)
        db.commit()
        db.refresh(sp)

        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "cancelled"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

    def test_cancel_keeps_parent_post_scheduled(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Cancelling the only pending row keeps the parent post 'scheduled':
        the cancelled row still renders in the Scheduled tab with its chip.
        Only deleting the row drops the post back to draft."""
        test_post.status = "scheduled"
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
            status="pending",
        )
        db.add(sp)
        db.commit()

        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "cancelled"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

        db.refresh(test_post)
        assert test_post.status == "scheduled"

    def test_cancel_during_publish_is_reported_as_best_effort_request(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """A platform call already in flight cannot be reported as cancelled.

        The 202 envelope is deliberately different from an ordinary update so
        clients keep rendering the publishing row and explain the uncertainty.
        """
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            status="publishing",
        )
        db.add(sp)
        db.commit()

        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "cancelled"},
        )

        assert resp.status_code == 202
        body = resp.json()
        assert "cannot be guaranteed" in body["detail"]
        assert body["scheduled_post"]["id"] == str(sp.id)
        assert body["scheduled_post"]["status"] == "publishing"
        assert body["scheduled_post"]["cancel_requested_at"] is not None

        db.refresh(sp)
        assert sp.status == "publishing"
        assert sp.cancel_requested_at is not None


class TestScheduleArchivedPost:
    def test_schedule_archived_post_unarchives_it(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_connection: SocialConnection,
    ):
        """Scheduling an archived post (re-use/repost) should succeed and move it
        into the 'scheduled' state so it re-enters the active queue."""
        archived_post = Post(
            id=uuid.uuid4(),
            user_id=test_user.id,
            content="test-sched archived content",
            status="archived",
        )
        db.add(archived_post)
        db.commit()

        future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        resp = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "post_id": str(archived_post.id),
                "entries": [
                    {
                        "social_connection_id": str(test_connection.id),
                        "scheduled_at": future_time,
                    }
                ],
            },
        )
        assert resp.status_code == 201
        assert resp.json()["scheduled_posts"][0]["status"] == "pending"

        db.refresh(archived_post)
        assert archived_post.status == "scheduled"


class TestReminderMode:
    def test_create_reminder_scheduled_post(
        self,
        client: TestClient,
        user_token: str,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Creating with mode='reminder' returns mode='reminder'; default is 'auto'."""
        future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

        resp = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "post_id": str(test_post.id),
                "mode": "reminder",
                "entries": [
                    {"social_connection_id": str(test_connection.id), "scheduled_at": future_time}
                ],
            },
        )
        assert resp.status_code == 201
        assert resp.json()["scheduled_posts"][0]["mode"] == "reminder"

        resp2 = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "post_id": str(test_post.id),
                "entries": [
                    {"social_connection_id": str(test_connection.id), "scheduled_at": future_time}
                ],
            },
        )
        assert resp2.status_code == 409
        assert "already has an active delivery" in resp2.json()["detail"]

    def test_create_same_mode_is_idempotent_for_active_destination(
        self,
        client: TestClient,
        user_token: str,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        payload = {
            "post_id": str(test_post.id),
            "mode": "reminder",
            "entries": [
                {
                    "social_connection_id": str(test_connection.id),
                    "scheduled_at": future_time,
                }
            ],
        }

        assert client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json=payload,
        ).status_code == 201
        repeated = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json=payload,
        )

        assert repeated.status_code == 201
        assert repeated.json()["scheduled_posts"] == []

    def test_settled_history_does_not_block_a_new_delivery(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """The invariant covers active intent only; historical rows stay intact."""
        historical = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(days=1),
            status="published",
            mode="reminder",
            published_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db.add(historical)
        db.commit()

        future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        resp = client.post(
            "/api/v1/scheduled-posts/",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "post_id": str(test_post.id),
                "mode": "auto",
                "entries": [{
                    "social_connection_id": str(test_connection.id),
                    "scheduled_at": future_time,
                }],
            },
        )

        assert resp.status_code == 201
        assert resp.json()["scheduled_posts"][0]["mode"] == "auto"
        assert db.get(ScheduledPost, historical.id).status == "published"

    def test_mode_change_rejects_another_active_delivery_for_destination(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        reminder = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
            status="pending",
            mode="reminder",
        )
        automatic = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
            status="pending",
            mode="auto",
        )
        db.add_all([reminder, automatic])
        db.commit()

        resp = client.patch(
            f"/api/v1/scheduled-posts/{reminder.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"mode": "auto"},
        )

        assert resp.status_code == 409
        db.refresh(reminder)
        assert reminder.mode == "reminder"

    def test_update_pending_post_mode_reminder_to_auto(
        self,
        client: TestClient,
        db: Session,
        user_token: str,
        test_user: User,
        test_post: Post,
        test_connection: SocialConnection,
    ):
        """Switching the mode on a pending row (reminder -> auto) should persist."""
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
            status="pending",
            mode="reminder",
        )
        db.add(sp)
        db.commit()
        db.refresh(sp)

        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"mode": "auto"},
        )
        assert resp.status_code == 200
        assert resp.json()["mode"] == "auto"

        db.refresh(sp)
        assert sp.mode == "auto"


class TestSkipScheduledPost:
    """Skipping a pending reminder (give up on it) -> status 'skipped'."""

    def _seed(self, db, test_user, test_post, test_connection, *, status, mode):
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=2),
            status=status,
            mode=mode,
        )
        db.add(sp)
        db.commit()
        db.refresh(sp)
        return sp

    def test_skip_pending_reminder(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="pending", mode="reminder",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "skipped"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "skipped"
        db.refresh(sp)
        assert sp.status == "skipped"

    def test_cannot_skip_auto_post(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="pending", mode="auto",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "skipped"},
        )
        assert resp.status_code == 400

    def test_cannot_skip_published(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="published", mode="reminder",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "skipped"},
        )
        assert resp.status_code == 400

    def test_delete_skipped_post(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="skipped", mode="reminder",
        )
        resp = client.delete(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 204

    def test_reschedule_skipped_post_resets_to_pending(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A skipped post can be rescheduled, which revives it as pending."""
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="skipped", mode="reminder",
        )
        new_time = datetime.now(timezone.utc) + timedelta(days=1)
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"scheduled_at": new_time.isoformat()},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "pending"
        db.refresh(sp)
        assert sp.status == "pending"

    def test_mark_pending_reminder_published(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A pending reminder can be marked published (user posted it manually)."""
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="pending", mode="reminder",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "published"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "published"
        db.refresh(sp)
        assert sp.status == "published"
        assert sp.published_at is not None

    def test_cannot_mark_auto_post_published(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """Only reminders are manually marked published; auto posts must dispatch."""
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="pending", mode="auto",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "published"},
        )
        assert resp.status_code == 400

    def test_cannot_mark_already_published(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A non-pending reminder can't be re-marked published."""
        sp = self._seed(
            db, test_user, test_post, test_connection,
            status="skipped", mode="reminder",
        )
        resp = client.patch(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "published"},
        )
        assert resp.status_code == 400


class TestUnschedulePost:
    """POST /posts/{id}/unschedule — the Scheduled-tab 'Move to Drafts' action."""

    def test_unschedule_moves_to_draft_and_drops_rows(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """Unscheduling deletes non-published rows, flips the post to
        draft, and anchors event_date at the dropped schedule time so the draft
        card stays where the user last saw the post."""
        test_post.status = "scheduled"
        when = datetime.now(timezone.utc) + timedelta(hours=2)
        db.add(
            ScheduledPost(
                post_id=test_post.id,
                social_connection_id=test_connection.id,
                user_id=test_user.id,
                scheduled_at=when,
                status="pending",
            )
        )
        db.commit()

        resp = client.post(
            f"/api/posts/{test_post.id}/unschedule",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "draft"

        db.refresh(test_post)
        assert test_post.status == "draft"
        assert test_post.event_date == when
        remaining = (
            db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).count()
        )
        assert remaining == 0

    def test_unschedule_keeps_published_row(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A published row is history — it survives unscheduling; pending rows go."""
        test_post.status = "scheduled"
        db.add(
            ScheduledPost(
                post_id=test_post.id,
                social_connection_id=test_connection.id,
                user_id=test_user.id,
                scheduled_at=datetime.now(timezone.utc) - timedelta(hours=2),
                status="published",
            )
        )
        db.add(
            ScheduledPost(
                post_id=test_post.id,
                social_connection_id=test_connection.id,
                user_id=test_user.id,
                scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
                status="pending",
            )
        )
        db.commit()

        resp = client.post(
            f"/api/posts/{test_post.id}/unschedule",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        # With only a published row left, the post archives instead of going
        # back to draft — draft means zero rows.
        assert resp.json()["status"] == "archived"

        rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).all()
        assert [r.status for r in rows] == ["published"]


class TestDeleteReconcilesPostStatus:
    """Deleting a scheduled row must not strand the parent post in 'scheduled'."""

    def _row(self, db, test_user, test_post, test_connection, *, status):
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status=status,
        )
        db.add(sp)
        return sp

    def test_delete_last_row_moves_post_to_draft(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A 'scheduled' post whose only row is deleted falls back to
        draft, anchored at the removed schedule's time."""
        test_post.status = "scheduled"
        sp = self._row(db, test_user, test_post, test_connection, status="cancelled")
        db.commit()
        db.refresh(sp)
        when = sp.scheduled_at

        resp = client.delete(
            f"/api/v1/scheduled-posts/{sp.id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 204
        db.refresh(test_post)
        assert test_post.status == "draft"
        assert test_post.event_date == when

    def test_delete_one_of_many_keeps_post_scheduled(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """With an active (pending) row left, the post stays 'scheduled'."""
        test_post.status = "scheduled"
        gone = self._row(db, test_user, test_post, test_connection, status="cancelled")
        self._row(db, test_user, test_post, test_connection, status="pending")
        db.commit()
        db.refresh(gone)

        resp = client.delete(
            f"/api/v1/scheduled-posts/{gone.id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 204
        db.refresh(test_post)
        assert test_post.status == "scheduled"


class TestReconcileScheduledStatus:
    """The single source of truth: reconcile_post_scheduled_status."""

    def _row(self, db, test_user, test_post, test_connection, *, status):
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status=status,
        )
        db.add(sp)
        return sp

    def test_failed_only_stays_scheduled(
        self, db, test_user, test_post, test_connection
    ):
        """A failed row is an attention state — keep the post in Scheduled."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        self._row(db, test_user, test_post, test_connection, status="failed")
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id)
        db.refresh(test_post)
        assert changed is False
        assert test_post.status == "scheduled"

    def test_all_cancelled_stays_scheduled(
        self, db, test_user, test_post, test_connection
    ):
        """Cancelled rows keep the post in Scheduled (shown with chips);
        only zero rows demote it."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        self._row(db, test_user, test_post, test_connection, status="cancelled")
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id)
        db.refresh(test_post)
        assert changed is False
        assert test_post.status == "scheduled"

    def test_skipped_only_stays_scheduled(
        self, db, test_user, test_post, test_connection
    ):
        """A skipped reminder row also keeps the post in Scheduled."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        self._row(db, test_user, test_post, test_connection, status="skipped")
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id)
        db.refresh(test_post)
        assert changed is False
        assert test_post.status == "scheduled"

    def test_zero_rows_moves_to_draft(
        self, db, test_user, test_post, test_connection
    ):
        """A 'scheduled' post with no rows at all falls back to draft."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id)
        db.refresh(test_post)
        assert changed is True
        assert test_post.status == "draft"

    def test_published_and_cancelled_archives(
        self, db, test_user, test_post, test_connection
    ):
        """No active row but something published -> archived."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        self._row(db, test_user, test_post, test_connection, status="published")
        self._row(db, test_user, test_post, test_connection, status="cancelled")
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id, lock=True)
        db.refresh(test_post)
        assert changed is True
        assert test_post.status == "archived"

    def test_second_locked_reconcile_converges_without_double_applying(
        self, db, test_user, test_post, test_connection
    ):
        """The FOR UPDATE row-lock is what stops two sibling publishers finishing
        at once from each applying their own verdict: the second caller re-reads
        the post the first one already moved, reports no further change, and
        leaves the same final status."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        self._row(db, test_user, test_post, test_connection, status="published")
        self._row(db, test_user, test_post, test_connection, status="cancelled")
        db.commit()

        rival = SessionLocal()
        try:
            first = reconcile_post_scheduled_status(db, test_post.id, lock=True)
            # The first caller's row-lock is still held by the enclosing
            # transaction here, so this is the contended path.
            second = reconcile_post_scheduled_status(rival, test_post.id, lock=True)
        finally:
            rival.close()

        db.refresh(test_post)
        assert first is True
        assert second is False
        assert test_post.status == "archived"

    def test_locked_reconcile_reports_no_change_for_deleted_post(
        self, db, test_user, test_post, test_connection
    ):
        """The locking SELECT must survive the post vanishing under it — a
        publisher reconciling a post the user deleted mid-flight has nothing to
        lock, and must report no change instead of raising."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "scheduled"
        db.commit()
        post_id = test_post.id
        db.delete(test_post)
        db.commit()

        changed = reconcile_post_scheduled_status(db, post_id, lock=True)

        assert changed is False
        assert db.query(Post).filter(Post.id == post_id).first() is None

    def test_non_scheduled_post_untouched(
        self, db, test_user, test_post, test_connection
    ):
        """A post not in 'scheduled' is never moved by reconcile."""
        from app.services.post_status import reconcile_post_scheduled_status

        test_post.status = "draft"
        self._row(db, test_user, test_post, test_connection, status="cancelled")
        db.commit()

        changed = reconcile_post_scheduled_status(db, test_post.id)
        db.refresh(test_post)
        assert changed is False
        assert test_post.status == "draft"


class TestScheduledTabSelfHeal:
    """Listing the Scheduled tab self-heals stranded 'scheduled' posts."""

    def test_list_scheduled_keeps_cancelled_post(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A 'scheduled' post whose only row is cancelled stays in the
        Scheduled tab — the cancelled chip is its visible state."""
        test_post.status = "scheduled"
        db.add(
            ScheduledPost(
                post_id=test_post.id,
                social_connection_id=test_connection.id,
                user_id=test_user.id,
                scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
                status="cancelled",
            )
        )
        db.commit()

        resp = client.get(
            "/api/posts?status=scheduled",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()["posts"]]
        assert str(test_post.id) in ids

        db.refresh(test_post)
        assert test_post.status == "scheduled"

    def test_list_scheduled_clears_rowless_post(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A 'scheduled' post with zero rows (stranded legacy data) drops out of
        the Scheduled tab (flipped to draft) on the next load."""
        test_post.status = "scheduled"
        db.commit()

        resp = client.get(
            "/api/posts?status=scheduled",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()["posts"]]
        assert str(test_post.id) not in ids

        db.refresh(test_post)
        assert test_post.status == "draft"

    def test_status_patch_to_draft_clears_rows(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """PATCH /posts/{id}/status to draft deletes leftover schedule rows so a
        draft post never carries cancelled cards onto the calendar, and anchors
        event_date at the dropped schedule time."""
        test_post.status = "scheduled"
        when = datetime.now(timezone.utc) - timedelta(hours=1)
        db.add(
            ScheduledPost(
                post_id=test_post.id,
                social_connection_id=test_connection.id,
                user_id=test_user.id,
                scheduled_at=when,
                status="cancelled",
            )
        )
        db.commit()

        resp = client.patch(
            f"/api/posts/{test_post.id}/status",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "draft"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "draft"

        remaining = (
            db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).count()
        )
        assert remaining == 0
        db.refresh(test_post)
        assert test_post.event_date == when

    def test_status_patch_to_archived_cancels_live_rows(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """Archiving a post takes it out of the queue: pending/reminded/failed
        rows become cancelled (nothing under an archived post may still fire or
        be counted by the Scheduled badge), while settled rows stay as history."""
        test_post.status = "scheduled"
        base = datetime.now(timezone.utc)
        rows = {}
        for i, row_status in enumerate(("pending", "reminded", "failed", "published", "skipped")):
            conn = SocialConnection(
                id=uuid.uuid4(),
                user_id=test_user.id,
                platform="threads",
                platform_username=f"arch_{uuid.uuid4().hex[:8]}",
                access_token="fake-token",
            )
            db.add(conn)
            db.flush()
            sp = ScheduledPost(
                post_id=test_post.id,
                social_connection_id=conn.id,
                user_id=test_user.id,
                scheduled_at=base + timedelta(hours=i),
                status=row_status,
                last_error="boom" if row_status == "failed" else None,
                next_retry_at=base if row_status == "failed" else None,
            )
            db.add(sp)
            rows[row_status] = sp
        db.commit()

        resp = client.patch(
            f"/api/posts/{test_post.id}/status",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "archived"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "archived"

        for sp in rows.values():
            db.refresh(sp)
        assert rows["pending"].status == "cancelled"
        assert rows["reminded"].status == "cancelled"
        assert rows["failed"].status == "cancelled"
        assert rows["failed"].next_retry_at is None
        # The failure reason is history the user may still want to read.
        assert rows["failed"].last_error == "boom"
        assert rows["published"].status == "published"
        assert rows["skipped"].status == "skipped"

        # The badge's source of truth no longer sees anything live.
        failed = client.get(
            "/api/v1/scheduled-posts/status/failed",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert failed.json()["total"] == 0

    def test_status_patch_to_archived_refuses_mid_publish(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A row mid-publish can't be stopped safely, so the archive is refused
        and nothing about the post or its rows changes."""
        test_post.status = "scheduled"
        sp = ScheduledPost(
            post_id=test_post.id,
            social_connection_id=test_connection.id,
            user_id=test_user.id,
            scheduled_at=datetime.now(timezone.utc),
            status="publishing",
        )
        db.add(sp)
        db.commit()

        resp = client.patch(
            f"/api/posts/{test_post.id}/status",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"status": "archived"},
        )
        assert resp.status_code == 409

        db.refresh(sp)
        db.refresh(test_post)
        assert sp.status == "publishing"
        assert test_post.status == "scheduled"

    def test_counts_only_see_posts_still_scheduled(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """The badge counts rows whose parent post is still in the Scheduled
        tab — a row stranded under an archived/draft post never counts."""
        test_post.status = "scheduled"
        stranded = Post(
            id=uuid.uuid4(), user_id=test_user.id, content="stranded", status="archived"
        )
        db.add(stranded)
        db.flush()
        now = datetime.now(timezone.utc)
        rows = [
            ScheduledPost(post_id=test_post.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="pending"),
            ScheduledPost(post_id=test_post.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="failed"),
            ScheduledPost(post_id=test_post.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="published"),
            ScheduledPost(post_id=stranded.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="failed"),
        ]
        db.add_all(rows)
        db.commit()

        resp = client.get(
            "/api/v1/scheduled-posts/counts",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["pending"] == 1
        assert body["failed"] == 1
        assert body["publishing"] == 0
        assert body["posts"] == 1
        # The list's tabs: one post with a row still to go and a live failure sits on both.
        assert body["waiting_posts"] == 1 and body["failed_posts"] == 1

        # A post whose only row is a reminder already sent is no badge post.
        reminded_only = Post(
            id=uuid.uuid4(), user_id=test_user.id, content="nudged", status="scheduled"
        )
        db.add(reminded_only)
        db.flush()
        db.add(ScheduledPost(post_id=reminded_only.id, social_connection_id=test_connection.id,
                             user_id=test_user.id, scheduled_at=now, status="reminded", mode="reminder"))
        db.commit()
        body = client.get(
            "/api/v1/scheduled-posts/counts",
            headers={"Authorization": f"Bearer {user_token}"},
        ).json()
        assert body["reminded"] == 1
        assert body["posts"] == 1

        other = client.get(
            f"/api/v1/scheduled-posts/counts?connection_id={uuid.uuid4()}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert other.json() == {
            "pending": 0, "publishing": 0, "reminded": 0, "failed": 0, "posts": 0,
            "waiting_posts": 0, "failed_posts": 0,
        }

    def test_list_rows_by_post_ids(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """`post_ids` returns exactly the listed posts' rows; an empty or
        malformed list returns nothing rather than everything."""
        other_post = Post(
            id=uuid.uuid4(), user_id=test_user.id, content="other", status="scheduled"
        )
        db.add(other_post)
        db.flush()
        now = datetime.now(timezone.utc)
        db.add_all([
            ScheduledPost(post_id=test_post.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="pending"),
            ScheduledPost(post_id=other_post.id, social_connection_id=test_connection.id,
                          user_id=test_user.id, scheduled_at=now, status="pending"),
        ])
        db.commit()
        headers = {"Authorization": f"Bearer {user_token}"}

        resp = client.get(
            f"/api/v1/scheduled-posts/?post_ids={test_post.id},not-a-uuid,",
            headers=headers,
        )
        assert resp.status_code == 200
        assert [r["post_id"] for r in resp.json()["scheduled_posts"]] == [str(test_post.id)]

        empty = client.get("/api/v1/scheduled-posts/?post_ids=", headers=headers)
        assert empty.json()["scheduled_posts"] == []
        assert empty.json()["total"] == 0

    def test_list_posts_carries_delivery_history(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """An archived post reports every account it really went to — a
        published schedule row and a successful direct publish alike — so the
        card can keep reading as a multi-account post. Failed / pending rows and
        failed direct publishes are not deliveries."""
        from app.models.publish_task import PublishTask

        other = SocialConnection(
            id=uuid.uuid4(),
            user_id=test_user.id,
            platform="x",
            platform_username=f"hist_{uuid.uuid4().hex[:8]}",
            access_token="fake-token",
        )
        third = SocialConnection(
            id=uuid.uuid4(),
            user_id=test_user.id,
            platform="bluesky",
            platform_username=f"hist_{uuid.uuid4().hex[:8]}",
            access_token="fake-token",
        )
        db.add_all([other, third])
        db.flush()
        now = datetime.now(timezone.utc)
        test_post.status = "archived"
        db.add_all(
            [
                ScheduledPost(
                    post_id=test_post.id,
                    social_connection_id=test_connection.id,
                    user_id=test_user.id,
                    scheduled_at=now - timedelta(days=1),
                    status="published",
                    published_at=now - timedelta(days=1),
                ),
                ScheduledPost(
                    post_id=test_post.id,
                    social_connection_id=third.id,
                    user_id=test_user.id,
                    scheduled_at=now - timedelta(hours=1),
                    status="failed",
                ),
                PublishTask(
                    user_id=test_user.id,
                    post_id=test_post.id,
                    social_connection_id=other.id,
                    platform="x",
                    status="success",
                ),
                PublishTask(
                    user_id=test_user.id,
                    post_id=test_post.id,
                    social_connection_id=third.id,
                    platform="bluesky",
                    status="failed",
                ),
            ]
        )
        db.commit()

        # A post that went out lists under All (and Published), never the
        # Archive, which holds only posts archived by hand.
        archive = client.get(
            "/api/posts?status=archived",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert str(test_post.id) not in {p["id"] for p in archive.json()["posts"]}
        resp = client.get(
            "/api/posts?status=all",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert resp.status_code == 200
        match = [p for p in resp.json()["posts"] if p["id"] == str(test_post.id)]
        assert len(match) == 1
        assert set(match[0]["delivered_connection_ids"]) == {
            str(test_connection.id),
            str(other.id),
        }

        single = client.get(
            f"/api/posts/{test_post.id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert set(single.json()["delivered_connection_ids"]) == {
            str(test_connection.id),
            str(other.id),
        }

    def test_list_posts_names_the_accounts_a_publish_is_still_out_to(
        self, client, db, user_token, test_user, test_post, test_connection
    ):
        """A thread draft still publishing (part 1 out, part 2 waiting) kept
        Post to and Edit & Schedule on the Drafts page, which the server refuses (409).
        The list and the single post name the accounts a Publish now still holds;
        a settled one is no longer named."""
        from app.models.publish_task import PublishTask

        task = PublishTask(user_id=test_user.id, post_id=test_post.id, social_connection_id=test_connection.id,
                           platform="threads", status="publishing", published_part_count=1)
        db.add(task)
        db.commit()
        headers = {"Authorization": f"Bearer {user_token}"}

        listed = [p for p in client.get("/api/posts?status=draft", headers=headers).json()["posts"]
                  if p["id"] == str(test_post.id)]
        assert listed[0]["publishing_connection_ids"] == [str(test_connection.id)]
        single = client.get(f"/api/posts/{test_post.id}", headers=headers).json()
        assert single["publishing_connection_ids"] == [str(test_connection.id)]

        task.status = "success"
        db.commit()
        single = client.get(f"/api/posts/{test_post.id}", headers=headers).json()
        assert single["publishing_connection_ids"] == []
