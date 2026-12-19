"""Agent v2: an action names an account by the connection id the accounts line gives every connected account,
the chat's account set empty or not (round 1: a card's chat on no account refused "shorten it and
schedule it on my X @handle" twice as ``unknown_account``: the line gave no id for it); no words are read for an
account, and a batch held for an account that is none of theirs keeps its
other steps."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions, held_on_accounts
from app.agents.graph.agent_v2.prompt import chat_accounts_line
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

X, T1, T2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", \
    "33333333-3333-4333-8333-333333333333"
ACCOUNTS = [{"id": X, "platform": "x", "username": "janetroe"},
            {"id": T1, "platform": "threads", "username": "alpha"},
            {"id": T2, "platform": "threads", "username": "beta"}]
MESSAGE = "shorten it and schedule it on my X @janetroe tomorrow at 9:00"


def _state(**extra) -> dict:
    """A card's chat begun by an AI app: one board post, no chat account (no ``social_connection_id``)."""
    return {"_turn_message": MESSAGE, "posts": [{"id": "p1", "post": "a long basil post"}],
            CONNECTED_ACCOUNTS_KEY: list(ACCOUNTS), **extra}


def _batch(accounts: list[str]) -> list[dict]:
    return [{"kind": "edit", "targets": ["1"], "instruction": "shorter", "mode": "rewrite"},
            {"kind": "schedule", "op": "schedule", "targets": ["1"], "at": "2026-11-30T09:00",
             "at_quote": "tomorrow at 9:00", "accounts": accounts, "accounts_quote": "my X @janetroe"}]


def test_the_schedule_beside_the_edit_passes_by_the_accounts_id_and_never_by_words():
    state = _state()
    assert check_batch(state, Batch.model_validate({"actions": _batch([X])}).actions, []) == []
    # A handle, a label or a network is no id: refused, never resolved from its words.
    for words in ("@janetroe", "X @janetroe", "x", "@alpha", "threads"):
        actions = Batch.model_validate({"actions": _batch([words])}).actions
        assert [e["code"] for e in check_batch(state, actions, [])] == ["unknown_account"], words

    def setting(account: str) -> list[str]:
        actions = Batch.model_validate({"actions": [{"kind": "schedule", "op": "set_settings", "targets": ["1"],
                                                     "settings": [{"key": "reply_settings", "value": "\"following\"",
                                                                   "value_quote": "x", "accounts": [account]}]}]}).actions
        return [e["code"] for e in check_batch(state, actions, [])]

    assert "unknown_account" not in setting(T2) and "unknown_account" in setting("@beta")


async def test_the_tool_keeps_the_id_in_a_chat_on_no_account_and_with_accounts():
    for extra in ({}, {"social_connection_id": T1}):
        state = _state(**extra)
        tc = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1",
                             session=SimpleNamespace(events=[]))
        ok = await apply_actions(tc, actions=_batch([X]), message="Shortening and scheduling.",
                                 reply_language="English")
        assert ok["status"] == "ok" and state[BATCH_KEY]["actions"][1]["accounts"] == [X]
        assert state[BATCH_KEY]["held"] == [] and state[BATCH_KEY]["message"] == "Shortening and scheduling."


async def test_a_last_round_refused_only_for_an_unknown_account_keeps_the_edit(monkeypatch):
    state = _state()
    tc = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
    first = await apply_actions(tc, actions=_batch(["@nobody"]), message="On it.", reply_language="English")
    assert first["status"] == "error" and [e["code"] for e in first["errors"]] == ["unknown_account"]
    second = await apply_actions(tc, actions=_batch(["@nobody"]), message="Shortening and scheduling.",
                                 reply_language="English")
    assert second["status"] == "ok" and state[BATCH_KEY]["held"] == [2] and state[BATCH_KEY]["message"] == ""

    ran: list = []

    async def edit(ctx, action, made=None):
        ran.append(action.kind)
        yield ActionResult(ok=True, noop=False, text="Shortened post 1.")

    async def schedule(ctx, action, made=None):
        ran.append(action.kind)
        yield ActionResult(ok=True, noop=False, text="Scheduled.")

    async def english(state, text, **kw):
        return text

    monkeypatch.setitem(executor.ADAPTERS, "edit", edit)
    monkeypatch.setitem(executor.ADAPTERS, "schedule", schedule)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", english)
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == ["edit"]
    texts = [p.text for e in events if e.content is not None and not e.isolation_scope
             for p in e.content.parts or [] if p.text]
    assert texts == ["Shortened post 1.\n\n" + executor.HELD_LINE]
    done = state[executor.LEDGER_KEY]["done"]
    assert (done["1"]["ok"], done["2"]["ok"], done["2"]["code"]) == (True, False, "held_account")


