"""The chat finds a comment newer than the last refresh.

* ``reply_tools._read_channel`` reads a named post live first (``received_live``)
  and then the store without the whole-channel refresh; X is never read live;
* "no comments" from saved data says the data's time, the next refresh and the
  free check of one post by its link;
* a message that is only a link to the user's own post is CONSULT on a consultant
  surface (``own_post_link``), never three new posts; anyone else's link keeps
  the router's intent.

No model call, no database: the MCP body and the live read are replaced.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.agents.graph.intent_router import ASSIST_ROUTE
from app.agents.graph.pipeline import own_post_link as opl
from app.agents.graph.pipeline.assist_source import turn_link_facts
from app.agents.graph.routing import route_mapper
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools import account_data, reply_tools
from app.services.x_data import received_live
from tests.factories.graph_pipeline_harness import graph_state
from tests.support.fakes.graph import FakeCtx

USER = "22222222-2222-2222-2222-222222222222"
BSKY = {"id": "b1", "platform": "bluesky", "handle": "me.bsky.social", "label": "Bluesky @me.bsky.social",
        "max_chars": 300}
X = {"id": "x1", "platform": "x", "handle": "me", "label": "X @me", "max_chars": 280}
LINK = "https://bsky.app/profile/me.bsky.social/post/root1"
#: The channel's last refresh, 10 minutes ago: its next one is 50 minutes away.
REFRESHED = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=10)
URI = "at://did:plc:me/app.bsky.feed.post/root1"


class _Caller:
    user_id = USER


@pytest.fixture
def plumbing(monkeypatch):
    """The MCP body's calls and the live reads, recorded."""
    calls: dict = {"op": [], "live": []}
    reply: dict = {"items": [], "total": 0, "freshness": {
        "stale": False, "last_refreshed_at": REFRESHED.isoformat()}}

    async def run_op(name, caller, **kwargs):
        calls["op"].append(kwargs)
        return reply

    def read_post(user_id, connection_id, post):
        calls["live"].append((connection_id, post))
        return {"status": "checked", "post_id": URI, "new": 1, "found": 1}

    monkeypatch.setattr(account_data, "run_op", run_op)
    monkeypatch.setattr(account_data, "_channel_facts", lambda *_a: {"zone": ZoneInfo("UTC"), "reconnect": False})
    monkeypatch.setattr(received_live, "read_post", read_post)
    return calls, reply


def _read(chan, post=""):
    return asyncio.run(reply_tools._read_channel({}, _Caller(), chan, post=post, limit=10))


def test_a_named_bluesky_post_is_read_live_and_the_channel_not_refreshed(plumbing):
    calls, reply = plumbing
    reply["items"] = [{"id": "at://did:plc:fan/app.bsky.feed.post/c1", "text": "nice!",
                       "author": {"username": "fan.bsky.social"}}]

    out = _read(BSKY, LINK)

    assert calls["live"] == [("b1", LINK)]
    assert calls["op"][0]["post_id"] == URI, "the store is read for the post the live read resolved"
    assert calls["op"][0]["refresh"] is False, "no 1-credit refresh on top of the free live read"
    assert out["post_checked_live"]["new_comments"] == 1
    assert [c["reply_to"] for c in out["comments"]] == ["at://did:plc:fan/app.bsky.feed.post/c1"]


def test_an_x_post_is_never_read_live_and_keeps_the_refresh_rule(plumbing):
    calls, _ = plumbing

    out = _read(X, "https://x.com/me/status/123")

    assert calls["live"] == []
    assert calls["op"][0]["refresh"] is True and calls["op"][0]["post_id"] == "https://x.com/me/status/123"
    assert "post_checked_live" not in out


