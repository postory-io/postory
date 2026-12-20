"""Answering comments from a Studio chat (``services/studio_replies``)
on the same reply bodies ``answer_replies`` runs (``reply_plan_ops`` / ``reply_send_ops``).

Pinned here:

* a Studio token and an AI-app token never cross: neither surface spends or
  replays the other's;
* the Studio gate is the user's state, never the AI-app switches;
* the click checks the WHOLE batch's credits (the plan checks one delivery each);
* rule 4 — only comments under the user's own post — on the offer AND the click,
  a comment named by id too;
* the Studio draft key, and the replay telling Studio rows from grant-less
  API-key rows;
* the click re-plans with the edited text; Cancel deletes the drafts so the next
  offer is a fresh card; ``writing_profile`` is in the reply page, empty when off.

The pace lanes are off (``conftest._mcp_guards_off``); Celery is recorded.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.x_received_reply import XReceivedReply
from app.services import studio_replies
from app.services.studio_actions import StudioPrincipal
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401

pytestmark = pytest.mark.db


def _received(db, connection, pid: str, *, mine: bool = True, **kw) -> XReceivedReply:
    """A comment somebody left; ``mine`` — under the user's own post."""
    row = XReceivedReply(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=pid,
        conversation_id="4000",
        parent_post_id="4000",
        parent_kind="post",
        parent_text="my post about tea",
        root_is_mine=mine,
        author_id=f"9{pid}",
        author_username=kw.pop("author_username", f"fan{pid}"),
        text=kw.pop("text", "nice one!"),
        posted_at=datetime.now(timezone.utc) - timedelta(hours=3),
        **kw,
    )
    db.add(row)
    db.commit()
    return row


def _drafts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id).all()


def _deliveries(db, user) -> tuple[list, list]:
    db.expire_all()
    return (
        db.query(PublishTask).filter(PublishTask.user_id == user.id).all(),
        db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).all(),
    )


def _offer(db, user, *pairs):
    made, refused = studio_replies.offer(db, user, [{"reply_to": r, "text": t} for r, t in pairs])
    return made, refused, studio_replies.keep({}, made)


def _click(offers, made, *pairs):
    return made["offer_id"], [{"reply_to": r, "text": t} for r, t in pairs]


# --------------------------------------------------------------------------- #
# Offer → click → status
# --------------------------------------------------------------------------- #
def test_the_offer_sends_nothing_and_the_click_sends_the_edited_texts(db, fake_redis, solo, dispatched):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    made, refused, offers = _offer(db, user, ("5001", "thanks!"), ("5002", "ha, true"))

    assert refused == [] and len(made) == 1
    card = studio_replies.card(made[0])
    assert card["kind"] == "reply_offer" and "token" not in card
    assert card["account"].endswith("@me") and card["credits"] == 2 * card["credits_per_reply"]
    assert [r["draft"] for r in card["replies"]] == ["thanks!", "ha, true"]
    assert card["replies"][0]["parent_preview"] == "my post about tea"
    assert dispatched == [] and _deliveries(db, user) == ([], [])
    assert {p.content for p in _drafts(db, user)} == {"thanks!", "ha, true"}

    # The user edits the first reply on the card and sends both.
    offer_id, selected = _click(offers, made[0], ("5001", "thanks so much!"), ("5002", "ha, true"))
    out = studio_replies.confirm(db, user, offers, offer_id, selected)

    assert out["code"] == "sent", out
    assert out["sent"] == 1 and out["queued"] == 1
    status = out["cards"][0]
    assert status["kind"] == "reply_status" and status["task_ids"] == ["celery-1"]
    assert [r["status"] for r in status["replies"]] == ["publishing", "queued"]
    queued = status["replies"][1]
    assert queued["scheduled_post_id"] and queued["at"]
    tasks, slots = _deliveries(db, user)
    assert len(tasks) == 1 and len(slots) == 1 and len(dispatched) == 1
    assert slots[0].created_via == "chat" and tasks[0].created_via == "chat"
    # The re-plan reused the same drafts and took the edited text.
    sent_post = db.get(Post, tasks[0].post_id)
    assert sent_post.content == "thanks so much!" and len(_drafts(db, user)) == 2
    # The offer is spent: a second click sends nothing.
    again = studio_replies.confirm(db, user, out["offers"], offer_id, selected)
    assert again["code"] == "offer_spent" and len(dispatched) == 1


