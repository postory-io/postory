"""A reply draft fires ``post_created`` once.

Every chat post prod lost the event for (11 of 14 since 11-10) was a reply draft:
``reply_plan_ops._draft_for`` creates it through ``create_post`` with its own
uuid5 key (``draft_key``) for Postory's chat (``studio_replies.offer``) and for
an AI app's ``answer_replies`` alike, and never called the emitter. Dev sends no
Product analytics events, so the proof spies on the capture call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.x_received_reply import XReceivedReply
from app.services import studio_replies
from app.services.posts import created_event
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401

pytestmark = pytest.mark.db


@pytest.fixture()
def events(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(
        "app.services.posts.created_event.analytics_capture", lambda **kw: seen.append(kw)
    )
    return seen


def _received(db, connection, pid: str) -> XReceivedReply:
    row = XReceivedReply(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=pid,
        conversation_id="4000",
        parent_post_id="4000",
        parent_kind="post",
        parent_text="my post about tea",
        root_is_mine=True,
        author_id=f"9{pid}",
        author_username=f"fan{pid}",
        text="nice one!",
        posted_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )
    db.add(row)
    db.commit()
    return row


def _drafts(db, user) -> dict[str, Post]:
    db.expire_all()
    return {p.reply_to_platform_post_id: p for p in db.query(Post).filter(Post.user_id == user.id)}


def test_a_chat_reply_offer_fires_post_created_once_per_draft(db, fake_redis, solo, events):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    made, refused = studio_replies.offer(
        db, user, [{"reply_to": "5001", "text": "thanks!"}, {"reply_to": "5002", "text": "ha"}]
    )

    assert refused == [] and len(made) == 1
    drafts = _drafts(db, user)
    assert {p.created_via for p in drafts.values()} == {"chat"}
    assert [e["event"] for e in events] == ["post_created", "post_created"]
    assert {e["properties"]["post_id"] for e in events} == {p.id for p in drafts.values()}
    for e in events:
        props = e["properties"]
        post = drafts["5001"] if props["post_id"] == drafts["5001"].id else drafts["5002"]
        assert props["source"] == "chat" and "created_via" not in props
        assert props["platform"] == "x" and props["connection_id"] == connection.id
        assert props["char_count"] == len(post.content)
        # One product analytics event per post: a re-send collapses into it.
        assert e["uuid"] == created_event.event_uuid(post.id) and e["timestamp"] == post.created_at
        assert e["distinct_id"] == user.id

    # The same comments offered again (a reworded retry, another chat): the drafts
    # are replayed and rewritten, no second event.
    studio_replies.offer(db, user, [{"reply_to": "5001", "text": "thanks a lot!"}])
    assert len(events) == 2 and len(_drafts(db, user)) == 2


async def test_an_ai_app_reply_plan_fires_post_created_once(db, fake_redis, solo, events):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")

    body = await answer_replies(items=[{"reply_to": "5001", "text": "thanks!"}])
    assert body["will_send"] == 1

    post = _drafts(db, user)["5001"]
    assert len(events) == 1
    props = events[0]["properties"]
    assert props["post_id"] == post.id
    assert props["source"] == "mcp" and props["created_via"] == "mcp"

    await answer_replies(items=[{"reply_to": "5001", "text": "thanks!"}])
    assert len(events) == 1


def test_the_event_uuid_is_fixed_per_post():
    post_id = uuid.uuid4()
    assert created_event.event_uuid(post_id) == created_event.event_uuid(str(post_id)) != created_event.event_uuid(uuid.uuid4())
