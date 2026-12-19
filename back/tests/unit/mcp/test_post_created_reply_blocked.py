"""A chat reply draft the card cannot send fires no ``post_created``.

Made ``reply_plan_ops._draft_for`` capture right after ``create_post``. For
Postory's chat (``studio_replies.offer``) a line its preflight refuses with an
issue the card cannot fix (a reconnect, a daily cap) has its draft deleted by
``_drop_blocked_drafts`` right after the plan, so the event fired for a post the
user never had. ANALYTICS' meaning: ``post_created`` is a post the user has or
had. The chat now fires for the drafts that remain; an AI app's refused draft
stays in the calendar and still fires at once. Dev sends no product analytics events,
so the proof spies on the capture call.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.x_received_reply import XReceivedReply
from app.services import studio_replies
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


@pytest.fixture()
def refuse(monkeypatch):
    """``refuse(ref, code)``: the preflight of the reply to ``ref`` carries ``code``."""
    from app.services.publish import preflight as preflight_mod

    real = preflight_mod.preflight
    codes: dict[str, str] = {}

    def fake(db, user, post, target, **kw):
        pf = real(db, user, post, target, **kw)
        code = codes.get(str(post.reply_to_platform_post_id))
        if code:
            pf.issues.append(preflight_mod.PreflightIssue(
                field="post", code=code, message=code, exc=RuntimeError(code)))
        return pf

    monkeypatch.setattr(preflight_mod, "preflight", fake)
    return codes.__setitem__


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


def _offer(db, user, *pairs):
    return studio_replies.offer(db, user, [{"reply_to": r, "text": t} for r, t in pairs])


def test_a_blocked_chat_reply_leaves_no_draft_and_no_event(db, fake_redis, solo, events, refuse):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    refuse("5001", "reconnect_required")

    made, refused = _offer(db, user, ("5001", "thanks!"))

    assert refused == [] and made[0]["replies"][0]["issue"] == "reconnect_required"
    assert _drafts(db, user) == {}
    assert events == []


@pytest.mark.parametrize("code, issue", [("text_too_long", "too_long"), ("credit_limit", "credit_limit")])
def test_a_fixable_chat_reply_keeps_its_draft_and_fires_once(db, fake_redis, solo, events, refuse, code, issue):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    refuse("5001", code)

    made, _refused = _offer(db, user, ("5001", "thanks!"))

    assert made[0]["replies"][0]["issue"] == issue
    post = _drafts(db, user)["5001"]
    assert [e["properties"]["post_id"] for e in events] == [post.id]
    props = events[0]["properties"]
    assert props["source"] == "chat" and "created_via" not in props
    assert props["platform"] == "x" and props["connection_id"] == connection.id


def test_a_clean_line_fires_once_and_a_re_offer_fires_none(db, fake_redis, solo, events, refuse):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    refuse("5002", "reconnect_required")

    _offer(db, user, ("5001", "thanks!"), ("5002", "ha"))

    drafts = _drafts(db, user)
    assert set(drafts) == {"5001"}
    assert [e["properties"]["post_id"] for e in events] == [drafts["5001"].id]

    # The same comment again (replayed key, reworded): no second event.
    _offer(db, user, ("5001", "thanks a lot!"))
    assert len(events) == 1 and set(_drafts(db, user)) == {"5001"}


def test_a_click_that_remakes_a_deleted_draft_fires_once(db, fake_redis, solo, dispatched, events):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    made, _refused = _offer(db, user, ("5001", "thanks!"))
    offers = studio_replies.keep({}, made)
    assert len(events) == 1
    # Another chat's Cancel deletes the shared draft before this card's click.
    studio_replies._delete_drafts(db, user, made[0]["replies"])
    assert _drafts(db, user) == {}

    out = studio_replies.confirm(
        db, user, offers, made[0]["offer_id"], [{"reply_to": "5001", "text": "thanks!"}]
    )

    assert out["code"] == "sent"
    post = _drafts(db, user)["5001"]
    assert [e["properties"]["post_id"] for e in events][1:] == [post.id]


async def test_an_ai_apps_refused_draft_still_fires_once(db, fake_redis, solo, events, refuse):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    refuse("5001", "reconnect_required")

    body = await answer_replies(items=[{"reply_to": "5001", "text": "thanks!"}])

    assert body["will_send"] == 0
    post = _drafts(db, user)["5001"]  # its refused draft stays in the calendar
    assert [e["properties"]["post_id"] for e in events] == [post.id]
    assert events[0]["properties"]["source"] == "mcp"