def test_no_comments_in_saved_data_says_its_time_the_next_refresh_and_the_free_check(plumbing):
    out = _read(BSKY)

    say = out["freshness"]["tell_user"]
    then, after = (REFRESHED.strftime("%Y-%m-%d %H:%M"), (REFRESHED + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"))
    assert then in say and after in say, say
    assert "link" in say and "free" in say
    assert out["freshness"]["next_refresh_local"] == after


def test_a_next_refresh_already_due_is_not_named(plumbing):
    _, reply = plumbing
    reply["freshness"] = {"stale": True, "received_replies": {
        "last_refresh_at": (REFRESHED - timedelta(hours=3)).isoformat()}}

    out = _read(BSKY)

    assert "next_refresh_local" not in out["freshness"]
    assert "next refresh" not in out["freshness"]["tell_user"]
    # On X no post is checked for free: the offer is not made.
    assert "link" not in _read(X)["freshness"]["tell_user"]


def test_a_live_checked_post_with_no_comment_says_it_was_checked_now(plumbing):
    out = _read(BSKY, LINK)

    assert "checked this post live" in out["freshness"]["tell_user"]


def test_a_failed_live_read_falls_back_to_the_store_and_says_so(plumbing, monkeypatch):
    calls, _ = plumbing
    monkeypatch.setattr(received_live, "read_post", lambda *_a: {"status": "failed", "stop": "http_502"})

    out = _read(BSKY, LINK)

    assert calls["op"][0]["refresh"] is True and calls["op"][0]["post_id"] == LINK
    assert out["post_live_check_failed"] == "http_502"


def test_a_post_read_live_that_no_refresh_saved_yet_is_no_error(plumbing, monkeypatch):
    async def refused(*_a, **_k):
        raise account_data.AccountDataError("post_not_found", "no such post")

    monkeypatch.setattr(account_data, "run_op", refused)

    out = _read(BSKY, LINK)

    assert "error" not in out and out["comments"] == []


# --------------------------------------------------------------------------- #
# A bare link to the user's own post
# --------------------------------------------------------------------------- #
ACCOUNTS = [
    {"id": "b1", "platform": "bluesky", "username": "me.bsky.social"},
    {"id": "t1", "platform": "threads", "username": "me_t"},
    {"id": "x1", "platform": "x", "username": "MeOnX"},
]


def _state(source="agent", message=LINK):
    return graph_state(studio_source=source, _turn_message=message, **{CONNECTED_ACCOUNTS_KEY: ACCOUNTS})


@pytest.mark.parametrize("message, account", [
    (LINK, "b1"),
    ("bsky.app/profile/ME.bsky.social/post/abc", "b1"),
    ("https://www.threads.com/@me_t/post/DAbCdEfGh12", "t1"),
    ("https://x.com/meonx/status/1900000000000000000", "x1"),
])
def test_a_bare_link_to_the_users_own_post_is_found(message, account):
    assert opl.own_post_link(_state(message=message), message)["id"] == account


@pytest.mark.parametrize("message", [
    "https://bsky.app/profile/someone.bsky.social/post/abc",  # another user's post
    "answer the comments https://bsky.app/profile/someone.bsky.social/post/abc",
    "https://bsky.app/profile/me.bsky.social",                 # the profile, not a post
    "https://example.com/me.bsky.social/post/1",
])
def test_anything_else_is_not_an_own_post_link(message):
    assert opl.own_post_link(_state(message=message), message) is None


def test_route_mapper_sends_a_bare_own_post_link_to_the_assistant_not_create():
    state = _state()

    event = route_mapper(FakeCtx(state), {"intent": "CREATE", "reason": "a link to write from"})

    assert event.actions.route == ASSIST_ROUTE
    assert state[opl.OWN_POST_LINK_KEY]["id"] == "b1"
    facts = turn_link_facts(state)
    assert "OWN post" in facts and 'channel="b1"' in facts and "get_replies_to_answer" in facts


def test_route_mapper_keeps_create_for_a_strangers_link_and_in_a_link_project():
    stranger = _state(message="https://bsky.app/profile/someone.bsky.social/post/abc")
    assert route_mapper(FakeCtx(stranger), {"intent": "CREATE", "reason": "x"}).actions.route == "CREATE"
    assert stranger[opl.OWN_POST_LINK_KEY] is None
    # A "Write from a link" project: a link is post material there.
    link_project = _state(source="link")
    assert route_mapper(FakeCtx(link_project), {"intent": "CREATE", "reason": "x"}).actions.route == "CREATE"


# --------------------------------------------------------------------------- #
# round 2: a link to the user's own post WITH words, and the language
# --------------------------------------------------------------------------- #
WORDS = f"відповідай на коментарі під цим постом {LINK}"


@pytest.fixture
def cancels(monkeypatch):
    """The route mapper's prefetch cancels, by reason."""
    from app.agents.graph import routing

    seen: list[str] = []
    monkeypatch.setattr(routing, "cancel_link_prefetch", lambda _ctx, why: seen.append(why))
    return seen


def test_an_own_post_link_with_words_is_found_not_bare():
    link = opl.own_post_link(_state(message=WORDS), WORDS)
    assert link["id"] == "b1" and link["url"] == LINK and link["bare"] is False
    assert opl.own_post_link(_state(), LINK)["bare"] is True


def test_an_own_post_link_with_words_on_consult_is_not_read_as_a_web_page(cancels, monkeypatch):
    from app.agents.graph.pipeline import assist_source, context as link_context

    state = _state(message=WORDS)
    event = route_mapper(FakeCtx(state), {"intent": "CONSULT", "reason": "answer comments"})

    assert event.actions.route == ASSIST_ROUTE
    assert state[opl.OWN_POST_LINK_KEY]["url"] == LINK
    assert "a link to the user's own post" in cancels, "the prefetch's page read is stopped"

    reads: list[str] = []

    async def read_turn_link(_ctx, url):
        reads.append(url)
        return ""

    monkeypatch.setattr(link_context, "read_turn_link", read_turn_link)
    monkeypatch.setattr(assist_source, "needs_reread", lambda _s: False)

    async def run():
        return [e async for e in assist_source.assist_source_node(FakeCtx(state), None)]

    asyncio.run(run())
    assert reads == [], "no web-page read (no web_page surcharge) for the user's own post"
    facts = turn_link_facts(state)
    assert "OWN post" in facts and "not read as a web page" in facts and 'channel="b1"' in facts
    assert "no other words" not in facts


def test_an_own_post_link_with_words_keeps_the_routers_intent_and_create_reads_it(cancels):
    state = _state(message=f"write a follow-up to {LINK}")
    assert route_mapper(FakeCtx(state), {"intent": "CREATE", "reason": "x"}).actions.route == "CREATE"
    assert state[opl.OWN_POST_LINK_KEY] is None
    assert "a link to the user's own post" not in cancels, "the writer reads the post's text"


def test_a_strangers_link_with_words_keeps_the_page_read(cancels, monkeypatch):
    from app.agents.graph.pipeline import assist_source, context as link_context

    other = "https://bsky.app/profile/someone.bsky.social/post/abc"
    state = _state(message=f"що думаєш про цей пост {other}")
    assert route_mapper(FakeCtx(state), {"intent": "CONSULT", "reason": "x"}).actions.route == ASSIST_ROUTE
    assert state[opl.OWN_POST_LINK_KEY] is None and cancels == []

    reads: list[str] = []

    async def read_turn_link(_ctx, url):
        reads.append(url)
        return ""

    monkeypatch.setattr(link_context, "read_turn_link", read_turn_link)
    monkeypatch.setattr(link_context, "link_read_pending", lambda *_a: False)

    async def run():
        return [e async for e in assist_source.assist_source_node(FakeCtx(state), None)]

    asyncio.run(run())
    assert reads == [other]


def _read_in(state, chan, post=""):
    return asyncio.run(reply_tools._read_channel(state, _Caller(), chan, post=post, limit=10))


def test_the_no_comments_line_names_the_chats_language(plumbing):
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY

    checked = _read_in({REPLY_LANGUAGE_KEY: "Ukrainian"}, BSKY, LINK)["freshness"]["tell_user"]
    assert "checked this post live" in checked and checked.endswith("Say it in Ukrainian.")
    saved = _read_in({REPLY_LANGUAGE_KEY: "Ukrainian"}, BSKY)["freshness"]["tell_user"]
    assert saved.endswith("Say it in Ukrainian.")


def test_with_no_kept_language_the_ui_language_is_named_and_with_neither_none(plumbing):
    from app.agents.shared.constants import UI_LOCALE_KEY

    assert _read_in({UI_LOCALE_KEY: "uk"}, BSKY)["freshness"]["tell_user"].endswith("Say it in Ukrainian.")
    assert "Say it in" not in _read_in({}, BSKY)["freshness"]["tell_user"]


def test_on_a_v2_turn_the_agent_tells_the_language_not_the_ui(plumbing):
    from app.agents.shared.constants import UI_LOCALE_KEY
    from app.agents.shared.state_helpers import AGENT_V2_TURN_KEY

    line = _read_in({UI_LOCALE_KEY: "en", AGENT_V2_TURN_KEY: True}, BSKY)["freshness"]["tell_user"]
    assert "English" not in line and line.endswith(f"Say it in {reply_tools.ANSWER_LANGUAGE}.")


def test_a_later_turn_still_sees_the_drafts_on_the_card(monkeypatch):
    from google.genai import types

    from app.agents.graph.agent_v2.history import without_tool_rounds

    reply = {"reply_to": "42", "draft": "Slow — but right.", "answered": False, "issue": None}
    made = [{"offer_id": "o1", "account": "X @me", "replies": [reply], "credits": 0.0, "needs_credit": False}]
    monkeypatch.setattr(reply_tools, "_offer", lambda *_a: (made, []))
    monkeypatch.setattr("app.services.studio_replies.card", lambda m: {"type": "reply_offer"})
    ctx = type("Ctx", (), {"state": {"_user_id": "u"}})()
    result = asyncio.run(reply_tools.propose_replies(ctx, [{"reply_to": "42", "text": "Slow — but right."}]))
    part = types.Part(function_response=types.FunctionResponse(name="propose_replies", response=result))
    assert "Slow — but right." in without_tool_rounds(types.Content(role="user", parts=[part])).parts[0].text


def test_the_reply_language_is_kept_over_the_ui_and_given_with_the_result(plumbing, monkeypatch):
    from types import SimpleNamespace

    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, known_reply_language
    from app.agents.shared.constants import UI_LOCALE_KEY

    assert known_reply_language({REPLY_LANGUAGE_KEY: "Spanish", UI_LOCALE_KEY: "uk"}) == "Spanish"
    monkeypatch.setattr(account_data, "studio_caller", lambda *_a, **_k: _Caller())
    monkeypatch.setattr(reply_tools, "_channels", lambda *_a: [BSKY])
    monkeypatch.setattr("app.services.sessions.accounts.chat_account_ids", lambda _s: ["b1"])
    ctx = SimpleNamespace(state={REPLY_LANGUAGE_KEY: "Ukrainian"})

    out = asyncio.run(reply_tools.get_replies_to_answer(ctx, post=LINK))

    assert out["reply_language"] == "Ukrainian"
