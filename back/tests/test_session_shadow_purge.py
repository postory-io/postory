"""Deleting Studio history reclaims only unpublished, owned shadow posts."""

import pytest
import asyncio
from sqlalchemy import text

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_post,
    make_post_media,
    make_publish_task,
    make_scheduled_post,
    make_x_connection,
)
from tests.factories.adk_sessions import fake_adk, make_session_post  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


def test_delete_session_keeps_scheduled_and_published_posts_with_delivery_and_media(
    client, db, fake_adk, user, as_user, r2, fake_redis,
):
    connection = make_x_connection(db, user)
    scheduled = make_post(db, user, status="scheduled")
    published = make_post(db, user, status="published")
    pending_delivery = make_scheduled_post(db, user, scheduled, connection, status="pending")
    published_delivery = make_scheduled_post(db, user, published, connection, status="published")
    media_rows = [make_post_media(db, post) for post in (scheduled, published)]
    for media in media_rows:
        r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    post_ids = [scheduled.id, published.id]
    delivery_ids = [pending_delivery.id, published_delivery.id]
    media_ids = [media.id for media in media_rows]
    media_keys = [media.r2_key for media in media_rows]
    db.commit()

    sid = fake_adk.seed(
        user.id,
        state={
            "posts": [make_session_post(db_post_id=str(scheduled.id))],
            "archived_posts": [make_session_post(db_post_id=str(published.id))],
        },
    )
    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert fake_adk.raw(user.id, sid) is None
    assert db.query(Post).filter(Post.id.in_(post_ids)).count() == 2
    assert db.query(ScheduledPost).filter(ScheduledPost.id.in_(delivery_ids)).count() == 2
    assert db.query(PostMedia).filter(PostMedia.id.in_(media_ids)).count() == 2
    for key in media_keys:
        assert r2.get_object(Bucket="postory-media", Key=key)["Body"].read() == b"kept"


def test_shadow_purge_rolls_back_one_failure_then_deletes_next_post(
    client, db, fake_adk, user, as_user, r2, fake_redis, monkeypatch, caplog,
):
    from app.services.sessions import post_archive

    first = make_post(db, user, status="session_shadow")
    second = make_post(db, user, status="session_shadow")
    first_media = make_post_media(db, first)
    second_media = make_post_media(db, second)
    for media in (first_media, second_media):
        r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    first_id, second_id = first.id, second.id
    db.commit()
    sid = fake_adk.seed(
        user.id,
        state={"posts": [
            make_session_post(db_post_id=str(first_id)),
            make_session_post(db_post_id=str(second_id)),
        ]},
    )

    original_delete = post_archive._delete_shadow
    calls = 0

    def fail_first(db_session, shadow):
        nonlocal calls
        calls += 1
        if calls == 1:
            db_session.execute(text("SELECT 1 / 0"))
        return original_delete(db_session, shadow)

    monkeypatch.setattr(post_archive, "_delete_shadow", fail_first)
    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert calls == 2
    assert db.query(Post).filter(Post.id == first_id).count() == 1
    assert db.query(Post).filter(Post.id == second_id).count() == 0
    assert db.query(PostMedia).filter(PostMedia.id == first_media.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == second_media.id).count() == 0
    assert r2.get_object(Bucket="postory-media", Key=first_media.r2_key)["Body"].read() == b"kept"
    assert "Failed to purge session shadow post" in caplog.text


def test_session_delete_runs_shadow_locks_off_request_loop(
    client, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.api.routes import sessions

    sid = fake_adk.seed(user.id, state={"posts": [], "archived_posts": []})
    observed = []

    def off_loop(fn):
        def checked(*args):
            with pytest.raises(RuntimeError, match="no running event loop"):
                asyncio.get_running_loop()
            observed.append(fn.__name__)
            return fn(*args)
        return checked

    monkeypatch.setattr(
        sessions, "refuse_session_delete_during_publish",
        off_loop(sessions.refuse_session_delete_during_publish),
    )
    monkeypatch.setattr(
        sessions, "purge_session_shadow_posts", off_loop(sessions.purge_session_shadow_posts),
    )

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert observed == ["refuse_session_delete_during_publish", "purge_session_shadow_posts"]


def test_session_delete_keeps_success_zero_part_shadow_and_media(
    client, db, fake_adk, user, as_user, r2, fake_redis,
):
    post = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=post, status="success", published_part_count=0)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"published")
    db.commit()
    sid = fake_adk.seed(user.id, state={
        "posts": [make_session_post(db_post_id=str(post.id))], "archived_posts": [],
    })

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"published"


def test_failed_adk_delete_does_not_purge_shadow_or_media(
    client, db, fake_adk, user, as_user, r2, fake_redis, monkeypatch,
):
    from app.api.routes import sessions

    post = make_post(db, user, status="session_shadow")
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    db.commit()
    sid = fake_adk.seed(user.id, state={
        "posts": [make_session_post(db_post_id=str(post.id))], "archived_posts": [],
    })

    async def fail_delete(*_args, **_kwargs):
        raise RuntimeError("ADK delete failed")

    monkeypatch.setattr(sessions, "delete_session", fail_delete)
    response = client.delete(f"/api/sessions/{sid}", headers=as_user)
    assert response.status_code == 500

    assert fake_adk.raw(user.id, sid) is not None
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"kept"
