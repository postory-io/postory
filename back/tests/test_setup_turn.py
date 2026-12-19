"""The accounts asks reach SCHEDULE's set_accounts / use_shared_text, by stub turns.

The router and both planners are stubs (no model); the ops' DB half is faked (the ops run on the database in
``tests/unit/agents/test_setup_ops.py``). What it pins: the router's SCHEDULE definition and the edit
planner's ``calendar_ask`` name these asks (finding c: "and for Bluesky too" on a card on no account is
an accounts change, never an edit of the shared text); an edit planner's calendar_ask goes on to SCHEDULE; a
set_accounts plan answers with its code's lines, unbilled.
"""

from __future__ import annotations

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import schedule as schedule_mod
from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture import)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    reply,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

CID = "11111111-1111-1111-1111-111111111111"
TH = "33333333-3333-3333-3333-333333333333"
LI = "44444444-4444-4444-4444-444444444444"
USER = "22222222-2222-2222-2222-222222222222"

ASKS = ("make post 2 only for X and Threads", "remove Threads from it", "add Bluesky too", "post it to no account")


def _result(op, code, **extra) -> dict:
    return {"op": op, "ok": True, "code": code, "params": {}, "post_id": None, "session_post_id": "p1",
            "scheduled_post_ids": [], "connection_ids": [CID, TH], "at": None, "next_allowed_at": None,
            "issues": [], **extra}


def _env(monkeypatch, plan: dict, results: list[dict], route: str = "SCHEDULE") -> dict:
    seen: dict = {}
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": route}))
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: (
        [], {CID: "x @me", TH: "threads @me_th", LI: "linkedin @me_li"}))
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [])
    monkeypatch.setattr("app.agents.shared.connected_accounts.load_connected_accounts", lambda user_id: [
        {"id": CID, "platform": "x", "username": "me"}, {"id": TH, "platform": "threads", "username": "me_th"},
        {"id": LI, "platform": "linkedin", "username": "me_li"}])
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", plan))

    def fake_run_plan(user_id, state, p):
        seen["plan"] = p
        return list(results), {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return seen


def _seed():
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id=USER, _timezone="UTC",
                       social_connection_id=CID)


def test_the_router_and_the_edit_planner_send_the_accounts_asks_to_schedule():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as router
    from app.agents.graph.pipeline.edit_plan_resolution import ACCOUNTS_ASK_RULE, create_edit_planner
    from app.agents.graph.pipeline.schedule_planner_prompt import _SCHEDULE_PLANNER_INSTRUCTION as planner

    flat = " ".join(router.split())
    for ask in ASKS:
        assert ask in flat
        assert ask in " ".join(ACCOUNTS_ASK_RULE.split())
    assert "use the shared text again for Threads" in flat
    assert '"and for Bluesky too"' in ACCOUNTS_ASK_RULE  # Finding (c)
    assert "So does a command that only changes which accounts a post goes to" in flat
    assert ACCOUNTS_ASK_RULE in create_edit_planner().instruction
    for action in ("- set_accounts —", "- use_shared_text —", "IN ORDER:"):
        assert action in planner


@pytest.mark.usefixtures("graph_env")
async def test_set_accounts_answers_with_each_account_changed(monkeypatch):
    plan = {"operations": [
        {"action": "set_accounts", "accounts_mode": "only", "list": "board", "position": 1,
         "connection_ids": [CID, TH]},
        {"action": "schedule_next_slot", "list": "board", "position": 1}]}
    seen = _env(monkeypatch, plan, [
        _result("set_accounts", "accounts_set", params={"mode": "only", "added": [TH], "removed": [LI],
                                                       "cancelled": []}),
        _result("schedule_next_slot", "skipped_setup", ok=False, params={"op": "schedule_next_slot"})])

    events, state = await drive(_seed(), "only X and Threads, and queue it")

    assert [(o.action, o.accounts_mode) for o in seen["plan"].operations] == [
        ("set_accounts", "only"), ("schedule_next_slot", "")]
    text = reply(events)
    assert "Post 1 now goes to X, Threads." in text
    assert "- Added Threads @me_th." in text and "- Took LinkedIn me_li off." in text
    assert "I didn't queue post 1: the change to it above didn't go through." in text
    assert state["_noop"] is True  # a setup turn is never billed, as the card's buttons


@pytest.mark.usefixtures("graph_env")
async def test_an_accounts_ask_the_router_sent_to_edit_goes_on_to_schedule(monkeypatch):
    """The edit planner reads it as calendar_ask: the turn goes on to SCHEDULE, never an edit of the text."""
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {
        "operations": [], "error": "That's an accounts change.", "error_code": "calendar_ask"}))
    seen = _env(monkeypatch, {"operations": [
        {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
         "network": "bluesky", "network_quote": "Bluesky"}]},
        [_result("set_accounts", "accounts_unchanged", connection_ids=[CID])], route="EDIT")

    events, _state = await drive(_seed(), "and for Bluesky too")

    assert seen["plan"].operations[0].action == "set_accounts"
    assert reply(events) == "Post 1 already goes to X — nothing to change."
