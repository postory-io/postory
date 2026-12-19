"""YouTube's data stays where Disconnect clears it (privacy §14k).

A YouTube video's link and id are kept on the delivery row alone: Publish now
writes neither into the Redis result nor the Celery return, the status read
takes the link from the row, and a Disconnect that clears the row leaves the
same task's status with no link. Webhook events about a YouTube channel carry
only Postory's ids: no handle, no video link, no reply. X keeps all of it.

The upload runs against the fake resumable server of ``test_youtube_publish``
(the network boundary); the tasks, rows, Disconnect and status read are real.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest

import app.services.publish.views as views
import app.services.task_redis as task_redis
from app.models.webhook import WebhookEndpoint, WebhookEvent
from app.services.connectors.lifecycle import disconnect_connection
from app.services.webhooks import events, signing
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_x_connection,
)
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (fixture import)
from tests.integration.tasks.test_youtube_publish import VIDEO_ID, yt  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

YT_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"
X_URL = "https://x.com/tester/status/x1"


@pytest.fixture()
def redis(monkeypatch):
    """The publish result cache as a dict the status read reads back."""
    import app.tasks.publisher as publisher

    store: dict = {}
    monkeypatch.setattr(task_redis, "set_publish_result", lambda task_id, result: store.__setitem__(task_id, result))
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(views, "get_publish_result", store.get)
    monkeypatch.setattr(views, "get_user_publish_tasks", lambda user_id: set())
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.webhooks.deliver_webhook.delay", lambda delivery_id: None)
    return store


def _fake_x(monkeypatch):
    async def fake_publish_to_x(**kwargs):
        return {"tweet_id": "x1", "permalink": X_URL}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)


def _hook(db, user) -> None:
    db.add(WebhookEndpoint(
        id=uuid.uuid4(), user_id=user.id, name="hook", url="https://hooks.example.com/in",
        secret=signing.new_secret(), events=list(events.EVENT_TYPES),
    ))
    db.commit()


def _payloads(db, type_: str) -> list[dict]:
    db.expire_all()
    return [e.payload["data"] for e in db.query(WebhookEvent).filter(WebhookEvent.type == type_).all()]


def _status(db, user, task_id: str):
    db.expire_all()
    return views.tasks_status(db, user, task_ids=task_id).tasks[0]


# ------------------------------------------------------------- Publish now


def test_youtube_publish_now_caches_no_link_and_disconnect_leaves_none(db, yt, redis, _sessions_table):  # noqa: F811
    from app.tasks.publisher import publish_post_task

    _hook(db, yt.user)
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "A title", "privacy_status": "unlisted",
                                                         "made_for_kids": False}}
    row = make_publish_task(db, yt.user, connection=yt.conn, post=yt.post, status="pending", platform="youtube",
                            celery_task_id="yt-now")
    db.commit()

    outcome = publish_post_task.apply(
        args=[str(yt.user.id), str(yt.post.id), "youtube", str(yt.conn.id), "The description"],
        kwargs={"publish_task_id": str(row.id)}, task_id="yt-now",
    ).get()

    assert outcome == {"status": "completed"}  # the Celery result keeps no link
    assert redis["yt-now"] == {"status": "completed", "platform": "youtube"}
    db.expire_all()
    stored = db.get(type(row), row.id)
    assert stored.status == "success" and stored.platform_post_url == YT_URL and stored.platform_post_id == VIDEO_ID
    before = _status(db, yt.user, "yt-now")
    assert before.status == "completed" and before.permalink == YT_URL  # read from the row
    # The webhook event names the channel by Postory's id alone.
    (published,) = _payloads(db, events.POST_PUBLISHED)
    assert published["permalink"] is None
    assert published["account"] == {"connection_id": str(yt.conn.id), "platform": "youtube", "handle": None}

    asyncio.run(disconnect_connection(db, yt.user.id, yt.conn.id, None, revoke=False))

    after = _status(db, yt.user, "yt-now")
    assert after.status == "completed" and after.permalink is None and after.platform_username is None
    assert "permalink" not in redis["yt-now"] and "platform_post_id" not in redis["yt-now"]
    assert VIDEO_ID not in repr(after.model_dump())


def test_x_publish_now_keeps_its_link_in_the_cache_and_the_webhook(db, test_user, redis, monkeypatch):
    from app.tasks.publisher import publish_post_task

    _fake_x(monkeypatch)
    _hook(db, test_user)
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hello", status="scheduled", social_connection_id=conn.id)
    row = make_publish_task(db, test_user, connection=conn, post=post, status="pending", platform="x",
                            celery_task_id="x-now")
    db.commit()

    outcome = publish_post_task.apply(
        args=[str(test_user.id), str(post.id), "x", str(conn.id), "hello"],
        kwargs={"publish_task_id": str(row.id)}, task_id="x-now",
    ).get()

    assert outcome == {"status": "completed", "permalink": X_URL}
    assert redis["x-now"] == {"status": "completed", "permalink": X_URL, "platform_post_id": "x1", "platform": "x"}
    assert _status(db, test_user, "x-now").permalink == X_URL
    (published,) = _payloads(db, events.POST_PUBLISHED)
    assert published["permalink"] == X_URL and published["account"]["handle"] == "tester"


# --------------------------------------------------------------- Scheduled


def test_a_scheduled_youtube_delivery_returns_no_video_to_celery(db, yt, redis):  # noqa: F811
    from app.tasks.publisher import publish_scheduled_post

    _hook(db, yt.user)
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "A title", "privacy_status": "private",
                                                         "made_for_kids": False}}
    sp = make_scheduled_post(db, yt.user, yt.post, yt.conn, scheduled_at=datetime.now(timezone.utc),
                             status="publishing")
    db.commit()

    outcome = publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert outcome == {"status": "published"}
    db.expire_all()
    assert db.get(type(sp), sp.id).platform_post_url == YT_URL
    (published,) = _payloads(db, events.POST_PUBLISHED)
    assert published["permalink"] is None and published["account"]["handle"] is None


def test_a_scheduled_x_delivery_still_returns_its_result(db, test_user, redis, monkeypatch):
    from app.tasks.publisher import publish_scheduled_post

    _fake_x(monkeypatch)
    make_credit_purchase(db, test_user, credits=20)
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hello", status="scheduled", social_connection_id=conn.id)
    sp = make_scheduled_post(db, test_user, post, conn, scheduled_at=datetime.now(timezone.utc), status="publishing")
    db.commit()

    outcome = publish_scheduled_post.apply(args=[str(sp.id)]).get()

    assert outcome["status"] == "published" and outcome["result"]["permalink"] == X_URL


# ---------------------------------------------------------------- Webhooks


def test_youtube_events_carry_no_handle_and_page_no_reply(db, yt, redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr(events, "_pages_replies", lambda *a: True)  # a refresh past the first read
    _hook(db, yt.user)
    x = make_x_connection(db, yt.user, platform_username="tester")
    sp = make_scheduled_post(db, yt.user, yt.post, yt.conn, scheduled_at=datetime.now(timezone.utc),
                             status="scheduled")
    db.commit()
    events.post_scheduled(db, [sp])
    events.post_outcome(db, user_id=yt.user.id, post_id=yt.post.id, connection_id=yt.conn.id, platform="youtube",
                        delivery_id=uuid.uuid4(), kind="now", success=False, failure_code="auth")
    rows = [{"platform_post_id": "comment-1", "text": "nice", "author_username": "viewer",
             "posted_at": datetime.now(timezone.utc).isoformat(), "parent_post_id": VIDEO_ID}]
    events.replies_received(db, yt.conn, None, rows)
    events.replies_received(db, x, None, [{**rows[0], "platform_post_id": "x-reply"}])
    db.commit()

    (scheduled,) = _payloads(db, events.POST_SCHEDULED)
    (failed,) = _payloads(db, events.POST_FAILED)
    for data in (scheduled, failed):
        assert data["account"] == {"connection_id": str(yt.conn.id), "platform": "youtube", "handle": None}
    (reply,) = _payloads(db, events.REPLY_RECEIVED)  # X's alone
    assert reply["account"]["connection_id"] == str(x.id) and reply["account"]["handle"] == "tester"
