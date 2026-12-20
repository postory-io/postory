"""Agent v2's new choice of an account's setting: the ``choice`` action runs
``create_account_choice``'s own body (``account_data.run_op``), says made, already there or what failed, and a
later set_settings value ``"$N"`` of the same batch sets what it made. No model or network call: the operation
is stubbed at ``run_op``."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.agents.graph.agent_v2 import choice_adapters as ca, executor
from app.agents.graph.agent_v2.actions import Batch, ChoiceAction, ScheduleAction, Setting
from app.agents.graph.agent_v2.validate import check_batch, exact_copies
from app.agents.graph.pipeline import schedule_settings as specs
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.constants import RUN_SCOPE_KEY, TURN_RECORD_KEY
from app.agents.tools import account_data
from app.agents.tools.account_data import AccountDataError

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
PIN, PIN2, X = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
ACCOUNTS = [{"id": PIN, "platform": "pinterest", "username": "pins"}, {"id": X, "platform": "x", "username": "me"}]
OLD = {"value": "111", "label": "Recipes", "detail": "public"}
NEW = {"value": "222", "label": "Postory test 11-29", "detail": "public"}
MESSAGE = 'make a board called "Postory test 11-29" and put this pin on it'


def _state(accounts=ACCOUNTS, **extra):
    return {"_user_id": UID, CONNECTED_ACCOUNTS_KEY: accounts, TURN_RECORD_KEY: {"task_id": "turn-1"},
            "posts": [{"id": "p1", "post": "A pin"}], "_turn_message": MESSAGE, RUN_SCOPE_KEY: "a1", **extra}


@pytest.fixture(autouse=True)
def reviewer():
    """The turn acts for a user who may use the preview networks (Pinterest is one; ``agent_runner`` sets it)."""
    from app.services.networks.registry import acting_for

    with acting_for(SimpleNamespace(is_admin=False, is_app_reviewer=True)):
        yield


def _ctx(**extra):
    return SimpleNamespace(state=_state(**extra), invocation_id="inv-1")


@pytest.fixture
def ops(monkeypatch):
    """``run_op`` stubbed (``ops.answer[name]``: its body or an exception); the board list read stubbed."""
    calls: list[tuple[str, dict]] = []
    answer: dict = {}
    reads: list = []

    async def fake(name, caller, /, **kwargs):
        calls.append((name, kwargs))
        out = answer.get(name, {})
        if isinstance(out, Exception):
            raise out
        return out

    async def said(state, text, *a, **k):
        return text

    async def read_account_choices(user_id, cids):
        reads.append(list(cids))
        return {c: [OLD, NEW] for c in cids}

    monkeypatch.setattr(account_data, "run_op", fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", said)
    monkeypatch.setattr(specs, "read_account_choices", read_account_choices)
    return SimpleNamespace(calls=calls, answer=answer, reads=reads)


async def _all(gen):
    return [item async for item in gen]


def _choice(**kw):
    return ChoiceAction(**{"kind": "choice", "key": "board_id", "name": "Postory test 11-29", **kw})


def _set(value='"$1"', **kw):
    return ScheduleAction(kind="schedule", op="set_settings", targets=["1"], settings=[
        Setting(key="board_id", value=value, value_quote="Postory test 11-29", **kw)])


def _codes(*actions, **extra):
    state = _state(**extra)
    return [(e["action"], e["field"], e["code"]) for e in check_batch(state, list(actions), [])]


# --- the batch ---------------------------------------------------------------------------------- #
def test_the_batch_takes_a_choice_then_a_setting_of_it():
    batch = Batch.model_validate({"actions": [
        {"kind": "choice", "key": "board_id", "name": "Postory test 11-29"},
        {"kind": "schedule", "op": "set_settings", "targets": ["1"],
         "settings": [{"key": "board_id", "value": '"$1"', "value_quote": "Postory test 11-29"}]},
    ]})
    assert [a.kind for a in batch.actions] == ["choice", "schedule"]
    assert _codes(*batch.actions) == []
    raw = [a.model_dump() for a in batch.actions]
    assert executor.depends_on(raw[1], raw[:1]) == [1]  # a failed make skips the setting


def test_a_choice_is_checked_on_the_providers_facts():
    assert _codes(_choice(account=PIN)) == []
    assert _codes(_choice(account=X)) == [(1, "key", "not_creatable")]  # X makes no board
    assert _codes(_choice(key="title")) == [(1, "key", "not_creatable")]
    assert _codes(_choice(account=str(uuid.uuid4()))) == [(1, "account", "unknown_account")]  # none of theirs
    two = [*ACCOUNTS, {"id": PIN2, "platform": "pinterest", "username": "pins2"}]
    assert _codes(_choice(), accounts=two) == [(1, "account", "which_account")]
    assert _codes(_choice(account=PIN2), accounts=two) == []
    long = "x" * 51
    assert (1, "name", "bad_choice_name") in _codes(_choice(name=long), _turn_message=long)


@pytest.mark.parametrize("words", ["@pins", "pins", "Pinterest @pins", "pinterest", "my Pinterest (@pins)"])
def test_an_account_is_its_id_never_words(words):
    """A handle, a label or a network in the account field is no id —
    refused, never matched to an account by its words."""
    assert _codes(_choice(account=words)) == [(1, "account", "unknown_account")]
    assert ca.choice_account(_state(), words, "board_id") == (None, "unknown_account")


@pytest.mark.parametrize("network", ["google_business", "x", "instagram", "tiktok", "youtube"])
def test_the_account_named_by_id_is_the_one_used_never_another_with_the_same_handle(ops, network):
    """Rounds 1-2: "my Google Business Profile @same" (round 2), "X @same" (round 1; Instagram, TikTok,
    YouTube the same) picked the user's Pinterest @same. By id: that account, whose network makes no board, is
    refused not_creatable; the Pinterest id makes it."""
    other = str(uuid.uuid4())
    same = [{"id": PIN, "platform": "pinterest", "username": "same"},
            {"id": other, "platform": network, "username": "same"}]
    assert _codes(_choice(account=other), accounts=same) == [(1, "key", "not_creatable")]
    assert ca.choice_account(_state(accounts=same), other, "board_id") == (None, "not_creatable")
    out = asyncio.run(_all(ca.run_choice(_ctx(accounts=same), _choice(account=other), {})))
    assert ops.calls == [] and not out[-1].ok and out[-1].code == "not_creatable"
    assert _codes(_choice(account=PIN), accounts=same) == []
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": False}
    out = asyncio.run(_all(ca.run_choice(_ctx(accounts=same), _choice(account=PIN), {})))
    assert out[-1].ok and [c[1]["connection_id"] for c in ops.calls] == [PIN]


def test_a_network_not_open_to_the_user_is_said_so_never_unknown(monkeypatch):
    """Round 1: a user without Pinterest preview access was sent to Channels; the gate is the API's
    (``registry.network_available``), read off the account's network, never off words. Pinterest is public
    the test puts it back in preview."""
    from app.services.networks.registry import PROVIDERS, acting_for

    monkeypatch.setattr(PROVIDERS["pinterest"], "release", "preview")

    plain = SimpleNamespace(is_admin=False, is_app_reviewer=False)
    with acting_for(plain):
        assert _codes(_choice(account=PIN)) == [(1, "account", "network_not_available")]
        assert _codes(_choice(account=str(uuid.uuid4()))) == [(1, "account", "unknown_account")]
        assert "isn't available" in ca.REFUSALS["network_not_available"]
    assert _codes(_choice(account=PIN)) == []  # the reviewer


def test_the_accounts_line_names_the_networks_not_open_to_the_user():
    from app.agents.graph.agent_v2.prompt import chat_accounts_line
    from app.services.networks.registry import PROVIDERS, acting_for

    preview = [p.network_name for p in PROVIDERS.values() if p.release != "public"]
    public = [p.network_name for p in PROVIDERS.values() if p.release == "public"]
    with acting_for(SimpleNamespace(is_admin=False, is_app_reviewer=False)):
        line = chat_accounts_line(_state())
    assert "Networks they cannot connect yet" in line and "never send them to Channels" in line
    assert all(name in line.split("cannot connect yet")[1] for name in preview)
    assert not any(f" {name}," in line.split("cannot connect yet")[1] for name in public if name != "X")
    with acting_for(SimpleNamespace(is_admin=False, is_app_reviewer=True)):
        assert "cannot connect" not in chat_accounts_line(_state())


def test_a_setting_value_names_only_an_earlier_choice_of_its_key():
    assert _codes(_set()) == [(1, "settings.value", "bad_choice_ref")]  # no choice before it
    assert _codes(_choice(), _set('"$2"')) == [(2, "settings.value", "bad_choice_ref")]
    assert _codes(_choice(), ScheduleAction(kind="schedule", op="set_settings", targets=["1"], settings=[
        Setting(key="title", value='"$1"', value_quote="Postory test 11-29")])) == [(2, "settings.value", "bad_choice_ref")]
    assert _codes(_choice(), _set("$1")) == []  # bare too


def test_the_name_kept_is_the_users_own_characters():
    state = _state()
    kept = exact_copies(state, [_choice(name="postory TEST 11-29")], [])
    assert kept[0]["name"] == "Postory test 11-29"


# --- the adapter -------------------------------------------------------------------------------- #
async def test_a_new_choice_is_made_by_the_operation_and_joins_the_turns_list(ops):
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": False}
    ctx = _ctx(**{specs.ACCOUNT_CHOICES_KEY: {PIN: [OLD]}})
    out = await _all(ca.run_choice(ctx, _choice(), {}))
    assert ops.calls == [("create_account_choice", {"connection_id": PIN, "field": "board_id",
                                                    "name": "Postory test 11-29"})]
    assert out[-1].ok and 'Made the board "Postory test 11-29" on Pinterest @pins' in out[-1].text
    assert "Undo won't remove it" in out[-1].text and "delete the board on Pinterest" in out[-1].text
    assert ctx.state[specs.ACCOUNT_CHOICES_KEY][PIN] == [OLD, NEW]
    assert ops.reads == []  # the turn's list was known: no second read
    assert ca.made_choice(ctx, 1) == {"connection_id": PIN, "key": "board_id", "value": "222",
                                      "label": "Postory test 11-29"}


async def test_an_unread_account_reads_its_list_once_after_the_make(ops):
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": False}
    ctx = _ctx()
    await _all(ca.run_choice(ctx, _choice(), {}))
    assert ops.reads == [[PIN]] and ctx.state[specs.ACCOUNT_CHOICES_KEY][PIN] == [OLD, NEW]


async def test_a_same_name_choice_is_used_and_said_so(ops):
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": True}
    ctx = _ctx(**{specs.ACCOUNT_CHOICES_KEY: {PIN: [OLD, NEW]}})
    out = await _all(ca.run_choice(ctx, _choice(), {}))
    assert out[-1].ok and "already has a board called \"Postory test 11-29\"" in out[-1].text
    assert "no second one" in out[-1].text
    assert ctx.state[specs.ACCOUNT_CHOICES_KEY][PIN] == [OLD, NEW]
    assert ca.made_choice(ctx, 1)["value"] == "222"


@pytest.mark.parametrize("raised, words", [
    (AccountDataError("reconnect_required", "Pinterest no longer accepts this account's sign-in: the user "
                      "reconnects it."), "needs to be reconnected first (ask me for the link)"),
    (AccountDataError("pinterest_declined", "Pinterest declined this request."), ": Pinterest declined this request."),
    (AccountDataError("connection_suspended", "This account is paused by your plan."), "paused by your plan"),
    (httpx.ReadTimeout("slow"), "didn't answer in time"),
    (RuntimeError("boom"), "right now. Try again in a minute."),
])
async def test_a_failure_is_told_with_what_to_do_never_a_success(ops, raised, words):
    ops.answer["create_account_choice"] = raised
    ctx = _ctx(**{specs.ACCOUNT_CHOICES_KEY: {PIN: [OLD]}})
    out = await _all(ca.run_choice(ctx, _choice(), {}))
    assert not out[-1].ok and words in out[-1].text and "Made" not in out[-1].text
    assert ctx.state[specs.ACCOUNT_CHOICES_KEY][PIN] == [OLD] and ca.made_choice(ctx, 1) is None


async def test_no_account_that_takes_it_runs_nothing(ops):
    ctx = _ctx(**{CONNECTED_ACCOUNTS_KEY: [ACCOUNTS[1]]})
    out = await _all(ca.run_choice(ctx, _choice(), {}))
    assert ops.calls == [] and not out[-1].ok and out[-1].code == "not_creatable"


# --- set in the same batch -------------------------------------------------------------------- #
async def test_a_later_setting_of_dollar_n_sets_what_it_made(ops, monkeypatch):
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": False}
    ctx = _ctx(**{specs.ACCOUNT_CHOICES_KEY: {PIN: [OLD]}})
    await _all(ca.run_choice(ctx, _choice(), {}))
    ctx.state[RUN_SCOPE_KEY] = "a2"
    action = ca.with_made_choices(ctx, _set())
    change = action.settings[0]
    assert json.loads(change.value) == "222" and change.accounts == [PIN]
    # The settings op's board check reads the turn's list: the new board is in it, no read.
    monkeypatch.setattr(specs, "read_account_choices", None)
    assert "222" in {b["value"] for b in specs.choices_of(ctx.state, PIN)}


async def test_a_dollar_n_that_made_nothing_stays_as_given(ops):
    ctx = _ctx()
    action = ca.with_made_choices(ctx, _set())
    assert action.settings[0].value == '"$1"'  # the op refuses it (unknown board), never another board


async def test_a_choice_made_in_an_earlier_turn_is_not_this_turns(ops):
    ops.answer["create_account_choice"] = {"choice": NEW, "already_exists": False}
    ctx = _ctx()
    await _all(ca.run_choice(ctx, _choice(), {}))
    ctx.state[TURN_RECORD_KEY] = {"task_id": "turn-2"}
    assert ca.made_choice(ctx, 1) is None


def test_run_op_serves_the_operation_the_choice_calls():
    """The adapter's operation is one ``run_op`` registers (live 11-29: a KeyError the stubbed tests missed)."""
    import asyncio
    from importlib import import_module

    from app.mcp.registry import TOOL_MANIFEST

    for module in account_data._TOOL_MODULES:
        import_module(module)
    assert "create_account_choice" in TOOL_MANIFEST
    caller = account_data.chat_caller({"_user_id": UID})

    async def run():
        # The body runs (no stub): a malformed connection id is the operation's own refusal, never a KeyError.
        with pytest.raises(AccountDataError):
            await account_data.run_op("create_account_choice", caller, connection_id="nope", field="board_id",
                                      name="x")

    asyncio.run(run())
