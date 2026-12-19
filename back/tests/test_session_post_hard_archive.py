"""Post-now cleanup removes Studio cards without erasing delivery records."""

import pytest

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.publish_task import PublishTask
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


def _hard_archive(client, fake_adk, user, as_user, shadow):
    card = make_session_post(db_post_id=str(shadow.id))
    sid = fake_adk.seed(user.id, state={"posts": [card], "archived_posts": []})
    response = client.delete(
        f"/api/sessions/{sid}/posts/{card['id']}",
        params={"hard": "true"},
        headers=as_user,
    )
    assert response.status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"] == []
    assert state["archived_posts"] == []


def test_hard_archive_keeps_pending_other_account_delivery_and_media(
    client, db, fake_adk, user, as_user, fake_redis, r2,
):
    post = make_post(db, user, status="scheduled")
    connection = make_x_connection(db, user)
    delivery = make_scheduled_post(db, user, post, connection, status="pending")
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"scheduled")
    db.commit()

    _hard_archive(client, fake_adk, user, as_user, post)

    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(ScheduledPost).filter(ScheduledPost.id == delivery.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"scheduled"


def test_hard_archive_keeps_shadow_during_post_now_success_window(
    client, db, fake_adk, user, as_user, fake_redis, r2,
):
    post = make_post(db, user, status="session_shadow")
    task = make_publish_task(db, user, post=post, status="success")
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"published")
    db.commit()

    _hard_archive(client, fake_adk, user, as_user, post)

    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PublishTask).filter(PublishTask.id == task.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"published"
