"""Agent v2's RSS feeds and writing-profile rebuild: the ``feed`` action and
``get_my_settings`` part feeds run the MCP feed tools' bodies (feed_ops), the ``data`` rebuild_profile runs
``refresh_voice_profile``'s body — priced first, started only on the user's yes to that price.
No model call: the operations are stubbed at ``run_op``."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import feed_adapters as fa, media_data_adapters as mda, tools
from app.agents.graph.agent_v2.actions import Batch, DataAction, FeedAction
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools import account_data
from app.agents.tools.account_data import AccountDataError

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
X, THREADS, FEED = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
ACCOUNTS = [{"id": X, "platform": "x", "username": "me"}, {"id": THREADS, "platform": "threads", "username": "me.t"}]
URL = "https://example.com/feed.xml"


def _state(**extra):
    return {"_user_id": UID, CONNECTED_ACCOUNTS_KEY: ACCOUNTS, "social_connection_id": X,
            "social_connection_platform": "x", "posts": [], **extra}


def _event(author, invocation):
    return SimpleNamespace(author=author, invocation_id=invocation)


def _turn(n, **state):
    events = [e for i in range(1, n) for e in (_event("user", f"inv-{i}"), _event("chat_agent", f"inv-{i}"))]
    return SimpleNamespace(state=_state(**state), invocation_id=f"inv-{n}",
                           session=SimpleNamespace(id="s1", events=[*events, _event("user", f"inv-{n}")]))


@pytest.fixture
def ops(monkeypatch):
    calls: list[tuple[str, object, dict]] = []
    answer: dict = {}

    async def fake(name, caller, **kwargs):
        calls.append((name, caller, kwargs))
        out = answer.get(name, {})
        if isinstance(out, Exception):
            raise out
        return out(kwargs) if callable(out) else out

    async def said(state, text, *a, **k):
        return text

    monkeypatch.setattr(account_data, "run_op", fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", said)
    return SimpleNamespace(calls=calls, answer=answer)


async def _all(gen):
    return [item async for item in gen]


def _codes(message, *actions):
    return [(e["field"], e["code"]) for e in check_batch({**_state(), "_turn_message": message}, list(actions), [])]


def _feed(op="create", quote="add it", **kw):
    return FeedAction(kind="feed", op=op, quote=quote, **kw)


ROW = {"id": FEED, "url": URL, "title": "Example News", "connection_ids": [X], "mode": "draft", "is_active": True,
       "status": "active", "drafted_count": 0, "waiting_count": 0}


# --- the actions parse and are checked --------------------------------------------------------- #
def test_the_batch_takes_feed_and_profile_rebuild_actions():
    batch = Batch.model_validate({"actions": [
        {"kind": "feed", "op": "create", "url": URL, "accounts": [X], "quote": "add"},
        {"kind": "data", "op": "rebuild_profile", "account": X, "quote": "refresh my writing style"},
    ]})
    assert [type(a) for a in batch.actions] == [FeedAction, DataAction]
    assert batch.actions[1].op == "rebuild_profile"


def test_a_feed_is_added_only_from_a_link_the_user_sent():
    msg = f"add the RSS feed {URL} for my X account as drafts"
    assert _codes(msg, _feed(url=URL, accounts=[X], quote="add the RSS feed")) == []
    assert _codes(msg, _feed(url="https://other.com/rss", quote="add the RSS feed")) == [("url", "link_not_sent")]
    assert _codes(msg, _feed(quote="add the RSS feed")) == [("url", "needs_feed_link")]
    for words in ("@me", "x"):  # an account is its id, never a handle or network word
        assert _codes(msg, _feed(url=URL, accounts=[words], quote="add the RSS feed")) \
            == [("accounts", "unknown_account")]


def test_a_change_to_a_feed_names_it_and_what_changes():
    assert _codes("check it now", _feed(op="check", quote="check it now")) == [("feed", "needs_feed")]
    assert _codes("check it now", _feed(op="check", feed=FEED, quote="check it now")) == []
    assert _codes("change it", _feed(op="update", feed=FEED, quote="change it")) \
        == [("accounts", "needs_feed_change")]
    assert _codes("turn it off", _feed(op="update", feed=FEED, on=False, quote="turn it off")) == []
    assert _codes("remove it", _feed(op="delete", feed=FEED, quote="remove it")) == []


# --- feeds through feed_ops' own bodies -------------------------------------------------------- #
def test_the_feed_ops_caller_may_publish_and_the_chats_other_caller_may_not():
    from app.mcp.registry import SCOPE_PUBLISH

    assert SCOPE_PUBLISH in fa.feed_caller(_state()).scopes
    assert SCOPE_PUBLISH not in account_data.chat_caller(_state()).scopes
    assert fa.feed_caller({"_user_id": "nope"}) is None


async def test_create_with_a_name_saves_it_by_update_feed_and_says_the_saved_title(ops):
    ops.answer["create_feed"] = {"feed": ROW, "poll": {"seeded": 3}}
    ops.answer["update_feed"] = lambda kw: {"feed": {**ROW, "title": kw["title"]}}
    [result] = await _all(fa.run_feed(_turn(1), _feed(url=URL, name="Weekly reads"), {}))
    assert [(c[0], c[2]) for c in ops.calls] == [
        ("create_feed", {"url": URL, "connection_ids": [X], "mode": "draft"}),
        ("update_feed", {"feed_id": FEED, "title": "Weekly reads"})]
    assert ops.calls[1][1].in_app
    assert result.ok and result.text.startswith("I'm following Weekly reads for ")


async def test_create_without_a_name_keeps_the_feeds_own_title(ops):
    ops.answer["create_feed"] = {"feed": ROW, "poll": {"seeded": 3}}
    [result] = await _all(fa.run_feed(_turn(1), _feed(url=URL), {}))
    assert [c[0] for c in ops.calls] == ["create_feed"]
    assert result.ok and result.text.startswith("I'm following Example News for ")


async def test_a_failed_rename_after_the_create_says_it_is_followed_under_its_own_title(ops):
    ops.answer["create_feed"] = {"feed": ROW, "poll": {"seeded": 3}}
    ops.answer["update_feed"] = AccountDataError("rate_limited", "Too many changes.")
    [result] = await _all(fa.run_feed(_turn(1), _feed(url=URL, name="Weekly reads"), {}))
    assert result.ok and result.text.startswith("I'm following Example News for ")
    assert "couldn't name it Weekly reads, so it keeps its own title" in result.text


@pytest.mark.parametrize("code, line", [
    ("feed_exists", "You already follow that feed."),
    ("feed_unreadable", "Postory couldn't read that link as an RSS or Atom feed. Nothing was saved."),
    ("feed_limit", "You follow 10 feeds, the most allowed: remove one to add another."),
    ("rate_limited", "You have reached Postory's limit of 20 new feeds per hour."),
    ("not_found", fa.NOT_FOUND_LINE),
])
async def test_a_refused_feed_change_says_why_in_the_users_words(ops, code, line):
    ops.answer["create_feed"] = AccountDataError(code, "You have reached Postory's limit of 20 new feeds per hour.")
    [result] = await _all(fa.run_feed(_turn(1), _feed(url=URL, accounts=[THREADS]), {}))
    assert not result.ok and result.code == code and result.text == line


async def test_update_sends_only_what_changes(ops):
    ops.answer["update_feed"] = {"feed": {**ROW, "is_active": False, "mode": "queue"}}
    [result] = await _all(fa.run_feed(_turn(1), _feed(op="update", feed=FEED, mode="queue", on=False), {}))
    assert ops.calls[0][0] == "update_feed"
    assert ops.calls[0][2] == {"feed_id": FEED, "mode": "queue", "is_active": False}
    assert result.ok and "it's off" in result.text and "next free posting slot" in result.text


async def test_delete_unfollows_the_named_feed_and_its_drafts_stay(ops):
    ops.answer["get_feed"] = {"feed": ROW, "items": []}
    [result] = await _all(fa.run_feed(_turn(1), _feed(op="delete", feed=FEED), {}))
    assert [(c[0], c[2]) for c in ops.calls] == [("get_feed", {"feed_id": FEED}), ("delete_feed", {"feed_id": FEED})]
    assert result.ok and result.text == "Removed the feed Example News; the drafts it made stay."


async def test_get_my_settings_part_feeds_lists_reads_one_or_previews_a_link(ops):
    ctx = SimpleNamespace(state=_state())
    ops.answer["list_feeds"] = {"feeds": [ROW], "max_feeds": 10}
    out = await tools.get_my_settings(ctx, part="feeds")
    assert out["feeds"][0]["feed_id"] == FEED and out["feeds"][0]["accounts"] != [X]  # named, not a bare id
    ops.answer["get_feed"] = {"feed": ROW, "items": [{"title": "Post A", "status": "drafted"}]}
    out = await tools.get_my_settings(ctx, part="feeds", feed=FEED)
    assert out["feed"]["title"] == "Example News" and out["newest"] == [{"title": "Post A", "status": "drafted"}]
    ops.answer["preview_feed"] = {"preview": {"title": "Ex", "url": URL, "entry_count": 9, "entries": []}}
    assert (await tools.get_my_settings(ctx, part="feeds", feed=URL))["error"] == "link_not_given"  # no one sent it
    ctx.state["_turn_message"] = f"is {URL} a feed?"
    out = await tools.get_my_settings(ctx, part="feeds", feed=URL)
    assert out["preview"]["saved"] is False
    assert [(c[0], c[2]) for c in ops.calls] == [("list_feeds", {}), ("get_feed", {"feed_id": FEED}),
                                                 ("preview_feed", {"url": URL})]


def test_the_chats_auto_publish_feed_takes_the_users_own_gate_not_the_ai_app_switch(monkeypatch):
    from app.config import settings
    from app.mcp import feed_ops, gates

    monkeypatch.setattr(settings, "mcp_publish_enabled", False)
    monkeypatch.setattr(gates, "require_in_app_writer", lambda db, caller: "in-app")
    assert feed_ops._publisher(None, fa.feed_caller(_state())) == "in-app"


# --- the writing-profile rebuild: priced first, on the user's yes -------------- #
QUOTE = {"status": "quote", "price_credits": 1.0, "balance_credits": 7.0, "confirmation_token": "tok-1",
         "replaces": "The automatic writing profile and bio.", "keeps": "The writer instructions."}


def _rebuild(**kw):
    return DataAction(kind="data", op="rebuild_profile", account=X, quote="yes", **kw)


async def _told(ops):
    ops.answer["refresh_voice_profile"] = QUOTE
    ctx = _turn(1)
    [result] = await _all(mda.run_data(ctx, _rebuild(), {}))
    return ctx, result


async def test_a_rebuild_tells_its_price_and_what_it_replaces_and_starts_nothing(ops):
    ctx, result = await _told(ops)
    assert result.code == "needs_yes" and not result.ok and result.noop
    assert "costs 1 credit (you have 7)" in result.text and mda.VOICE_REPLACES_LINE in result.text
    assert [c[2] for c in ops.calls] == [{"connection_id": X}]  # the quote alone, no token spent
    assert ctx.state[mda.OFFER_KEY] == {f"voice:{X}": {"session": "s1", "charge": 1.0, "invocation": "inv-1",
                                                              "turn": None}}


async def test_the_yes_next_turn_starts_one_rebuild_and_the_next_ask_is_priced_again(ops):
    told, _ = await _told(ops)
    ctx = _turn(2, **{mda.OFFER_KEY: told.state[mda.OFFER_KEY]})
    ops.calls.clear()

    def answer(kwargs):
        if kwargs.get("confirmation_token"):
            return {"run_id": "r1", "status": "completed", "credits_charged": 1.0}
        return {**QUOTE, "confirmation_token": "tok-2"}

    ops.answer["refresh_voice_profile"] = answer
    [result] = await _all(mda.run_data(ctx, _rebuild(confirmed_price=1), {}))
    assert [c[2] for c in ops.calls] == [{"connection_id": X},
                                         {"connection_id": X, "confirmation_token": "tok-2"}]
    assert result.ok and result.text == "Rebuilt the writing profile of X @me: 1 credit charged."
    ops.calls.clear()
    [again] = await _all(mda.run_data(ctx, _rebuild(confirmed_price=1), {}))
    assert again.code == "needs_yes" and len(ops.calls) == 1  # the offer was spent: priced again, nothing run


@pytest.mark.parametrize("case", ["no_confirmed_price", "same_turn", "turn_after_next", "data_refresh_offer"])
async def test_a_rebuild_without_the_yes_to_its_price_is_priced_again(ops, case):
    told, _ = await _told(ops)
    offer, confirmed = told.state[mda.OFFER_KEY], 1
    ctx = _turn(2, **{mda.OFFER_KEY: offer})
    if case == "no_confirmed_price":
        confirmed = None
    elif case == "same_turn":
        ctx = told
    elif case == "turn_after_next":
        ctx = _turn(3, **{mda.OFFER_KEY: offer})
    elif case == "data_refresh_offer":  # a data refresh's price told is no yes to a rebuild
        ctx = _turn(2, **{mda.OFFER_KEY: {X: offer[f"voice:{X}"]}})
    ops.calls.clear()
    [result] = await _all(mda.run_data(ctx, _rebuild(confirmed_price=confirmed), {}))
    assert result.code == "needs_yes" and all("confirmation_token" not in c[2] for c in ops.calls)


async def test_a_running_rebuild_is_joined_with_nothing_charged(ops):
    ops.answer["refresh_voice_profile"] = {"status": "running", "run_id": "r0", "price_credits": 1.0}
    [result] = await _all(mda.run_data(_turn(1), _rebuild(), {}))
    assert result.ok and "already running; nothing more was charged" in result.text and len(ops.calls) == 1


@pytest.mark.parametrize("code, words", [
    ("voice_needs_posts", "doesn't have enough posts"), ("credit_limit", "/settings/billing?buy=credits"),
    ("import_active", "data is refreshing"), ("something_else", "couldn't be rebuilt now."),
])
async def test_a_refused_rebuild_says_why(ops, code, words):
    ops.answer["refresh_voice_profile"] = AccountDataError(code, "call start_import")
    [result] = await _all(mda.run_data(_turn(1), _rebuild(), {}))
    assert result.code == code and words in result.text and "start_import" not in result.text


