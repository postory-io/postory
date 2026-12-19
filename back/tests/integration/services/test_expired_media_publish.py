"""A draft whose image expired never goes out text-only.

Post attachments are kept ``RETENTION_DAYS`` after upload; only a live schedule
holds them past that (``media.SCHEDULE_STATUSES_HOLDING_MEDIA``). An unscheduled
draft's image is swept by ``cleanup_expired_media``: the blob is deleted and the
row stays, ``status="removed"`` — the only writer of that status on
``post_media``. A user who removes an image deletes its row instead
(``media.delete_media``; the composer's Re-upload deletes the expired row too).

Every publish path reads ``uploaded`` rows only, so before this fix such a draft
passed the media preflight (publish now and schedule) and then published its
text alone on X, Threads and Bluesky with no error. Now a ``removed`` row on a
part the delivery sends refuses it with ``media_unavailable``: at the preflight,
and at publish time for a row that was queued before the gate existed.

The cleanup is the real one (R2 faked); only the connector facades are faked.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_codes as codes
from app.services.media import cleanup_expired_media, delete_media
from app.services.publish_media_preflight import validate_publish_media
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_credit_purchase,
    make_post,
    make_post_media,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)
PLATFORMS = ("x", "threads", "bluesky")
UNAVAILABLE = (
    "An image or video on this post is no longer available, "
    "so nothing was posted. Re-attach it and publish again."
)
_CONNECT = {
    "x": make_x_connection,
    "threads": make_threads_connection,
    "bluesky": make_bluesky_connection,
}
_FACADE = {
    "x": "app.services.x_connector.publish_to_x",
    "threads": "app.services.connectors.publish_to_threads",
    "bluesky": "app.services.bluesky_connector.publish_to_bluesky",
}


@pytest.fixture()
def owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=50)
    return user


def _attach(db, r2, post, *, expires_at, segment_id=None, position=0):  # noqa: F811
    media = make_post_media(
        db, post, segment_id=segment_id, position=position,
        mime_type="image/jpeg", expires_at=expires_at,
    )
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"img")
    return media


def _expire(db, media):
    """The real 10-minute sweep, past the row's ``expires_at``."""
    cleanup_expired_media(db)
    db.refresh(media)
    assert media.status == "removed"


def _draft_with_expired_image(db, r2, user, **post_kw):  # noqa: F811
    post = make_post(db, user, content="Launch day", status="draft", **post_kw)
    media = _attach(db, r2, post, expires_at=datetime.now(timezone.utc) - HOUR)
    _expire(db, media)
    return post, media


def _fake_connector(monkeypatch, platform):
    calls: list[dict] = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return {"tweet_id": "t1", "post_id": "p1", "permalink": "https://example.invalid/p1"}

    monkeypatch.setattr(_FACADE[platform], fake)
    return calls


@pytest.fixture()
def worker(monkeypatch):
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher

    async def fresh(*_a, **_kw):
        return True

    monkeypatch.setattr(settings, "publisher_enabled", True)
    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", fresh)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kw: None)
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **kw: None)
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_publish_failure", lambda *a, **kw: None
    )
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **kw: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **kw: None)


def _run_scheduled(row):
    from app.tasks.publisher import publish_scheduled_post

    publish_scheduled_post.apply(args=[str(row.id)])


# ── the preflight: publish now and schedule ───────────────────────────────


@pytest.mark.parametrize("platform", PLATFORMS)
def test_preflight_refuses_a_draft_whose_image_expired(db, r2, owner, platform):  # noqa: F811
    post, _ = _draft_with_expired_image(db, r2, owner)
    conn = _CONNECT[platform](db, owner)

    with pytest.raises(HTTPException) as caught:
        validate_publish_media(db, post, [conn])

    assert caught.value.status_code == 400
    assert caught.value.detail == UNAVAILABLE


def test_publish_now_refuses_before_any_delivery_exists(db, r2, owner, client, monkeypatch):  # noqa: F811
    from app.services.publish import batch as publish_batch

    post, _ = _draft_with_expired_image(db, r2, owner)
    conn = make_x_connection(db, owner)
    dispatched = []
    monkeypatch.setattr(
        publish_batch.publish_post_task, "delay",
        lambda **kw: dispatched.append(kw) or SimpleNamespace(id="sent"),
    )

    response = client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(owner),
        json={"post_id": str(post.id), "connection_ids": [str(conn.id)]},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == UNAVAILABLE
    assert dispatched == []
    assert db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 0


def test_schedule_refuses_before_any_row_exists(db, r2, owner):  # noqa: F811
    from app.services.publish.schedule import schedule_entry, schedule_post

    post, _ = _draft_with_expired_image(db, r2, owner)
    conn = make_threads_connection(db, owner)
    when = datetime.now(timezone.utc) + timedelta(days=1)

    with pytest.raises(HTTPException) as caught:
        schedule_post(
            db, owner, post, [schedule_entry(conn.id, when)], mode="auto", created_via="web",
        )

    assert caught.value.detail == UNAVAILABLE
    db.rollback()
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 0


