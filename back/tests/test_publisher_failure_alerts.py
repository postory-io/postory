"""Every terminal scheduled-delivery failure has to reach the user.

Three branches of ``publish_scheduled_post`` returned before the platform was
even called — connection gone, out of publish credits, unsupported platform —
and each one just set ``status='failed'`` and returned. No bell row, no Telegram,
no email, no ``post_published(success=False)``: a post that never went out for
want of 3 credits was invisible to anyone who was not looking at the app, while a
comment in the code claimed they got "the standard publish-failure notification".

Also covers the two shared rules those branches exposed: a post leaves Scheduled
only once the whole post has gone out, and a direct publish's alert is keyed to
the attempt so a second Publish now is not silently swallowed.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.services import post_status
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_x_connection,
)


@pytest.fixture()
def captured(monkeypatch):
    """Keep the alert's own logic real; only stub the outbound channels."""
    import app.tasks.publisher as publisher

    sent: dict = {"telegram": [], "email": [], "events": []}
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *a, **kw: sent["telegram"].append(a),
    )
    monkeypatch.setattr(
        "app.services.publish_failure_alert._deliver_email",
        lambda *a, **kw: sent["email"].append(a) or True,
    )
    monkeypatch.setattr(
        publisher.outcomes, "capture_post_published", lambda **kw: sent["events"].append(kw)
    )
    return sent


def _alerts(db, user) -> list[Notification]:
    return (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.type == "post_failed")
        .all()
    )


def _publishing_row(db, user, *, connection=None, **kw) -> ScheduledPost:
    conn = connection or make_x_connection(db, user, platform_username="tester")
    post = make_post(
        db, user, content="ready to go", status="scheduled",
        social_connection_id=conn.id,
    )
    return make_scheduled_post(
        db, user, post, conn,
        scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        status="publishing",
        **kw,
    )


class TestSilentEarlyReturns:
    def test_unsupported_platform_alerts(self, db, test_user, captured):
        import app.tasks.publisher as publisher

        make_credit_purchase(db, test_user, credits=20)
        conn = make_x_connection(db, test_user, platform_username="tester")
        sp = _publishing_row(db, test_user, connection=conn)
        conn.platform = "myspace"
        db.commit()

        result = publisher.publish_scheduled_post.apply(args=[str(sp.id)]).get()

        assert "unsupported platform" in result["detail"]
        rows = _alerts(db, test_user)
        assert len(rows) == 1
        assert rows[0].data["cta"] == f"/calendar?view=list&focus={sp.post_id}"

    def test_helper_alerts_when_the_connection_is_gone(self, db, test_user, captured):
        """``social_connection_id`` is NOT NULL + FK, so the branch is only
        reachable through a race — but it must still be announced, and the copy
        must not leak a raw ``None`` platform."""
        import app.tasks.publisher as publisher

        sp = _publishing_row(db, test_user)
        db.commit()

        publisher.notify_scheduled_failure(
            db, sp, None, error="Social connection not found", duration_ms=1
        )

        rows = _alerts(db, test_user)
        assert len(rows) == 1
        assert "None" not in rows[0].title
        assert rows[0].data["cta"] == f"/calendar?view=list&focus={sp.post_id}"

    def test_thread_failed_mid_chain_says_how_many_parts_went_live(
        self, db, test_user, captured
    ):
        import app.tasks.publisher as publisher

        conn = make_x_connection(db, test_user, platform_username="tester")
        sp = _publishing_row(
            db, test_user, connection=conn,
            resolved_parts=[{"text": t, "media_ids": []} for t in ("a", "b", "c")],
            published_part_count=1, platform_post_id="id1", platform_post_ids=["id1"],
        )
        db.commit()

        publisher.notify_scheduled_failure(db, sp, conn, error="boom", duration_ms=1)

        rows = _alerts(db, test_user)
        assert len(rows) == 1
        assert "1 of 3 parts were published." in rows[0].body


class TestArchiveWaitsForEveryDelivery:
    """A post scheduled to two accounts stays in Scheduled until the last row
    lands; the first delivery must not archive it."""

    def _setup(self, db, user, *, second_row: bool):
        make_credit_purchase(db, user, credits=20)
        conn = make_x_connection(db, user, platform_username="a")
        post = make_post(
            db, user, content="two accounts", status="scheduled",
            social_connection_id=conn.id,
        )
        row = make_scheduled_post(
            db, user, post, conn,
            scheduled_at=datetime.now(timezone.utc), status="publishing",
        )
        if second_row:
            make_scheduled_post(
                db, user, post, conn,
                scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2),
                status="pending",
            )
        db.commit()
        return post, row

    @staticmethod
    def _fake_x(monkeypatch):
        async def fake_publish_to_x(**kwargs):
            return {"tweet_id": "id1", "permalink": "https://x.com/a/status/id1"}

        monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)

    def test_sibling_still_pending_keeps_the_post_scheduled(
        self, db, test_user, captured, monkeypatch
    ):
        import app.tasks.publisher as publisher

        post, row = self._setup(db, test_user, second_row=True)
        self._fake_x(monkeypatch)

        publisher.publish_scheduled_post.apply(args=[str(row.id)])

        db.expire_all()
        assert post_status.has_active_delivery(db, post.id, test_user.id) is True
        db.refresh(post)
        assert post.status == "scheduled"

    def test_last_delivery_archives_the_post(
        self, db, test_user, captured, monkeypatch
    ):
        import app.tasks.publisher as publisher

        post, row = self._setup(db, test_user, second_row=False)
        self._fake_x(monkeypatch)

        publisher.publish_scheduled_post.apply(args=[str(row.id)])

        db.expire_all()
        assert post_status.has_active_delivery(db, post.id, test_user.id) is False
        db.refresh(post)
        assert post.status == "archived"


class TestDirectPublishDedupKey:
    """``upsert`` is ON CONFLICT DO NOTHING, so the key decides whether a second
    terminal failure is announced at all."""

    def test_second_attempt_is_alerted(self, db, test_user, captured):
        """The old per-(post, account) key swallowed every failure after the
        first: no bell row, no Telegram, no email, and a closed tab saw nothing."""
        from app.services.publish_failure_alert import notify_publish_failure

        conn = make_x_connection(db, test_user, platform_username="tester")
        post = make_post(db, test_user, content="direct", status="draft")
        for _attempt in range(2):
            notify_publish_failure(
                db,
                user_id=test_user.id,
                post_id=post.id,
                connection=conn,
                platform="x",
                failure_code="client_error",
                dedup_key=f"post:{post.id}:{conn.id}:{uuid.uuid4()}",
                is_scheduled=False,
            )
        assert len(_alerts(db, test_user)) == 2

    def test_same_attempt_twice_is_alerted_once(self, db, test_user, captured):
        """A Celery redelivery of the SAME attempt must still not double-alert."""
        from app.services.publish_failure_alert import notify_publish_failure

        conn = make_x_connection(db, test_user, platform_username="tester")
        post = make_post(db, test_user, content="direct", status="draft")
        key = f"post:{post.id}:{conn.id}:{uuid.uuid4()}"
        for _ in range(2):
            notify_publish_failure(
                db,
                user_id=test_user.id,
                post_id=post.id,
                connection=conn,
                platform="x",
                failure_code="client_error",
                dedup_key=key,
                is_scheduled=False,
            )
        assert len(_alerts(db, test_user)) == 1