def test_an_unticked_comment_is_not_sent_and_its_draft_goes(db, fake_redis, solo, dispatched):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    made, _refused, offers = _offer(db, user, ("5001", "one"), ("5002", "two"))

    out = studio_replies.confirm(db, user, offers, *_click(offers, made[0], ("5002", "two")))

    assert out["code"] == "sent" and out["sent"] == 1 and out["queued"] == 0
    assert [p.reply_to_platform_post_id for p in _drafts(db, user)] == ["5002"]


def test_an_expired_offer_sends_nothing(db, fake_redis, solo, dispatched):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    made, _refused, offers = _offer(db, user, ("5001", "one"))

    later = datetime.now(timezone.utc) + timedelta(seconds=studio_replies.OFFER_TTL_SECONDS + 1)
    out = studio_replies.confirm(db, user, offers, *_click(offers, made[0], ("5001", "one")), now=later)

    assert out["code"] == "offer_expired" and out["cards"][0]["kind"] == "failure"
    assert dispatched == [] and _deliveries(db, user) == ([], [])


# --------------------------------------------------------------------------- #
# Credits: the whole batch
# --------------------------------------------------------------------------- #
def _second_channel(db, user):
    from tests.factories import make_x_connection

    connection = make_x_connection(db, user, platform_username="second_x")
    db.commit()
    return connection


def _ticks(made):
    return [(c["needs_credit"], c["covers"]) for c in map(studio_replies.card, made)]


# --------------------------------------------------------------------------- #
# Rule 4
# --------------------------------------------------------------------------- #
def test_the_offer_refuses_a_comment_not_under_the_users_own_post_even_by_id(db, fake_redis, solo):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "6001", mine=False)

    made, refused, _offers = _offer(db, user, ("5001", "ok"), ("6001", "no"), ("7777", "unknown"))

    assert [r["reply_to"] for r in made[0]["replies"]] == ["5001"]
    assert {r["reply_to"]: r["code"] for r in refused} == {"6001": "not_under_your_post", "7777": "not_found"}
    assert [p.reply_to_platform_post_id for p in _drafts(db, user)] == ["5001"]


def test_the_click_rechecks_rule_4_and_refuses_an_id_the_card_did_not_hold(db, fake_redis, solo, dispatched):
    user, connection, _grant = solo
    row = _received(db, connection, "5001")
    _received(db, connection, "6001", mine=False)
    made, _refused, offers = _offer(db, user, ("5001", "ok"))

    # An id the card never offered, sent from the browser: refused, nothing sent.
    smuggled = studio_replies.confirm(db, user, offers, *_click(offers, made[0], ("6001", "hi")))
    assert smuggled["code"] == "refreshed" and smuggled["reason"] == "changed"

    # The comment's thread turned out not to be the user's: refused on the click.
    made, _refused, offers = _offer(db, user, ("5001", "ok"))
    row.root_is_mine = False
    db.commit()
    out = studio_replies.confirm(db, user, offers, *_click(offers, made[0], ("5001", "ok")))

    assert out["code"] == "refreshed" and out["reason"] == "not_under_your_post"
    assert dispatched == [] and _deliveries(db, user) == ([], [])