def test_expired_image_on_a_thread_part_is_refused(db, r2, owner):  # noqa: F811
    post = make_post(db, owner, content="part 1", status="draft", is_thread=True)
    segment = make_post_segment(db, post, position=1, content="part 2")
    _attach(db, r2, post, expires_at=datetime.now(timezone.utc) + timedelta(days=5))
    media = _attach(
        db, r2, post, segment_id=segment.id, expires_at=datetime.now(timezone.utc) - HOUR,
    )
    _expire(db, media)
    db.refresh(post)

    with pytest.raises(HTTPException) as caught:
        validate_publish_media(db, post, [make_bluesky_connection(db, owner)])

    assert caught.value.detail == UNAVAILABLE


def test_a_reminder_schedule_is_not_refused(db, r2, owner):  # noqa: F811
    """Postory publishes nothing for a reminder, so nothing can go out short."""
    from app.services.publish.schedule import schedule_entry, schedule_post

    post, _ = _draft_with_expired_image(db, r2, owner)
    conn = make_x_connection(db, owner)
    when = datetime.now(timezone.utc) + timedelta(days=1)

    result = schedule_post(
        db, owner, post, [schedule_entry(conn.id, when)], mode="reminder", created_via="web",
    )

    assert len(result.created) == 1


# ── what must stay publishable ─────────────────────────────────────────────


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_text_only_post_passes(db, owner, platform):
    post = make_post(db, owner, content="Just words", status="draft")
    validate_publish_media(db, post, [_CONNECT[platform](db, owner)])


@pytest.mark.parametrize("platform", PLATFORMS)
def test_an_image_the_user_removed_does_not_block(db, r2, owner, platform):  # noqa: F811
    """Removing deletes the row: the post is text-only by the user's choice."""
    post = make_post(db, owner, content="Changed my mind", status="draft")
    media = _attach(db, r2, post, expires_at=datetime.now(timezone.utc) + timedelta(days=5))
    delete_media(db, owner.id, media.id)

    validate_publish_media(db, post, [_CONNECT[platform](db, owner)])


def test_an_expired_image_replaced_by_re_upload_passes(db, r2, owner):  # noqa: F811
    """The composer's Re-upload deletes the expired row, then uploads the new file."""
    post, expired = _draft_with_expired_image(db, r2, owner)
    delete_media(db, owner.id, expired.id)
    _attach(db, r2, post, expires_at=datetime.now(timezone.utc) + timedelta(days=30))

    validate_publish_media(db, post, [make_x_connection(db, owner)])


def test_a_threads_ghost_post_is_text_only_anyway(db, r2, owner):  # noqa: F811
    conn = make_threads_connection(db, owner)
    post, _ = _draft_with_expired_image(
        db, r2, owner, per_connection_settings={str(conn.id): {"is_ghost": True}},
    )
    validate_publish_media(db, post, [conn])


def test_an_account_version_without_the_expired_part_passes(db, r2, owner):  # noqa: F811
    """The expired image sits on part 2; this account's own version is one part,
    so nothing it sends lost an attachment."""
    conn = make_x_connection(db, owner)
    post = make_post(
        db, owner, content="part 1", status="draft", is_thread=True,
        per_connection_settings={str(conn.id): {"content_override": "one part on X"}},
    )
    segment = make_post_segment(db, post, position=1, content="part 2")
    media = _attach(
        db, r2, post, segment_id=segment.id, expires_at=datetime.now(timezone.utc) - HOUR,
    )
    _expire(db, media)
    db.refresh(post)

    validate_publish_media(db, post, [conn])


# ── publish time: a row queued while the image was already gone ──────────


@pytest.mark.parametrize("platform", PLATFORMS)
def test_queued_delivery_with_expired_image_fails_and_sends_nothing(
    db, r2, owner, platform, worker, monkeypatch  # noqa: F811
):
    """A pending web row reads the current draft at send time; the image expired
    before it was queued (a schedule made before this preflight existed)."""
    calls = _fake_connector(monkeypatch, platform)
    post, _ = _draft_with_expired_image(db, r2, owner)
    conn = _CONNECT[platform](db, owner)
    post.status = "scheduled"
    row = make_scheduled_post(
        db, owner, post, conn, scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()

    _run_scheduled(row)

    db.expire_all()
    failed = db.get(ScheduledPost, row.id)
    assert calls == []
    assert failed.status == "failed"
    assert failed.failure_code == codes.MEDIA_UNAVAILABLE
    assert failed.next_retry_at is None


@pytest.mark.parametrize("platform", PLATFORMS)
def test_queued_text_only_delivery_still_publishes(db, owner, platform, worker, monkeypatch):
    calls = _fake_connector(monkeypatch, platform)
    post = make_post(db, owner, content="Just words", status="scheduled")
    conn = _CONNECT[platform](db, owner)
    row = make_scheduled_post(
        db, owner, post, conn, scheduled_at=datetime.now(timezone.utc), status="publishing",
    )
    db.commit()

    _run_scheduled(row)

    db.expire_all()
    assert len(calls) == 1
    assert db.get(ScheduledPost, row.id).status == "published"
