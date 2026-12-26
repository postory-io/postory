"""``services/posts/copying.copy_post``: every column of a post is either copied or
left out on purpose. A new column fails here until it is put on one of the lists
(the first comment and the part delays once reached a repeat's copy and not
Duplicate's)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from app.models.post import Post
from app.models.post_segment import PostSegment
from app.services.posts.copying import copy_post
from tests.factories import make_connection, make_post, make_post_segment, make_user

pytestmark = pytest.mark.db

#: Not the content: the row itself, where the copy came from, and what only one delivery or series has.
POST_LEFT_OUT = {
    "id", "status", "created_at", "updated_at", "studio_edit_revision", "event_date",
    "source_post_id", "source_type", "created_via", "idempotency_key", "mcp_grant_id",
    "reply_to_platform_post_id", "reply_to_author_username", "reply_to_text", "media_fee_charged_at",
    "repeat_interval", "repeat_until", "repeat_last_spawned_at", "repeat_source_id", "repeat_occurrence_at",
    "repeat_mcp_grant_id",
}
SEGMENT_LEFT_OUT = {"id", "post_id", "created_at", "updated_at"}


def _grant(db, user) -> uuid.UUID:
    from app.models.mcp_oauth import McpOAuthGrant

    grant = McpOAuthGrant(user_id=user.id, client_id=f"copy-{uuid.uuid4().hex[:8]}", scopes=[], token_version=0)
    db.add(grant)
    db.flush()
    return grant.id


def _columns(model) -> set[str]:
    return {column.key for column in model.__mapper__.column_attrs}


def test_a_copy_carries_every_column_not_left_out(db):
    user = make_user(db)
    conn = make_connection(db, user)
    # One value per copied column, none of them its default.
    copied = {
        "user_id": user.id, "content": "one", "model": "some-model", "social_connection_id": conn.id,
        "main_account_gone": True, "topic_tag": "growth", "community_id": "42", "share_with_followers": False,
        "per_connection_settings": {str(conn.id): {"content": "own words"}}, "is_thread": True, "is_ghost": True,
        "first_comment": "link in here", "first_comment_delay_seconds": 120,
        "plug_min_likes": 10, "plug_window_minutes": 360, "plug_reply": "More here", "plug_repost": True,
        "plug_mcp_grant_id": _grant(db, user),
    }
    segment = {"user_id": user.id, "position": 1, "content": "two", "delay_seconds": 600}
    assert _columns(Post) == set(copied) | POST_LEFT_OUT
    assert _columns(PostSegment) == set(segment) | SEGMENT_LEFT_OUT

    src = make_post(db, user, content="one", status="published", is_thread=True)
    part = make_post_segment(db, src, content="two", position=1)
    for name, value in copied.items():
        setattr(src, name, value)
    part.delay_seconds = 600
    src.reply_to_platform_post_id = "111"
    src.repeat_interval = "1d"
    src.media_fee_charged_at = datetime.now(timezone.utc)
    db.flush()
    db.refresh(src)

    post, segment_ids = copy_post(db, src, created_via="duplicate")
    db.commit()
    db.refresh(post)

    assert {name: getattr(post, name) for name in copied} == copied
    (dst,) = post.segments
    assert {name: getattr(dst, name) for name in segment} == segment
    assert segment_ids == {part.id: dst.id}
    assert (post.status, post.created_via) == ("draft", "duplicate")
    assert (post.reply_to_platform_post_id, post.repeat_interval, post.media_fee_charged_at) == (None, None, None)
    # The copy's account settings are its own object.
    assert post.per_connection_settings is not src.per_connection_settings


def test_without_the_plug_the_rest_is_copied(db):
    user = make_user(db)
    src = make_post(db, user, content="one", plug_min_likes=10, plug_window_minutes=60, plug_reply="More",
                    plug_repost=True, first_comment="link")
    post, _segments = copy_post(db, src, with_plug=False)
    assert (post.plug_min_likes, post.plug_window_minutes, post.plug_reply, post.plug_repost) == (None, None, None, False)
    assert post.first_comment == "link"
