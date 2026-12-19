"""History deletion must not erase a direct publish or its partial output."""

import pytest
import asyncio

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_post_media, make_publish_task, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


def _archived_session(fake_adk, user, post):
    card = make_session_post(
        archived_at="2026-10-24T00:00:00+00:00", db_post_id=str(post.id),
    )
    sid = fake_adk.seed(user.id, state={"posts": [], "archived_posts": [card]})
    return sid, card


@pytest.mark.parametrize("task_status", ["pending", "publishing"])
def test_history_delete_refuses_active_publish_before_state_write(
    client, db, fake_adk, user, as_user, fake_redis, r2, task_status,
):
    post = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=post, status=task_status)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    db.commit()
    sid, card = _archived_session(fake_adk, user, post)

    response = client.delete(f"/api/sessions/{sid}/posts/{card['id']}/archived", headers=as_user)

    assert response.status_code == 409
    assert response.json()["detail"] == "This post is still being published. Delete it once that finishes."
    assert fake_adk.raw_state(user.id, sid)["archived_posts"][0]["id"] == card["id"]
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"kept"


@pytest.mark.parametrize("task_status,part_count,ids", [
    ("success", 0, []), ("success", 1, []), ("failed", 1, []),
    ("failed", 0, ["already-live"]),
])
def test_history_delete_preserves_post_with_published_part(
    client, db, fake_adk, user, as_user, fake_redis, r2, task_status, part_count, ids,
):
    post = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=post, status=task_status,
                      published_part_count=part_count, platform_post_ids=ids)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"published")
    db.commit()
    sid, card = _archived_session(fake_adk, user, post)

    response = client.delete(f"/api/sessions/{sid}/posts/{card['id']}/archived", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["archived_posts"] == []
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"published"


def test_history_delete_purges_failed_zero_part_shadow(
    client, db, fake_adk, user, as_user, fake_redis, r2,
):
    post = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=post, status="failed", published_part_count=0)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"unused")
    db.commit()
    sid, card = _archived_session(fake_adk, user, post)

    response = client.delete(f"/api/sessions/{sid}/posts/{card['id']}/archived", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["archived_posts"] == []
    assert db.query(Post).filter(Post.id == post.id).count() == 0
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 0


def test_history_delete_runs_shadow_lock_and_purge_off_request_loop(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch,
):
    from app.services.sessions import post_archive

    post = make_post(db, user, status="session_shadow")
    db.commit()
    sid, card = _archived_session(fake_adk, user, post)
    observed = []

    def off_loop(fn):
        def checked(*args):
            with pytest.raises(RuntimeError, match="no running event loop"):
                asyncio.get_running_loop()
            observed.append(fn.__name__)
            return fn(*args)
        return checked

    monkeypatch.setattr(
        post_archive, "_check_archived_shadow_delete",
        off_loop(post_archive._check_archived_shadow_delete),
    )
    monkeypatch.setattr(
        post_archive, "_purge_deletable_shadow",
        off_loop(post_archive._purge_deletable_shadow),
    )
    assert client.delete(f"/api/sessions/{sid}/posts/{card['id']}/archived", headers=as_user).status_code == 200
    assert observed == ["_check_archived_shadow_delete", "_purge_deletable_shadow"]


def test_history_delete_rechecks_status_after_state_write(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch,
):
    from app.services.sessions import post_archive

    post = make_post(db, user, status="session_shadow")
    connection = make_x_connection(db, user)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"scheduled")
    db.commit()
    sid, card = _archived_session(fake_adk, user, post)
    original_update = post_archive.update_session_state

    async def schedule_after_history_write(**kwargs):
        result = await original_update(**kwargs)
        post.status = "scheduled"
        make_scheduled_post(db, user, post, connection, status="pending")
        db.commit()
        return result

    monkeypatch.setattr(post_archive, "update_session_state", schedule_after_history_write)
    response = client.delete(f"/api/sessions/{sid}/posts/{card['id']}/archived", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["archived_posts"] == []
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