# --------------------------------------------------------------------------- #
# Cancel
# --------------------------------------------------------------------------- #
def test_cancel_deletes_the_drafts_and_the_next_offer_is_a_fresh_card(db, fake_redis, solo, dispatched):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    made, _refused, offers = _offer(db, user, ("5001", "first try"))
    log = [{"ts": 1.0, "cards": [studio_replies.card(made[0])]}]

    marked = studio_replies.dismissed_log(log, made[0]["offer_id"])
    deleted, offers = studio_replies.dismiss(db, user, offers, made[0]["offer_id"])

    assert marked[0]["cards"][0]["dismissed"] is True and studio_replies.dismissed_log(log, "nope") is None
    assert deleted == 1 and _drafts(db, user) == [] and offers == {}
    again, refused, _offers = _offer(db, user, ("5001", "second try"))
    assert refused == [] and again[0]["offer_id"] != made[0]["offer_id"]
    reply = again[0]["replies"][0]
    assert reply["draft"] == "second try" and not reply["answered"] and reply["issue"] is None


# --------------------------------------------------------------------------- #
# The token surfaces, the gate, the draft key, the replay
# --------------------------------------------------------------------------- #
async def test_a_studio_token_is_refused_to_an_ai_app_and_the_reverse(db, fake_redis, solo, dispatched):
    from app.mcp.errors import McpFailure
    from app.mcp.reply_send_ops import run_send
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")

    made, _refused, _offers = _offer(db, user, ("5001", "from the chat"))
    with pytest.raises(ToolError) as raised:
        await answer_replies(confirmation_token=made[0]["token"])
    assert json.loads(str(raised.value))["code"] == "confirmation_mismatch"

    planned = await answer_replies(items=[{"reply_to": "5002", "text": "from the app"}])
    with pytest.raises(McpFailure) as refused:
        run_send(StudioPrincipal(user_id=user.id), {"confirmation_token": planned["confirmation_token"]})
    assert refused.value.code == "confirmation_mismatch"
    assert dispatched == []
    # Neither refusal burnt the token: each still sends where it belongs.
    sent = await answer_replies(confirmation_token=planned["confirmation_token"])
    assert sent["sent"] == 1 and len(dispatched) == 1


async def test_the_studio_gate_ignores_the_ai_app_switches(db, fake_redis, solo, monkeypatch):
    from app.config import settings
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    monkeypatch.setattr(settings, "mcp_publish_enabled", False)
    monkeypatch.setattr(settings, "mcp_writes_enabled", False)
    user.mcp_access_paused_at = datetime.now(timezone.utc)
    db.commit()

    with pytest.raises(ToolError):
        await answer_replies(items=[{"reply_to": "5001", "text": "app"}])
    made, refused, _offers = _offer(db, user, ("5001", "chat"))

    assert refused == [] and made[0]["token"] and made[0]["replies"][0]["issue"] is None


def test_the_studio_draft_key_is_its_own(solo):
    from types import SimpleNamespace

    from app.mcp.reply_plan_ops import draft_key
    from app.mcp.reply_publish_ops import DRAFT_NS

    user, connection, _grant = solo
    studio = draft_key(StudioPrincipal(user_id=user.id), connection, "5001")
    api_key = draft_key(SimpleNamespace(grant_id=None, in_app=False), connection, "5001")

    assert studio == uuid.uuid5(DRAFT_NS, f"studio:{user.id}:{connection.id}:5001")
    assert studio != api_key


def test_the_replay_tells_studio_rows_from_grant_less_api_rows(db, fake_redis, solo, dispatched):
    from types import SimpleNamespace

    from app.mcp.reply_send_ops import _ours, run_send

    user, connection, _grant = solo
    studio = StudioPrincipal(user_id=user.id)
    api_key = SimpleNamespace(grant_id=None, created_via="api", in_app=False)
    assert _ours(SimpleNamespace(mcp_grant_id=None, created_via="chat"), studio)
    assert not _ours(SimpleNamespace(mcp_grant_id=None, created_via="api"), studio)
    assert not _ours(SimpleNamespace(mcp_grant_id=None, created_via="chat"), api_key)

    # A Studio send replays as itself: the same token read back, nothing re-sent.
    _received(db, connection, "5001")
    made, _refused, _offers = _offer(db, user, ("5001", "once"))
    first = run_send(studio, {"confirmation_token": made[0]["token"]})
    again = run_send(studio, {"confirmation_token": made[0]["token"]})

    assert first["sent"] == 1 and again.get("replayed") is True and again["sent"] == 1
    assert len(dispatched) == 1


