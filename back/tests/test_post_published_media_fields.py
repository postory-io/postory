"""``post_published`` carries the row's structured why and the media it sent:
``failure_code``, ``media_reason`` and ``media_count``, so a
lost-media failure is countable without reading ``error`` text."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import publish_failure_codes as codes
from app.services.publish.media_selection import media_unavailable_error
from app.tasks.publisher import outcomes
from tests.factories import (
    make_post,
    make_post_media,
    make_publish_task,
    make_scheduled_post,
    make_x_connection,
)


@pytest.fixture
def captured(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(outcomes, "analytics_capture", lambda **kw: sent.append(kw))
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.publish_failure_alert._deliver_email", lambda *a, **kw: True)
    monkeypatch.setattr("app.services.task_redis.set_publish_result", lambda *a, **kw: None)
    monkeypatch.setattr("app.services.task_redis.clear_publish_task", lambda *a, **kw: None)
    return sent


class _Task:
    max_retries = 2

    def __init__(self, retries: int = 0):
        self.request = SimpleNamespace(retries=retries)

    def retry(self, countdown, exc):  # pragma: no cover - terminal paths only
        raise AssertionError("no retry expected")


def _published(sent) -> dict:
    events = [kw for kw in sent if kw["event"] == "post_published"]
    assert len(events) == 1, sent
    return events[0]["properties"]


def test_success_carries_media_count_and_no_failure_fields(captured):
    parts = [("one", [uuid.uuid4(), uuid.uuid4()]), ("two", []), ("three", [uuid.uuid4()])]
    outcomes.capture_post_published(
        user_id=uuid.uuid4(), post_id=uuid.uuid4(), platform="x", source="scheduled",
        duration_ms=5, success=True, media_count=outcomes.parts_media_count(parts),
        # A stray code on a success is never reported.
        failure_code=codes.CLIENT_ERROR,
    )
    props = _published(captured)
    assert props["success"] is True
    assert (props["failure_code"], props["media_reason"], props["media_count"]) == (None, None, 3)
    # Every existing property is still there.
    for key in ("post_id", "platform", "source", "error", "retry_count", "duration_ms", "has_permalink", "via_mcp"):
        assert key in props


def test_parts_media_count_reads_planned_parts_and_snapshots():
    assert outcomes.parts_media_count([("a", [])]) == 0
    assert outcomes.parts_media_count([{"text": "a", "media_ids": ["x", "y"]}]) == 2
    assert outcomes.parts_media_count([("a", None)]) is None  # the connector picks: unknown
    assert outcomes.parts_media_count(None) is None


def test_scheduled_media_unavailable_failure_carries_code_and_count(db, test_user, captured):
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hi", status="scheduled", social_connection_id=conn.id)
    sp = make_scheduled_post(
        db, test_user, post, conn,
        scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1), status="publishing",
        resolved_parts=[{"text": "hi", "media_ids": [str(uuid.uuid4()), str(uuid.uuid4())]}],
    )
    db.commit()

    handle_scheduled_publish_failure(
        _Task(), db, sp, conn, media_unavailable_error(), scheduled_post_id=str(sp.id), started_at=0.0,
    )

    props = _published(captured)
    assert props["success"] is False
    assert props["failure_code"] == codes.MEDIA_UNAVAILABLE
    assert props["media_reason"] is None
    assert props["media_count"] == 2


def test_scheduled_failure_before_parts_counts_the_posts_media(db, test_user, captured):
    """Connection gone: no snapshot yet, so the post's attachments are the count."""
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hi", status="scheduled", social_connection_id=conn.id)
    make_post_media(db, post)
    sp = make_scheduled_post(db, test_user, post, conn, status="failed")
    sp.failure_code = codes.CONNECTION_MISSING
    db.commit()

    outcomes.notify_scheduled_failure(db, sp, None, error="Social connection not found", duration_ms=1)

    props = _published(captured)
    assert (props["failure_code"], props["media_count"]) == (codes.CONNECTION_MISSING, 1)


def test_direct_threads_media_refusal_carries_reason(db, test_user, captured):
    from app.tasks.publisher.failures import handle_direct_publish_failure

    conn = make_x_connection(db, test_user, platform_username="tester")
    row = make_publish_task(db, test_user, connection=conn, platform="threads", status="publishing")
    db.commit()
    exc = codes.with_media_reason(HTTPException(status_code=400, detail="bad video"), codes.THREADS_VIDEO_FORMAT)

    handle_direct_publish_failure(
        _Task(), db, exc,
        task_id="t-1", user_id=str(test_user.id), post_id=str(row.post_id), platform="threads",
        connection_id=str(conn.id), publish_task_id=str(row.id), has_checkpoint_row=True,
        text="hi", published_count=0, part_count=1, started_at=0.0,
        batch_id=None, batch_size=None, media_count=1,
    )

    props = _published(captured)
    assert props["failure_code"] == codes.CLIENT_ERROR
    assert props["media_reason"] == codes.THREADS_VIDEO_FORMAT
    assert props["media_count"] == 1


def test_direct_failure_before_parts_counts_the_posts_media(db, test_user, captured):
    """No resolved parts (setup failed): the post's attachments are the count."""
    from app.tasks.publisher.failures import handle_direct_publish_failure

    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hi", status="scheduled", social_connection_id=conn.id)
    make_post_media(db, post)
    row = make_publish_task(db, test_user, connection=conn, post=post, platform="x", status="publishing")
    db.commit()

    handle_direct_publish_failure(
        _Task(), db, HTTPException(status_code=400, detail="nope"),
        task_id="t-2", user_id=str(test_user.id), post_id=str(row.post_id), platform="x",
        connection_id=str(conn.id), publish_task_id=str(row.id), has_checkpoint_row=True,
        text="hi", published_count=0, part_count=0, started_at=0.0,
        batch_id=None, batch_size=None,
    )

    assert _published(captured)["media_count"] == 1
