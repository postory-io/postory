"""The issues asks reach SCHEDULE's show_issues / explain_failure, by stub turns.

The router and both planners are stubs (no model); the ops' DB half is faked (the ops run on the database in
``tests/unit/agents/test_card_issues.py``). What it pins: the router's SCHEDULE definition and the edit
planner's ``calendar_ask`` name these asks; a show_issues or explain_failure plan answers with its code's line;
the planner reads each board post's card (its accounts and issues) under BOARD ON THE CALENDAR.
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
USER = "22222222-2222-2222-2222-222222222222"


def _result(op, code, **extra) -> dict:
    return {"op": op, "ok": True, "code": code, "params": {}, "post_id": None, "session_post_id": "p1",
            "scheduled_post_ids": [], "connection_ids": [CID, TH], "at": None, "next_allowed_at": None,
            "issues": [], **extra}


def _env(monkeypatch, plan: dict, results: list[dict], facts=None) -> dict:
    seen: dict = {}
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: (
        [], {CID: "x @me", TH: "threads @me_th"}))
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: facts or [])
    monkeypatch.setattr("app.agents.shared.connected_accounts.load_connected_accounts", lambda user_id: [
        {"id": CID, "platform": "x", "username": "me"}, {"id": TH, "platform": "threads", "username": "me_th"}])

    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", plan))

    def fake_run_plan(user_id, state, p):
        seen["plan"] = p
        return list(results), {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return seen


def _seed():
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id=USER, _timezone="UTC",
                       social_connection_id=CID)


def test_the_router_and_the_edit_planner_send_the_issues_asks_to_schedule():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as _ROUTER_INSTRUCTION
    from app.agents.graph.pipeline.edit_plan_resolution import ISSUES_ASK_RULE, create_edit_planner

    for ask in ("what's wrong with post 1?", "why can't I queue it?", "why did it fail on Threads?"):
        assert ask in _ROUTER_INSTRUCTION
        assert ask in ISSUES_ASK_RULE
    assert "or why it failed → output SCHEDULE" in _ROUTER_INSTRUCTION.replace("\n  ", " ").replace("\n ", " ")
    assert ISSUES_ASK_RULE in create_edit_planner().instruction  # ACCOUNTS_ASK_RULE follows it


@pytest.mark.usefixtures("graph_env")
async def test_show_issues_answers_with_each_blocked_account(monkeypatch):
    issues = [{"code": "reconnect_required", "field": "connection_id", "message": "Reconnect @me_th before publishing",
               "account_id": TH, "kind": "reconnect"}]
    seen = _env(monkeypatch, {"operations": [{"action": "show_issues", "list": "board", "position": 1}]},
                [_result("show_issues", "card_issues", params={"issues": issues})])

    events, state = await drive(_seed(), "what's wrong with post 1?")

    assert seen["plan"].operations[0].action == "show_issues"
    assert reply(events) == ("Post 1 can't go out yet on 1 account:\n- Threads @me_th: needs a reconnect on the "
                             "Channels page.\n\nIt can go out as it is on X.")
    assert state["_noop"] is True  # a read is never billed


@pytest.mark.usefixtures("graph_env")
async def test_explain_failure_answers_with_the_reason_and_the_retry(monkeypatch):
    _env(monkeypatch, {"operations": [{"action": "explain_failure", "list": "board", "position": 1,
                                       "connection_ids": [TH]}]},
         [_result("explain_failure", "failure_explained", connection_ids=[TH], at="2026-11-27T12:48:00+00:00",
                  params={"failure_code": "rate_limited", "reconnect": False,
                          "reason": "The platform rate limit was reached. Wait before retrying."})])

    events, _state = await drive(_seed(), "why did it fail on Threads?")

    assert reply(events) == ("Post 1 failed on Threads (Fri Nov 27, 12:48): The platform rate limit was reached. "
                             'Wait before retrying. Say "retry post 1" to publish it again now, or add a time to '
                             "re-schedule it.")


def test_the_planner_reads_each_card_under_its_board_post():
    from app.agents.graph.pipeline.schedule_targets import board_standing_block

    state = {"posts": [{"id": "p1"}], "_timezone": "UTC"}
    facts = [{"accounts": [
        {"id": CID, "primary": True, "text": "shared", "settings": {"reply_settings": "following"}},
        {"id": TH, "primary": False, "text": "own", "settings": {}, "lock": "queued", "at": "2026-11-30T09:00:00+00:00"}],
        "issues": [{"code": "reconnect_required", "kind": "reconnect", "account_id": TH}]}]
    block = board_standing_block(state, [], {CID: "x @me", TH: "threads @me_th (connected, not in this chat)"}, facts)
    assert block.splitlines()[1:] == [
        "  card accounts: x @me (main, shared text, reply_settings=following); threads @me_th (own text, queued "
        "Mon Nov 30, 09:00)",
        "  card issues: threads @me_th: reconnect_required (reconnect)",
    ]
    assert board_standing_block(state, [], {}, [{"accounts": [], "issues": []}]).splitlines()[2] == (
        "  card issues: none — it can go out")
