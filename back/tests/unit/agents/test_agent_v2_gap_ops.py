"""Agent v2's operations: the reads (account_reads.py, get_my_settings' parts,
look_at_photo of a saved post) and the media, data and default-account actions (media_data_adapters.py) run
the MCP operations' own bodies (``account_data.run_op``); a paid refresh runs only on a yes after its price
was told. No model call: the operations are stubbed at ``run_op``."""

from __future__ import annotations

import base64
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import account_reads, media_data_adapters as mda, tools
from app.agents.graph.agent_v2.actions import Batch, DataAction, ManageAction, MediaAction
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.tools import account_data
from app.agents.tools.account_data import AccountDataError

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
X, THREADS, LINKEDIN = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
ACCOUNTS = [{"id": X, "platform": "x", "username": "me"}, {"id": THREADS, "platform": "threads", "username": "me.t"},
            {"id": LINKEDIN, "platform": "linkedin", "username": "me.li"}]


def _state(**extra):
    return {"_user_id": UID, "_timezone": "Europe/Kyiv", CONNECTED_ACCOUNTS_KEY: ACCOUNTS,
            TURN_RECORD_KEY: {"task_id": "turn-2"}, "posts": [{"id": "p1", "post": "Coffee"}], **extra}


def _ctx(**extra):
    return SimpleNamespace(state=_state(**extra), invocation_id="inv-1")


