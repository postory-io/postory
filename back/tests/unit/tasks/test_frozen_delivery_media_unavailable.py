"""A frozen delivery whose snapshot media the owner deleted.

An MCP delivery freezes its parts (``resolved_parts`` + ``parts_confirmed_at``).
When the owner later deletes an attachment the snapshot names, the connector's
``load_publish_media`` refuses the send (a 400): posting the text alone would be
a different post from the one approved. That refusal is ours — our own dead
snapshot — yet it carried no code, so the publisher filed it as
``client_error`` and the bell, Telegram, email and web told the user "X
rejected this post. Check its text and media." (post). It is
``media_unavailable`` now, and the alert says what really happened.

Driven through the real worker and the real X connector up to the media read;
only the token refresh and the outbound channels are faked.
"""
from __future__ import annotations

import pytest

from app.models.notification import Notification
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_codes as codes
from tests.factories import make_post_media
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued

pytestmark = pytest.mark.db


@pytest.fixture()
def channels(monkeypatch):
    """No network: token refresh succeeds, Analytics/Telegram/email are dropped,
    the bell row is real. Returns the email contexts sent."""
    import app.tasks.publisher as publisher

    async def fresh(*_a, **_kw):
        return True

    emails: list[dict] = []
    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", fresh)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert._deliver_email",
        lambda db, user, prefs, context: emails.append(context) or True,
    )
    monkeypatch.setattr("app.services.task_redis.set_publish_result", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.task_redis.clear_publish_task", lambda *a, **kw: None)
    return emails


def _frozen_with_deleted_media(db, solo, *, scheduled):
    """A frozen delivery whose one part names an image, then the image deleted."""
    user, conn, _ = solo
    post, row = queued(db, solo, scheduled=scheduled)
    media = make_post_media(db, post)
    db.flush()
    row.resolved_parts = [{"text": "Approved", "media_ids": [str(media.id)]}]
    if scheduled:
        row.status = "publishing"
    db.commit()
    db.delete(media)
    db.commit()
    return user, conn, post, row


def test_scheduled_frozen_row_with_deleted_media_fails_as_media_unavailable(
    db, solo, fake_redis, channels
):
    from app.tasks.publisher import publish_scheduled_post

    user, _, _, row = _frozen_with_deleted_media(db, solo, scheduled=True)

    publish_scheduled_post.apply(args=[str(row.id)])

    db.expire_all()
    failed = db.get(ScheduledPost, row.id)
    assert failed.status == "failed"
    assert failed.failure_code == codes.MEDIA_UNAVAILABLE
    assert failed.next_retry_at is None

    bell = db.query(Notification).filter(Notification.user_id == user.id).one()
    assert "rejected" not in bell.body
    assert bell.data["error"] == (
        "An image or video on this post was removed before it went out. "
        "Re-attach it and publish again."
    )
    assert [email["reason"] for email in channels] == [bell.data["error"]]


def test_direct_frozen_task_with_deleted_media_fails_as_media_unavailable(
    db, solo, fake_redis, channels
):
    from app.tasks.publisher import publish_post_task

    user, conn, post, row = _frozen_with_deleted_media(db, solo, scheduled=False)

    publish_post_task.apply(
        args=[str(user.id), str(post.id), "x", str(conn.id), post.content],
        kwargs={"publish_task_id": str(row.id)},
    )

    db.expire_all()
    failed = db.get(PublishTask, row.id)
    assert failed.status == "failed"
    assert failed.failure_code == codes.MEDIA_UNAVAILABLE
    bell = db.query(Notification).filter(Notification.user_id == user.id).one()
    assert "rejected" not in bell.body
