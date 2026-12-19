"""The settings asks reach SCHEDULE's set_settings, by stub turns.

The router and both planners are stubs (no model); the ops' DB half is faked (the op runs on the database in
``tests/unit/agents/test_settings_ops.py``). What it pins: the router's SCHEDULE definition, the edit
planner's ``calendar_ask`` and the schedule planner name these asks and the NETWORK SETTINGS block; a title or
tags alone planned as EDIT's retitle goes on to SCHEDULE (one route); a value the network refuses gets one
replan with its field errors, and only the corrected set_settings ops run again.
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

ASKS = ("turn on ghost for Threads", "only people I follow can reply on X", "add a YouTube title: How we ship weekly",
        "write a title for YouTube")


def _result(code, ok=True, **extra) -> dict:
    return {"op": "set_settings", "ok": ok, "code": code, "params": {}, "post_id": None, "session_post_id": "p1",
            "scheduled_post_ids": [], "connection_ids": [CID], "at": None, "next_allowed_at": None, "issues": [],
            **extra}


def _env(monkeypatch, plan, results: list[list[dict]], route: str = "SCHEDULE") -> dict:
    seen: dict = {"plans": [], "inputs": []}
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": route}))
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: (
        [], {CID: "x @me", TH: "threads @me_th"}))
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [])
    monkeypatch.setattr("app.agents.shared.connected_accounts.load_connected_accounts", lambda user_id: [
        {"id": CID, "platform": "x", "username": "me"}, {"id": TH, "platform": "threads", "username": "me_th"}])
    planner = agent_stub("schedule_planner", plan, seen["inputs"])
    monkeypatch.setattr(pw, "create_schedule_planner", planner)
    monkeypatch.setattr(schedule_mod, "create_schedule_planner", planner)

    def fake_run_plan(user_id, state, p):
        seen["plans"].append(p)
        return list(results[min(len(seen["plans"]), len(results)) - 1]), {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return seen


def _seed():
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id=USER, _timezone="UTC",
                       social_connection_id=CID)


def test_the_router_the_edit_planner_and_the_schedule_planner_name_the_settings_asks():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as router
    from app.agents.graph.pipeline.edit_plan_resolution import SETTINGS_ASK_RULE, create_edit_planner
    from app.agents.graph.pipeline.schedule_planner_prompt import _SCHEDULE_PLANNER_INSTRUCTION as planner

    flat = " ".join(router.split())
    for ask in ASKS:
        assert ask in flat and ask in " ".join(SETTINGS_ASK_RULE.split()) and ask in " ".join(planner.split())
    assert "community on X" in flat
    assert create_edit_planner().instruction.endswith(SETTINGS_ASK_RULE)
    assert "- set_settings —" in planner and '"the user\'s own choice"' in planner
    assert '"let followers reply on X"' in " ".join(planner.split()) and "never the nearest one" in " ".join(planner.split())


def test_the_settings_block_lists_the_users_networks_without_tiktoks_creator_choices():
    from app.agents.graph.pipeline.schedule_settings import settings_block

    state = {"posts": [{"id": "p1"}], "_connected_accounts": [
        {"id": CID, "platform": "x", "username": "me"}, {"id": "t", "platform": "tiktok", "username": "tt"},
        {"id": "l", "platform": "linkedin", "username": "li"}]}
    block = settings_block(state, {CID: "x @me"})
    assert "- x: community_id" in block
    # A label that repeats its value is left out: everyone, not everyone "Everyone".
    assert 'reply_settings (everyone|following "Accounts you follow"|mentionedUsers' in block
    assert "share_with_followers (true|false; default true; requires community_id)" in block
    assert "- linkedin: no settings" in block
    assert "- tiktok: post_type" in block and "privacy_level" not in block and "TikTok's own preview screen" in block
    assert "youtube" not in block  # only the user's own networks
    assert settings_block({"posts": []}, {}) == ""


@pytest.mark.usefixtures("graph_env")
async def test_a_title_alone_planned_as_retitle_goes_on_to_set_settings(monkeypatch):
    """One route: EDIT's retitle of a title alone hands the turn to SCHEDULE's set_settings (generate)."""
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {"operations": [
        {"post_id": "p1", "op": "retitle", "title_tags": "title", "instruction": "write a title for YouTube"}]}))
    seen = _env(monkeypatch, {"operations": [{"action": "set_settings", "list": "board", "position": 1, "settings": [
        {"key": "title", "generate": True, "network": "youtube"}]}]},
        [[_result("needs_account", ok=False, params={"network": "youtube", "handles": [], "key": "title"})]],
        route="EDIT")

    events, state = await drive(_seed(), "write a title for YouTube")

    assert seen["plans"][0].operations[0].action == "set_settings"
    assert reply(events) == ("You have no YouTube account connected — connect one on the Channels page, then ask "
                             "me again.")
    assert state["_noop"] is True  # a setup turn is never billed


@pytest.mark.usefixtures("graph_env")
async def test_a_refused_value_is_replanned_once_with_its_field_errors(monkeypatch):
    calls = {"n": 0}

    def plan(ctx, node_input):
        calls["n"] += 1
        value = "friends" if calls["n"] == 1 else "following"
        return {"operations": [{"action": "set_settings", "list": "board", "position": 1, "settings": [
            {"key": "reply_settings", "value": value, "value_quote": "only my friends can reply", "network": "x"}]}]}

    refused = _result("settings_invalid", ok=False, params={
        "key": "reply_settings", "network": "x", "value": "friends",
        "fields": {"platform": "x", "errors": [{"field": "reply_settings", "code": "literal_error"}]}})
    seen = _env(monkeypatch, plan, [[refused], [_result("setting_set", params={
        "key": "reply_settings", "network": "x", "value": "following"})]])

    events, _state = await drive(_seed(), "only my friends can reply on X")

    assert [p.operations[0].settings[0].value for p in seen["plans"]] == ["friends", "following"]
    feedback = str(seen["inputs"][-1])
    assert "CODE REFUSED THESE SETTINGS" in feedback and "reply_settings=friends refused (reply_settings: " \
        "literal_error); allowed: everyone|following \"Accounts you follow\"" in feedback
    assert reply(events) == "Post 1 — Who can reply on X @me: Accounts you follow."  # code's line, no rewrite


@pytest.mark.usefixtures("graph_env")
async def test_a_value_still_refused_after_the_replan_names_its_allowed_values(monkeypatch):
    refused = _result("settings_invalid", ok=False, params={
        "key": "reply_settings", "network": "x", "value": "friends",
        "fields": {"platform": "x", "errors": [{"field": "reply_settings", "code": "literal_error"}]}})
    seen = _env(monkeypatch, {"operations": [{"action": "set_settings", "list": "board", "position": 1, "settings": [
        {"key": "reply_settings", "value": "friends", "value_quote": "only my friends", "network": "x"}]}]},
        [[refused], [dict(refused, params=dict(refused["params"]))]])

    events, _state = await drive(_seed(), "only my friends can reply on X")

    assert len(seen["plans"]) == 2  # one replan, never a third
    assert ("X @me doesn't take that who can reply — it takes Everyone, Accounts you follow, Only accounts you "
            "mention, Your subscribers or Verified accounts.") in reply(events)