# --------------------------------------------------------------------------- #
# writing_profile
# --------------------------------------------------------------------------- #
async def test_the_reply_page_carries_the_writing_profile_and_empty_when_off(db, fake_redis, solo, monkeypatch):
    from app.mcp.tools_received import get_replies_to_answer
    from app.services import voice_profile

    _user, connection, _grant = solo
    _received(db, connection, "5001")

    body = await get_replies_to_answer()
    assert body["writing_profile"] == ""

    monkeypatch.setattr(voice_profile, "usable_voice_text", lambda _db, _conn: "Short, warm, no emoji.")
    body = await get_replies_to_answer()
    assert body["writing_profile"] == "Short, warm, no emoji."


def test_the_card_prices_only_the_replies_it_can_send():
    """A blocked reply (answered, a reconnect, not under the user's post) costs
    nothing on the card; one the user fixes on the card (too long) still counts."""
    replies = [
        {"answered": False, "issue": None},
        {"answered": False, "issue": "too_long"},
        {"answered": False, "issue": "reconnect_required"},
        {"answered": False, "issue": "not_under_your_post"},
        {"answered": True, "issue": None},
    ]
    assert [studio_replies.sendable(r) for r in replies] == [True, True, False, False, False]


# --------------------------------------------------------------------------- #
# Another planner's unsent draft gives way (the owner's decision)
# --------------------------------------------------------------------------- #
async def test_a_chat_offers_leftover_draft_gives_way_to_an_ai_app(db, fake_redis, solo, dispatched):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    _offer(db, user, ("5001", "from the chat"))

    body = await answer_replies(items=[{"reply_to": "5001", "text": "from the app"}])

    assert body["will_send"] == 1 and body["refused"] == 0, body
    assert [(p.content, p.created_via) for p in _drafts(db, user)] == [("from the app", "mcp")]


async def test_an_ai_apps_leftover_draft_gives_way_to_the_chat(db, fake_redis, solo, dispatched):
    from app.mcp.tools_reply import answer_replies

    user, connection, _grant = solo
    _received(db, connection, "5001")
    await answer_replies(items=[{"reply_to": "5001", "text": "from the app"}])

    made, refused, _offers = _offer(db, user, ("5001", "from the chat"))

    assert refused == [] and made[0]["replies"][0]["issue"] is None, made
    assert [(p.content, p.created_via) for p in _drafts(db, user)] == [("from the chat", "chat")]


def test_a_composer_draft_still_holds_the_comment(db, fake_redis, solo, dispatched):
    from tests.factories import make_post

    user, connection, _grant = solo
    _received(db, connection, "5001")
    mine = make_post(db, user, content="my own words", social_connection_id=connection.id)
    mine.reply_to_platform_post_id = "5001"
    mine.created_via = "web"
    db.commit()

    made, _refused, _offers = _offer(db, user, ("5001", "from the chat"))

    assert made[0]["replies"][0]["issue"] == "reply_target_taken", made
    assert [p.content for p in _drafts(db, user)] == ["my own words"]


def test_all_reads_every_channel_not_only_the_chats(db, solo):
    from app.agents.tools.reply_tools import _channels
    from tests.factories import make_x_connection

    user, connection, _grant = solo
    other = make_x_connection(db, user, platform_user_id="2", platform_username="other")
    db.commit()

    chat_only = _channels(str(user.id), [str(connection.id)], "")
    every = _channels(str(user.id), [str(connection.id)], "all")

    assert [c["id"] for c in chat_only] == [str(connection.id)]
    assert {c["id"] for c in every} == {str(connection.id), str(other.id)}