@pytest.fixture
def ops(monkeypatch):
    """``run_op`` stubbed: each call recorded; ``ops.answer[name]`` its body (or an exception to raise)."""
    calls: list[tuple[str, dict]] = []
    answer: dict = {}

    async def fake(name, caller, **kwargs):
        calls.append((name, kwargs))
        out = answer.get(name, {})
        if isinstance(out, Exception):
            raise out
        return out

    async def said(state, text, *a, **k):
        return text

    monkeypatch.setattr(account_data, "run_op", fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", said)
    return SimpleNamespace(calls=calls, answer=answer)


async def _all(gen):
    return [item async for item in gen]


# --- the actions parse and are checked --------------------------------------------------------- #
def test_the_batch_takes_media_and_data_actions():
    batch = Batch.model_validate({"actions": [
        {"kind": "media", "op": "attach_url", "target": "1", "url": "https://e.com/a.jpg"},
        {"kind": "data", "op": "refresh", "account": X, "quote": "refresh my X"},
        {"kind": "manage", "op": "set_default_account", "account": X},
    ]})
    assert [type(a) for a in batch.actions] == [MediaAction, DataAction, ManageAction]


def _codes(message, *actions, **extra):
    return [(e["field"], e["code"]) for e in check_batch({**_state(**extra), "_turn_message": message},
                                                         list(actions), [])]


def test_attach_url_takes_only_a_link_the_user_sent():
    sent = "put https://e.com/a.jpg on post 1"
    assert _codes(sent, MediaAction(kind="media", op="attach_url", target="1", url="https://e.com/a.jpg")) == []
    assert _codes(sent, MediaAction(kind="media", op="attach_url", target="1", url="https://evil.com/b.jpg")) \
        == [("url", "link_not_sent")]
    assert _codes(sent, MediaAction(kind="media", op="attach_url", target="1")) == [("url", "needs_link")]
    assert _codes(sent, MediaAction(kind="media", op="attach_url", target="1", url="https://e.com/a.jpg",
                                    alt="a cat")) == [("alt", "alt_not_theirs")]
    assert _codes(sent, MediaAction(kind="media", op="attach_url", target="7", url="https://e.com/a.jpg"))[0][1] \
        != ""  # a post not on the board is refused


def test_a_data_action_names_its_run():
    assert _codes("так", DataAction(kind="data", op="refresh")) == []
    assert _codes("stop it", DataAction(kind="data", op="cancel_refresh")) == [("run_id", "needs_run_id")]


def test_set_default_account_names_one_connected_account_or_none():
    msg = "make @me my default"

    def manage(**kw):
        return ManageAction(kind="manage", op="set_default_account", **kw)

    assert _codes(msg, manage(account=X)) == []
    assert _codes(msg, manage(account="none")) == []
    for words in ("@me", "me", "x", "@stranger"):  # a handle or network word is no id
        assert _codes(msg, manage(account=words)) == [("account", "unknown_account")], words
    assert _codes(msg, manage()) == [("account", "needs_account_or_none")]


# --- reads ------------------------------------------------------------------------------------ #
async def test_get_connect_link_runs_the_operation_and_names_a_reconnect(ops):
    ops.answer["get_connect_link"] = {"label": "X", "connect_url": "https://postory.io/c/x",
                                      "reconnect": {"label": "x @me"}, "note": "login expired"}
    out = await account_reads.get_connect_link(_ctx(), network="Twitter", account=X)
    assert ops.calls == [("get_connect_link", {"network": "x", "connection_id": X})]
    assert out == {"success": True, "network": "X", "connect_url": "https://postory.io/c/x",
                   "reconnects": "x @me", "note": "login expired"}
    out = await account_reads.get_connect_link(_ctx(), network="x", account="@me")
    assert out["error"] == "unknown_account" and len(ops.calls) == 1
    assert f"X @me (id {X})" in out["accounts"]  # listed with their ids: the retry names one


async def test_search_mentions_gives_whole_handles(ops):
    ops.answer["search_mentions"] = {"account": {"label": "x @me"}, "state": "ok",
                                     "results": [{"handle": "nasa", "display_name": "NASA", "verified": True}]}
    out = await account_reads.search_mentions(_ctx(), query="@nasa", account=X)
    assert ops.calls == [("search_mentions", {"query": "nasa", "connection_id": X})]
    assert out["results"] == [{"handle": "@nasa", "name": "NASA", "verified": True}]


@pytest.mark.parametrize("mode,op", [("recent", "list_replies"), ("search", "search_replies"),
                                     ("by_parent", "search_replies_by_parent")])
async def test_get_my_replies_runs_one_operation_a_mode(ops, mode, op):
    ops.answer[op] = {"items": [{"id": "r1", "text": "thanks!", "timestamp": "2026-11-28T10:00:00+00:00",
                                 "likes": 2, "parent": {"text": "Great post", "author_username": "bob"}}]}
    out = await account_reads.get_my_replies(_ctx(), mode=mode, query="coffee", account=THREADS)
    assert ops.calls[0][0] == op and ops.calls[0][1]["connection_id"] == THREADS
    assert out["success"] and out["count"] == 1


HINT = "Newest saved reply: 2026-09-19 UTC. Replies the user wrote outside Postory since then may be missing."


@pytest.mark.parametrize("mode,op", [("recent", "list_replies"), ("search", "search_replies"),
                                     ("by_parent", "search_replies_by_parent")])
async def test_get_my_replies_says_how_far_the_saved_ones_go(ops, mode, op):
    """(call:3526): an empty window is no proof the user wrote none."""
    def block(at):
        return {"stale": True, "newest_saved_reply_at": at, "replies": {"age_hours": 80}}

    ops.answer[op] = {"items": [], "freshness": {**block("2026-09-19T12:00:00+00:00"), "hint": HINT}}
    out = await account_reads.get_my_replies(_ctx(), mode=mode, query="coffee", days=10, account=THREADS)
    assert out["replies"] == [] and out["coverage"]["hint"] == HINT
    assert out["coverage"]["newest_saved_reply_at"].startswith("2026-09-19 ")
    # None saved, and a merged read: per account, the one note.
    ops.answer[op] = {"items": [], "freshness": {**block(None), "hint": "none saved"}}
    out = await account_reads.get_my_replies(_ctx(), mode=mode, query="coffee", account=THREADS)
    assert out["coverage"] == {"newest_saved_reply_at": None, "hint": "none saved"}
    ops.answer[op] = {"items": [], "freshness_note": HINT, "accounts": [
        {"label": "@me · X", "freshness": block("2026-09-19T12:00:00+00:00")},
        {"label": "@me · Threads", "freshness": block(None)}]}
    out = await account_reads.get_my_replies(_ctx(), mode=mode, query="coffee", account=THREADS)
    assert out["coverage"]["hint"] == HINT
    assert [a["account"] for a in out["coverage"]["accounts"]] == ["@me · X", "@me · Threads"]
    assert out["coverage"]["accounts"][1]["newest_saved_reply_at"] is None


async def test_get_my_replies_refuses_what_it_cannot_read(ops):
    assert (await account_reads.get_my_replies(_ctx(), mode="search"))["error"] == "needs_query"
    assert (await account_reads.get_my_replies(_ctx(), mode="all"))["error"] == "invalid_mode"
    assert (await account_reads.get_my_replies(_ctx(), account=LINKEDIN))["error"] == "not_supported"
    assert (await account_reads.get_my_replies(_ctx(), account="threads"))["error"] == "unknown_account"
    assert ops.calls == []


async def test_get_account_data_reads_the_summary_and_never_prices_a_refresh(ops):
    """A price the model reads is no price the user saw: only the data action tells one."""
    ops.answer["get_archive_summary"] = {"accounts": [{"platform": "x", "handle": "me", "posts": {"count": 120},
                                                       "refresh_price": 1, "credits_available": None}]}
    ctx = _ctx()
    out = await account_reads.get_account_data(ctx, mode="summary")
    assert out["accounts"] == [{"account": "x @me", "posts": {"count": 120}, "refresh_price": 1,
                                "credits_left": "unlimited"}]
    assert (await account_reads.get_account_data(ctx, mode="refresh_price"))["error"] == "invalid_mode"
    assert (await account_reads.get_account_data(ctx, mode="refresh"))["error"] == "needs_run_id"
    assert [c[0] for c in ops.calls] == ["get_archive_summary"] and mda.OFFER_KEY not in ctx.state


async def test_get_my_settings_reads_the_voice_profile(ops):
    ops.answer["get_voice_profile"] = {"voice_ready": True, "writing_style": {"text": "Short, warm."}}
    out = await tools.get_my_settings(_ctx(), part="voice_profile", account=X)
    assert ops.calls[-1] == ("get_voice_profile", {"examples": 3, "connection_id": X, "refresh": False})
    assert out["voice_profile"]["profile"] == "Short, warm."
    assert (await tools.get_my_settings(_ctx(), part="skills"))["error"] == "invalid_part"


async def test_look_at_photo_reads_a_saved_posts_image_and_bills_as_a_look(ops, monkeypatch):
    from app.agents.graph.pipeline import chat_photos
    from app.agents.graph.pipeline.photo_notes import PHOTOS_READ_KEY

    image = SimpleNamespace(type="image", data=base64.b64encode(b"jpg").decode(), mimeType="image/jpeg")
    ops.answer["get_post_media"] = SimpleNamespace(content=[SimpleNamespace(type="text"), image])
    seen = {}

    async def read(data, mime, prompt, focus):
        seen.update(data=data, mime=mime, focus=focus)
        return {"summary": "a cup", "focus": {"answer": "latte art"}}

    monkeypatch.setattr(chat_photos, "read_image", read)
    ctx = _ctx()
    out = await tools.look_at_photo(ctx, n=2, question="what's on the foam?", post_id="1890", account=X)
    assert ops.calls == [("get_post_media", {"post_id": "1890", "connection_id": X, "media_index": 1})]
    assert seen == {"data": b"jpg", "mime": "image/jpeg", "focus": "what's on the foam?"}
    assert out["answer"] == "latte art" and ctx.state[PHOTOS_READ_KEY] == {"turn": "turn-2"}
    ops.answer["get_post_media"] = AccountDataError("media_not_found", "No such post.")
    out = await tools.look_at_photo(_ctx(), n=1, question="", post_id="nope")
    assert out == {"success": False, "error": "media_not_found", "message": "No such post."}


# --- the data action: priced first, on the user's yes ------------------------- #
@pytest.fixture
def refresh(monkeypatch):
    """``refresh_channel`` stubbed: each call's account and max charge; ``refresh.answer`` its result."""
    seen: list = []
    answer = {"success": True, "status": "refreshed", "new": {"posts": 3}, "credits_charged": 1}

    async def fake(state, connection_id=None, account=None, max_charge=None):
        seen.append((connection_id, max_charge))
        return dict(refresh.answer)

    refresh = SimpleNamespace(seen=seen, answer=answer)
    monkeypatch.setattr(account_data, "refresh_channel", fake)
    return refresh


def _event(author, invocation):
    return SimpleNamespace(author=author, invocation_id=invocation)


def _turn(n, session="s1", **state):
    """The executor's ctx on user turn ``n`` of a chat (turns 1..n-1 each a user message and a reply)."""
    events = [e for i in range(1, n) for e in (_event("user", f"inv-{i}"), _event("chat_agent", f"inv-{i}"))]
    return SimpleNamespace(state=_state(**state), invocation_id=f"inv-{n}",
                           session=SimpleNamespace(id=session, events=[*events, _event("user", f"inv-{n}")]))


def _data(op="refresh", **kw):
    return DataAction(kind="data", op=op, quote="yes", **kw)


async def _say_price(ops, refresh, charge=1):
    ops.answer["preflight_import"] = {"charge_now": charge, "credits_available": 12}
    ctx = _turn(1)
    [result] = await _all(mda.run_data(ctx, _data(account=X), {}))
    return ctx, result


async def test_a_paid_refresh_tells_its_price_free_and_runs_nothing(ops, refresh):
    ctx, result = await _say_price(ops, refresh)
    assert result.code == "needs_yes" and "1 credit (you have 12)" in result.text and refresh.seen == []
    assert result.noop  # the turn that only tells a price bills nothing (executor: every action a no-op)
    assert ctx.state[mda.OFFER_KEY] == {X: {"session": "s1", "charge": 1.0, "invocation": "inv-1", "turn": "turn-2"}}


async def test_the_yes_on_the_next_turn_runs_one_refresh_capped_at_the_price_told(ops, refresh):
    told, _ = await _say_price(ops, refresh)
    ctx = _turn(2, **{mda.OFFER_KEY: told.state[mda.OFFER_KEY]})
    [result] = await _all(mda.run_data(ctx, _data(account=X, confirmed_price=1), {}))
    assert result.ok and result.text == "Refreshed X @me: 3 new posts; 1 credit charged."
    assert refresh.seen == [(X, 1.0)] and ctx.state[mda.OFFER_KEY] == {}  # spent once
    [again] = await _all(mda.run_data(ctx, _data(account=X, confirmed_price=1), {}))
    assert again.code == "needs_yes" and len(refresh.seen) == 1  # the next one is priced again


@pytest.mark.parametrize("case", ["no_confirmed_price", "other_price", "same_turn", "turn_after_next",
                                  "other_chat", "other_account", "price_rose"])
async def test_a_paid_refresh_without_the_yes_to_the_price_told_is_priced_again(ops, refresh, case):
    told, _ = await _say_price(ops, refresh)
    offer = told.state[mda.OFFER_KEY]
    confirmed, ctx, account = 1, _turn(2, **{mda.OFFER_KEY: offer}), X
    offer = offer[X]
    if case == "no_confirmed_price":
        confirmed = None
    elif case == "other_price":
        confirmed = 0.5
    elif case == "same_turn":
        ctx = told
    elif case == "turn_after_next":  # a later turn without the refresh dropped it
        ctx = _turn(3, **{mda.OFFER_KEY: {X: offer}})
    elif case == "other_chat":
        ctx = _turn(2, session="s2", **{mda.OFFER_KEY: {X: offer}})
    elif case == "other_account":
        ctx.state[mda.OFFER_KEY] = {THREADS: offer}
    elif case == "price_rose":
        ops.answer["preflight_import"] = {"charge_now": 2}
    [result] = await _all(mda.run_data(ctx, _data(account=account, confirmed_price=confirmed), {}))
    assert result.code == "needs_yes" and refresh.seen == []
    assert ctx.state[mda.OFFER_KEY][X]["invocation"] == ctx.invocation_id  # the fresh price is the one to answer


async def test_one_turn_quoting_two_accounts_runs_each_once_on_the_yes_to_both(ops, refresh):
    """Each account keeps its own offer; the yes spends each one's alone, both run once."""
    ops.answer["preflight_import"] = {"charge_now": 1, "credits_available": 12}
    told = _turn(1)
    for account in (X, THREADS):
        [result] = await _all(mda.run_data(told, _data(account=account), {}))
        assert result.code == "needs_yes"
    assert set(told.state[mda.OFFER_KEY]) == {X, THREADS} and refresh.seen == []
    ctx = _turn(2, **{mda.OFFER_KEY: told.state[mda.OFFER_KEY]})
    results = [r for account in (X, THREADS)
               for r in await _all(mda.run_data(ctx, _data(account=account, confirmed_price=1), {}))]
    assert [r.ok for r in results] == [True, True] and refresh.seen == [(X, 1.0), (THREADS, 1.0)]
    assert ctx.state[mda.OFFER_KEY] == {}


async def test_an_offer_left_unanswered_expires_at_the_next_turn_boundary(ops, refresh):
    """The yes to one of two accounts: the other's offer dies with that turn, never answered a turn later."""
    ops.answer["preflight_import"] = {"charge_now": 1, "credits_available": 12}
    told = _turn(1)
    for account in (X, THREADS):
        await _all(mda.run_data(told, _data(account=account), {}))
    ctx = _turn(2, **{mda.OFFER_KEY: told.state[mda.OFFER_KEY]})
    [result] = await _all(mda.run_data(ctx, _data(account=X, confirmed_price=1), {}))
    assert result.ok and set(ctx.state[mda.OFFER_KEY]) == {THREADS}  # still its own until the turn ends
    later = _turn(3, **{mda.OFFER_KEY: ctx.state[mda.OFFER_KEY]})
    [result] = await _all(mda.run_data(later, _data(account=THREADS, confirmed_price=1), {}))
    assert result.code == "needs_yes" and refresh.seen == [(X, 1.0)]
    assert later.state[mda.OFFER_KEY] == {THREADS: {"session": "s1", "charge": 1.0, "invocation": "inv-3", "turn": "turn-2"}}


async def test_a_refresh_of_an_account_postory_keeps_no_data_for_is_refused(ops, refresh):
    [result] = await _all(mda.run_data(_turn(1), _data(account=LINKEDIN), {}))
    assert result.code == "needs_account" and refresh.seen == [] and ops.calls == []


def test_refresh_counts_take_the_singular_for_one():
    assert mda._new_line({"posts": 1, "replies": 2, "received_replies": 1}) == (
        "1 new post, 2 new replies, 1 new received reply")


async def test_cancel_says_a_run_on_its_last_step_may_still_be_charged(ops):
    ops.answer["get_import_run"] = {"status": "running", "cancel_requested": True}
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert ops.calls == [("cancel_import", {"run_id": "run-9"}), ("get_import_run", {"run_id": "run-9"})]
    assert result.ok and result.text == mda.CANCEL_REQUESTED_LINE and "may still finish and be charged" in result.text


@pytest.mark.parametrize("run, line", [
    ({"status": "cancelled", "new": {"posts": 2}, "credits_charged": 0},
     "The refresh is stopped: it brought 2 new posts; nothing charged."),
    ({"status": "completed", "new": {"posts": 3}, "credits_charged": 1},
     "The refresh finished before it could stop: it brought 3 new posts; 1 credit charged."),
])
async def test_cancel_says_what_the_run_brought_and_charged_from_its_own_state(ops, run, line):
    ops.answer["cancel_import"] = {"status": "running", "cancel_requested": True}  # the cancel's word is not it
    ops.answer["get_import_run"] = run
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert result.ok and result.text == line


@pytest.mark.parametrize("run, line", [
    ({"status": "completed", "new": {"posts": 4, "replies": 1}, "credits_charged": 1},
     "That refresh had already finished, so there was nothing to stop: it brought 4 new posts, 1 new reply; "
     "1 credit charged."),
    ({"status": "completed", "new": {}, "credits_charged": 0},
     "That refresh had already finished, so there was nothing to stop: it brought nothing new; nothing charged."),
    ({"status": "failed", "new": {}, "credits_charged": 0},
     "The refresh didn't work, so there was nothing to stop: it brought nothing new; nothing charged."),
])
async def test_cancel_of_a_finished_refresh_says_what_it_brought_and_charged(ops, run, line):
    """A Bluesky run charged 1 credit was answered "nothing to stop" with no word of its charge."""
    ops.answer["cancel_import"] = AccountDataError("already_finished", "done")
    ops.answer["get_import_run"] = run
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert not result.ok and result.code == "already_finished" and result.text == line


async def test_cancel_refused_or_unreadable_says_why(ops):
    ops.answer["cancel_import"] = AccountDataError("not_found", "No such refresh.")
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert result.text == "No such refresh." and [c[0] for c in ops.calls] == ["cancel_import"]
    ops.answer["cancel_import"] = {"status": "cancelled", "new": {}, "credits_charged": 0}
    ops.answer["get_import_run"] = AccountDataError("internal", "busy")
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert result.ok and result.text.startswith("The refresh is stopped")  # the cancel's own body, when unread
    ops.answer["cancel_import"] = AccountDataError("already_finished", "done")
    [result] = await _all(mda.run_data(_ctx(), _data("cancel_refresh", run_id="run-9"), {}))
    assert not result.ok and result.text == "busy"


async def test_auto_update_says_there_are_none(ops):
    [result] = await _all(mda.run_data(_ctx(), _data("auto_update"), {}))
    assert result.ok and result.text == mda.AUTO_UPDATE_LINE


# --- default account and media ---------------------------------------------------------------- #
async def test_set_default_account_runs_the_operation(ops):
    ops.answer["set_default_account"] = {"default_account": {"label": "x @me"}}
    ctx = _ctx()
    [result] = await _all(mda.run_default_account(ctx, ManageAction(kind="manage", op="set_default_account",
                                                                      account=X)))
    assert ops.calls[-1] == ("set_default_account", {"connection_id": X, "clear": False})
    assert result.ok and "x @me" in result.text
    ops.answer["set_default_account"] = {"default_account": None}
    [result] = await _all(mda.run_default_account(ctx, ManageAction(kind="manage", op="set_default_account",
                                                                      account="none")))
    assert ops.calls[-1] == ("set_default_account", {"connection_id": None, "clear": True})
    assert result.ok and "cleared" in result.text


async def test_save_to_library_saves_only_the_posts_own_media(ops, monkeypatch):
    from app.agents.graph.pipeline import post_media

    async def load(state, posts=None):
        return {}

    monkeypatch.setattr(post_media, "load", load)
    monkeypatch.setattr(post_media, "stashed", lambda state: {"p1": [{"id": "m1"}, {"id": "m2"}]})
    ctx = _ctx()
    [result] = await _all(mda.run_media(ctx, MediaAction(kind="media", op="save_to_library", target="1"), {}))
    assert [c for c in ops.calls] == [("save_media_to_library", {"media_id": "m1"}),
                                      ("save_media_to_library", {"media_id": "m2"})]
    assert result.ok and "2 files from post 1" in result.text
    [result] = await _all(mda.run_media(ctx, MediaAction(kind="media", op="save_to_library", target="1",
                                                         media=["m9"]), {}))
    assert result.code == "not_on_post" and len(ops.calls) == 2


async def test_attach_url_refuses_a_non_web_link_before_any_fetch(ops):
    ok, card, created, refusal = mda._attach_url(UID, _state(), {"id": "p1"}, "file:///etc/passwd", "")
    assert (ok, card, created) == (False, None, False) and refusal


# --- the chat's own write gate and its tools --------------------------------------------------- #
def test_the_home_chat_writes_under_the_users_own_gate(monkeypatch):
    from app.mcp import gates

    monkeypatch.setattr(gates, "require_in_app_writer", lambda db, caller: "in-app")
    assert gates.require_writer(None, account_data.chat_caller(_state())) == "in-app"
    assert account_data.chat_caller({"_user_id": "nope"}) is None


def test_v2_refreshes_only_through_the_data_action():
    from app.agents.graph.agent_v2.prompt import DATA_RULES
    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS
    from app.agents.shared.consultant_blocks import DATA_TOOLS_RULES, REFRESH_CHANNEL_RULE

    names = {getattr(t, "__name__", getattr(t, "name", "")) for t in CHAT_AGENT_TOOLS}
    assert "refresh_channel" not in names
    assert {"get_connect_link", "search_mentions", "get_my_replies", "get_account_data"} <= names
    assert "refresh_channel" not in DATA_RULES and REFRESH_CHANNEL_RULE in DATA_TOOLS_RULES


def test_no_chat_reviews_the_users_posts_or_account():
    """Postory reviews no posts or accounts; asked for one, both the v2 core and
    the old consultant say so and point to Analytics and another product, reading nothing (was the review rule)."""
    from app.agents.graph.agent_v2.prompt import CHAT_AGENT_STATIC_INSTRUCTION, DATA_RULES
    from app.agents.graph.consultant import CONSULTANT_STATIC_INSTRUCTION

    assert DATA_RULES in CHAT_AGENT_STATIC_INSTRUCTION
    for prompt in (DATA_RULES, CONSULTANT_STATIC_INSTRUCTION):
        assert "Postory doesn't review posts or accounts" in prompt and "[Analytics](/analytics)" in prompt
        assert "get_my_posts` and `get_my_performance` first" not in prompt