def test_only_an_account_refusal_with_a_step_left_is_held():
    unknown = {"action": 2, "code": "unknown_account"}
    assert held_on_accounts([unknown], 2) == [2]
    assert held_on_accounts([unknown, {"action": 1, "code": "quote_not_found"}], 2) == []
    assert held_on_accounts([{"action": 1, "code": "unknown_account"}], 1) == []   # nothing would run
    assert held_on_accounts([], 2) == []


def test_the_accounts_line_gives_every_connected_accounts_id():
    line = chat_accounts_line(_state())
    assert line.startswith('"Write for" — new posts go here: no account yet; new posts are written with none.')
    assert all(f"(id {a['id']})" in line for a in ACCOUNTS) and "@janetroe" in line
    line = chat_accounts_line(_state(social_connection_id=X))
    assert f"@janetroe (id {X}), main." in line and "Their other connected accounts: " in line
    assert line.count(X) == 1 and T1 in line and T2 in line
    # Nothing connected: no picker is on the screen, so none is named as the fix.
    assert chat_accounts_line({CONNECTED_ACCOUNTS_KEY: []}).startswith(
        'They have no connected account, so no account picker ("Write for") is shown')
    from types import SimpleNamespace

    from app.services.networks.registry import acting_for

    with acting_for(SimpleNamespace(is_admin=True)):  # every network open: no closed-networks line
        assert chat_accounts_line({CONNECTED_ACCOUNTS_KEY: [ACCOUNTS[0]], "social_connection_id": X}).endswith(
            ", main.")


# --- the edit's heads-up beside a later send of the same post ---------------------------------------------- #
async def test_an_edit_then_schedule_turn_leaves_the_no_account_heads_up_to_the_schedule(monkeypatch):
    """"Updated post 1 … Heads-up: post 1 goes to no account yet … Scheduled post 1 … on X"."""
    from app.agents.graph.pipeline import blocker_line

    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: [[{
        "account_id": None, "code": "no_channel", "kind": "accounts"}] for _ in posts])

    async def edit(ctx, action, made=None):
        for pid in ("p1", "p2"):
            ctx.state[f"_pending_update:{pid}"] = {"post_id": pid, "content": "short"}
        line = await blocker_line.edit_line(ctx.state)
        yield ActionResult(ok=True, noop=False, text="\n\n".join(t for t in ("Updated the posts.", line) if t))

    async def schedule(ctx, action, made=None):
        blocker_line.record(ctx.state, answered=["p1"])  # its finalizer's: the reply speaks for post 1
        yield ActionResult(ok=True, noop=False, text="Scheduled post 1 on X.")

    async def english(state, text, **kw):
        return text

    monkeypatch.setitem(executor.ADAPTERS, "edit", edit)
    monkeypatch.setitem(executor.ADAPTERS, "schedule", schedule)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", english)
    monkeypatch.setattr("app.agents.graph.pipeline.edit_first.apply_staged_edits", lambda state: None)

    def batch(actions):
        return {"_user_id": "u1", "_timezone": "UTC", "posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}],
                BATCH_KEY: {"turn": "i1", "actions": actions, "message": "", "said_beside": False, "held": []}}

    def reply(events):
        return [p.text for e in events if e.content is not None and not e.isolation_scope
                for p in e.content.parts or [] if p.text][-1]

    edit_both = {"kind": "edit", "targets": ["1", "2"], "instruction": "shorter"}
    state = batch([edit_both, {"kind": "schedule", "op": "schedule", "targets": ["1"], "at": "2026-11-30T09:00"}])
    text = reply([e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)])
    assert "post 1 goes to no account" not in text and "post 2 goes to no account yet" in text
    assert text.index("Scheduled post 1 on X.") < text.index("Heads-up:")  # one line, at the reply's end
    assert state[blocker_line.RECORD_KEY] is None
    alone = batch([edit_both])
    text = reply([e async for e in executor.executor_node(FakeCtx(alone, invocation_id="i1"), None)])
    assert "posts 1 and 2 go to no account yet" in text