def test_a_reply_the_card_cannot_send_keeps_no_draft(db, fake_redis, solo):
    user, connection, _grant = solo
    _received(db, connection, "5001")
    _received(db, connection, "5002")
    made, _refused, _offers = _offer(db, user, ("5001", "one"), ("5002", "two"))
    blocked, fixable = (dict(r) for r in made[0]["replies"])
    # A refused plan line carries no post_id: the draft is found by its key.
    blocked["issue"], blocked["post_id"], fixable["issue"] = "reconnect_required", None, "too_long"

    out = studio_replies._drop_blocked_drafts(db, user, connection, [blocked, fixable])

    assert out[0]["post_id"] is None and out[1]["post_id"]
    assert [p.reply_to_platform_post_id for p in _drafts(db, user)] == ["5002"]


def test_a_cancel_rechecks_under_the_post_lock(db, fake_redis, solo, dispatched, monkeypatch):
    """Two chats share one reply draft. Another chat's send that queues it while
    this Cancel waits for the post's lock is seen under the lock: the draft and its
    pending delivery stay (Codex)."""
    import app.services.posts.locking as locking
    from tests.factories.scheduling import make_scheduled_post

    user, connection, _grant = solo
    _received(db, connection, "5001")
    made, _refused, offers = _offer(db, user, ("5001", "from chat A"))
    pid = uuid.UUID(made[0]["replies"][0]["post_id"])
    real_lock, queued = locking.lock_post, []

    def lock_while_chat_b_queues(session, user_id, post_id):
        if not queued:  # chat B's send commits while A waits for the row
            queued.append(make_scheduled_post(session, user, session.get(Post, post_id), connection))
            session.commit()
        return real_lock(session, user_id, post_id)

    monkeypatch.setattr(locking, "lock_post", lock_while_chat_b_queues)
    deleted, _offers = studio_replies.dismiss(db, user, offers, made[0]["offer_id"])

    assert deleted == 0 and [p.id for p in _drafts(db, user)] == [pid]
    assert [s.post_id for s in _deliveries(db, user)[1]] == [pid]


def test_an_issue_the_card_cannot_fix_wins_over_one_it_can():
    """A reply both too long and needing a reconnect is blocked: not counted in
    the card's price, not sendable (Codex)."""
    def preflight(*codes):
        return {"code": "preflight_failed", "issues": [{"code": c} for c in codes]}

    both = studio_replies._issue(preflight("text_too_long", "reconnect_required"))
    assert both == "reconnect_required"
    assert not studio_replies.sendable({"answered": False, "issue": both})
    assert studio_replies._issue(preflight("credit_limit", "text_too_long")) == "too_long"
    assert studio_replies._issue(preflight("credit_limit")) == "credit_limit"
    assert studio_replies._issue({"code": "reconnect_required"}) == "reconnect_required"


def test_a_send_rereads_the_draft_under_the_post_lock(db, fake_redis, solo, dispatched, monkeypatch):
    """Another chat's Cancel deletes the shared reply draft after this send
    loaded it: the direct send re-reads it under the post's row lock and makes
    no delivery for a post that is gone (Codex, the direct path)."""
    from sqlalchemy import text

    import app.mcp.reply_send_ops as send_ops

    user, connection, _grant = solo
    _received(db, connection, "5001")
    made, _refused, offers = _offer(db, user, ("5001", "thanks!"))
    real_reconfirm = send_ops._reconfirm

    def reconfirm_then_chat_a_cancels(session, caller, u, post, target, entry):
        pf = real_reconfirm(session, caller, u, post, target, entry)
        session.execute(text("DELETE FROM posts WHERE id = :p AND user_id = :u"), {"p": post.id, "u": u.id})
        return pf

    monkeypatch.setattr(send_ops, "_reconfirm", reconfirm_then_chat_a_cancels)
    out = studio_replies.confirm(db, user, offers, *_click(offers, made[0], ("5001", "thanks!")))

    assert out["code"] == "sent" and out["sent"] == 0 and out["failed"] == 1, out
    assert out["cards"][0]["replies"][0]["code"] == "not_found"
    assert _deliveries(db, user) == ([], []) and dispatched == []
