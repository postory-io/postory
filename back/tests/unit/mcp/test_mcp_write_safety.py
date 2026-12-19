"""Connector-scoped idempotency regressions.

(The bulk-consent fingerprint probes left with the batch preview,
2026-11-07: a batch has no token for a change to invalidate.)"""

# Imported pytest fixtures intentionally share names with test arguments.
# ruff: noqa: F811

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import delete, event, insert, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.user import User
from tests.factories import make_post, make_post_media, make_post_segment, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.images import image_bytes
from tests.unit.mcp._publish_support import solo  # noqa: F401

pytestmark = pytest.mark.db


async def test_replay_cannot_cross_requested_x_account(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft

    user, original, _grant = solo
    other = make_x_connection(db, user, platform_user_id="other-account", platform_username="other")
    key = uuid4()
    post = make_post(db, user, social_connection_id=original.id,
                     idempotency_key=key, content="Private original account draft")
    post_id = post.id
    with pytest.raises(ToolError) as exc:
        await create_draft(parts=[{"text": "Different account request"}],
                           connection_id=str(other.id), idempotency_key=str(key))
    body = json.loads(str(exc.value))
    assert body["code"] == "idempotency_conflict", body
    assert post.content not in str(exc.value) and str(post_id) not in str(exc.value)
    db.expire_all()
    assert db.get(Post, post_id).content == "Private original account draft"
    assert db.get(Post, post_id).social_connection_id == original.id


async def test_same_target_replay_returns_original_without_duplicate(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft

    user, connection, _grant = solo
    key = uuid4()
    original = await create_draft(parts=[{"text": "Original"}],
                                  connection_id=str(connection.id), idempotency_key=str(key))
    replay = await create_draft(parts=[{"text": "Retry must not replace content"}],
                                connection_id=str(connection.id), idempotency_key=str(key))
    assert replay["replayed"] is True
    assert replay["draft"]["id"] == original["draft"]["id"]
    assert db.query(Post).filter(Post.user_id == user.id, Post.idempotency_key == key).count() == 1
    assert db.query(Post).filter(Post.idempotency_key == key).one().content == "Original"


@pytest.mark.parametrize("writer", [
    "post", "media_update", "media_delete", "media_insert", "segment_update", "segment_insert",
    "media_service_delete", "media_service_confirm", "cleanup_expired", "cleanup_pending", "bulk_delete",
    "compensation",
])
def test_aggregate_lock_fences_independent_database_writer(engine, monkeypatch, writer):
    """Real separate connections: the db fixture's shared savepoint cannot prove locks.

    All committed rows are synthetic and removed by primary key in finally.
    PostgreSQL lock_timeout bounds each competing attempt without sleeps/threads.
    """
    from app.services import media as media_service
    from app.services.posts.locking import lock_post
    from app.services.posts.media_claim import compensate
    from app.services import r2_storage

    storage_calls = []
    monkeypatch.setattr(media_service, "delete_object", lambda key: storage_calls.append(key))
    monkeypatch.setattr(media_service, "delete_objects", lambda keys: storage_calls.extend(keys))
    monkeypatch.setattr(media_service, "head_object", lambda key: {"ContentLength": 12345})
    monkeypatch.setattr(r2_storage, "delete_object", lambda key: storage_calls.append(key))
    # The library's own sweeps, of rows other tests left: not this post's file.
    monkeypatch.setattr(r2_storage, "delete_objects", lambda keys, bucket=None: [])
    # A confirmed upload is copied into the library: no real
    # storage here, and a copy before the lock is a storage change too.
    monkeypatch.setattr(r2_storage, "head_object", lambda key: {"ContentLength": 12345})
    stored = image_bytes()  # a confirm opens an image's bytes
    monkeypatch.setattr(r2_storage, "read_range", lambda key, start, length, bucket=None: stored[start:start + length])
    monkeypatch.setattr(r2_storage, "copy_object", lambda source, dest: storage_calls.append(dest))
    assert engine.url.database.startswith("postory_test")
    user_id = post_id = None
    try:
        with Session(engine) as seed:
            user = make_user(seed, email_prefs=False)
            post = make_post(seed, user)
            media = make_post_media(
                seed, post,
                status="pending" if writer in {"media_service_confirm", "cleanup_pending", "compensation"} else "uploaded",
                created_at=datetime.now(timezone.utc) - timedelta(hours=2),
                expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
            segment = make_post_segment(seed, post, position=1)
            user_id, post_id, media_id, segment_id = user.id, post.id, media.id, segment.id
            seed.commit()
        statements = {
            "post": update(Post).where(Post.id == post_id).values(content="Owner edit"),
            "media_update": update(PostMedia).where(PostMedia.id == media_id).values(position=2),
            "media_delete": delete(PostMedia).where(PostMedia.id == media_id),
            "media_insert": insert(PostMedia).values(
                id=uuid4(), post_id=post_id, user_id=user_id, r2_key="synthetic/lock-test",
                public_url="https://example.invalid/lock-test", media_type="image",
                mime_type="image/png", file_size=1, file_name="synthetic.png", status="uploaded", position=3,
            ),
            "segment_update": update(PostSegment).where(PostSegment.id == segment_id).values(content="Owner part"),
            "segment_insert": insert(PostSegment).values(
                id=uuid4(), post_id=post_id, user_id=user_id, position=2, content="Owner new part",
            ),
        }
        services = {
            "media_service_delete": lambda session: media_service.delete_media(session, user_id, media_id),
            "media_service_confirm": lambda session: media_service.confirm_upload(session, user_id, media_id),
            "cleanup_expired": media_service.cleanup_expired_media,
            "cleanup_pending": media_service.cleanup_pending_uploads,
            "bulk_delete": lambda session: media_service.delete_media_for_posts(session, [post_id]),
            "compensation": lambda session: compensate(session, session.get(PostMedia, media_id)),
        }

        def mutate(session):
            if writer in services:
                return services[writer](session)
            assert session.execute(statements[writer]).rowcount == 1

        # The competing writer's every transaction waits at most 100ms, applied
        # whenever one begins: a writer may end the transaction it was handed
        # before it reaches the lock — compensation rolls back first, and
        # `cleanup_pending_uploads` commits its library-upload sweep first
        # and a `SET LOCAL` dies with that transaction, which
        # left the lock wait unbounded on this test's own holder: a hang.
        def bounded_lock_wait(_session, _transaction, connection):
            connection.exec_driver_sql("SET LOCAL lock_timeout = '100ms'")

        with Session(engine) as holder, Session(engine) as competing:
            assert lock_post(holder, user_id, post_id)
            event.listen(competing, "after_begin", bounded_lock_wait)
            if writer == "compensation":
                # It must preserve the original failure rather than raising
                # the lock timeout.
                mutate(competing)
                assert holder.get(PostMedia, media_id) is not None
            else:
                with pytest.raises(OperationalError) as exc:
                    mutate(competing)
                assert exc.value.orig.pgcode == "55P03"
            assert not storage_calls, "Storage changed before the aggregate lock was acquired"
            competing.rollback()
            event.remove(competing, "after_begin", bounded_lock_wait)
            holder.rollback()
            # The same mutation succeeds once the approval transaction ends.
            mutate(competing)
            if writer == "compensation":
                assert len(storage_calls) == 1
                assert competing.get(PostMedia, media_id) is None
            competing.rollback()
    finally:
        with Session(engine) as cleanup:
            if post_id is not None:
                cleanup.execute(delete(Post).where(Post.id == post_id))
            if user_id is not None:
                cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()
