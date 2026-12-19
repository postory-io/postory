"""Every account field agent v2's model fills is a connection id. A user with @same on
X and on Threads gets exactly the account whose id was named; a handle or network word is refused
``unknown_account`` with the accounts listed by id (the model retries by id); empty is the chat's account."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import account_reads, media_data_adapters as mda, tools
from app.agents.graph.agent_v2.account_settings_adapters import _account
from app.agents.graph.agent_v2.actions import DataAction, ManageAction, PostingTimesAction
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline import manage_settings
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools import account_data

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
X, THREADS = str(uuid.uuid4()), str(uuid.uuid4())
SAME = [{"id": X, "platform": "x", "username": "same"}, {"id": THREADS, "platform": "threads", "username": "same"}]
WORDS = ("@same", "same", "x", "threads", "twitter", "Threads @same")


def _state(**extra):
    return {"_user_id": UID, "_timezone": "UTC", CONNECTED_ACCOUNTS_KEY: SAME, "posts": [], **extra}


def _ctx(**extra):
    return SimpleNamespace(state=_state(**extra), invocation_id="inv-1")


def test_an_id_picks_exactly_that_account_and_words_pick_none():
    state = _state(social_connection_id=X, social_connection_platform="x")
    assert account_reads.pick_account(state, THREADS) == (THREADS, None)
    assert account_reads.pick_account(state, f" {X} ") == (X, None)
    for words in WORDS:
        connection, refused = account_reads.pick_account(state, words)
        assert connection is None and refused["error"] == "unknown_account", words
        assert refused["accounts"] == [f"X @same (id {X})", f"Threads @same (id {THREADS})"]
    assert account_reads.pick_account(state, "") == (X, None)  # empty: the chat's own account
    assert account_reads.pick_account(_state(), "") == (None, None)  # none: the operation's default


def test_an_archive_read_is_gated_by_the_accounts_own_platform():
    li = str(uuid.uuid4())
    state = _state(**{CONNECTED_ACCOUNTS_KEY: [*SAME, {"id": li, "platform": "linkedin", "username": "same"}]})
    assert account_reads.pick_account(state, li, ("x", "threads", "bluesky"))[1]["error"] == "not_supported"
    assert account_reads.pick_account(state, THREADS, ("x", "threads", "bluesky")) == (THREADS, None)


def _codes(message, *actions):
    return [(e["field"], e["code"]) for e in check_batch({**_state(), "_turn_message": message}, list(actions), [])]


@pytest.mark.parametrize("make", [
    lambda a: PostingTimesAction(kind="posting_times", account=a, on=True, quote="turn my posting times on"),
    lambda a: DataAction(kind="data", op="refresh", account=a, quote="turn my posting times on"),
    lambda a: ManageAction(kind="manage", op="set_voice", account=a, voice_on=True,
                           settings_quote="turn my posting times on"),
    lambda a: ManageAction(kind="manage", op="set_default_account", account=a,
                           settings_quote="turn my posting times on"),
    lambda a: ManageAction(kind="manage", op="set_instructions", section="bio", text="Baker.", account=a,
                           settings_quote="turn my posting times on"),
])
def test_every_account_field_takes_an_id_only(make):
    said = "turn my posting times on"
    assert _codes(said, make(THREADS)) == []
    for words in WORDS:
        errors = check_batch({**_state(), "_turn_message": said}, [make(words)], [])
        assert [(e["field"], e["code"]) for e in errors] == [("account", "unknown_account")], words
        assert f"Threads @same (id {THREADS})" in errors[0]["accounts"]


def test_set_default_account_none_clears_and_empty_asks():
    said = "make it my default"
    manage = lambda a: ManageAction(kind="manage", op="set_default_account", account=a, settings_quote=said)  # noqa
    assert _codes(said, manage("none")) == [] and _codes(said, manage("None")) == []
    assert _codes(said, manage("")) == [("account", "needs_account_or_none")]


@pytest.fixture
def ops(monkeypatch):
    calls: list = []

    async def fake(name, caller, **kwargs):
        calls.append((name, kwargs))
        return {"default_account": {"label": "Threads @same"}} if name == "set_default_account" else {}

    async def said(state, text, *a, **k):
        return text

    monkeypatch.setattr(account_data, "run_op", fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", said)
    return calls


async def _all(gen):
    return [item async for item in gen]


async def test_the_default_account_runs_on_the_id_none_clears_and_a_handle_never_runs(ops):
    run = lambda a: _all(mda.run_default_account(_ctx(), ManageAction(kind="manage", op="set_default_account",  # noqa
                                                                       account=a)))
    [result] = await run(THREADS)
    assert result.ok and ops[-1] == ("set_default_account", {"connection_id": THREADS, "clear": False})
    [result] = await run("none")
    assert result.ok and ops[-1] == ("set_default_account", {"connection_id": None, "clear": True})
    [result] = await run("@same")
    assert result.code == "needs_account" and len(ops) == 2


def test_the_posting_times_and_page_adapters_take_the_id_else_the_chats_account():
    assert _account(_state(), THREADS) == (THREADS, "")
    assert _account(_state(social_connection_id=X), "") == (X, "")
    connection, ask = _account(_state(), "@same")
    assert connection is None and ask.startswith("Which account?")


def test_a_settings_op_carrying_an_id_resolves_to_it_not_by_handle():
    op = SimpleNamespace(account=THREADS, network=None)
    assert manage_settings._account(_state(), op) == (THREADS, "")


async def test_find_calendar_posts_filters_by_id_or_by_the_accounts_own_network(monkeypatch):
    seen = []
    monkeypatch.setattr(tools, "_find", lambda user_id, accounts, *a: (seen.append(accounts) or [], True))
    assert (await tools.find_calendar_posts(_ctx(), account=THREADS))["success"]
    assert (await tools.find_calendar_posts(_ctx(), network="twitter"))["success"]  # canonical: x
    assert (await tools.find_calendar_posts(_ctx()))["success"]
    assert seen == [[THREADS], [X], []]
    for words in ("@same", "threads"):
        assert (await tools.find_calendar_posts(_ctx(), account=words))["error"] == "unknown_account"
