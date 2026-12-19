""""fix them" and the blocker line, by stub turns (router and planner stubs, no model).

What it pins: the router's SCHEDULE definition names "fix them"; a fix_issues plan runs through the apply node's
``run_with_fixes`` (a clean card: nothing to fix, not billed; an over-limit text: shortened, billed); a setup turn
whose post won't go out ends with code's one line, as written, after the reply.
"""

from __future__ import annotations

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import schedule as schedule_mod
from app.agents.graph.pipeline import schedule_fix_ops as fix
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
RECONNECT = {"code": "reconnect_required", "field": "connection_id", "message": "Reconnect @me_th",
             "account_id": TH, "kind": "reconnect"}


def _env(monkeypatch, plan: dict, results: list[dict]) -> dict:
    seen: dict = {"plans": []}
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: (
        [], {CID: "x @me", TH: "threads @me_th"}))
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [])
    monkeypatch.setattr("app.agents.shared.connected_accounts.load_connected_accounts", lambda user_id: [
        {"id": CID, "platform": "x", "username": "me"}, {"id": TH, "platform": "threads", "username": "me_th"}])
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", plan))

    def fake_run_plan(user_id, state, p):
        seen["plans"].append([o.action for o in p.operations])
        return list(results), {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return seen


def _seed():
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id=USER, _timezone="UTC",
                       social_connection_id=CID)


def test_the_router_names_fix_them_as_schedule():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION as router

    flat = router.replace("\n  ", " ").replace("\n ", " ")
    assert 'And fixing those issues ("fix them", "fix the issues on post 1", "fix what you can and queue it")' in flat
    assert 'to fix those issues ("fix them") or why it failed → output SCHEDULE' in flat


@pytest.mark.usefixtures("graph_env")
async def test_fix_them_on_a_clean_card_says_so_and_is_free(monkeypatch):
    seen = _env(monkeypatch, {"operations": [{"action": "fix_issues", "list": "board", "position": 1}]}, [])
    monkeypatch.setattr(fix, "_read", lambda user_id, state, entry, named, split=False: {"issues": [], "accounts": {}})

    events, state = await drive(_seed(), "fix them")

    assert seen["plans"] == []  # the fix op runs in run_with_fixes, never in run_plan
    assert reply(events) == "Post 1 has nothing to fix — it can go out as it is."
    assert state["_noop"] is True


@pytest.mark.usefixtures("graph_env")
async def test_fix_them_shortens_through_the_writer_and_bills(monkeypatch):
    _env(monkeypatch, {"operations": [{"action": "fix_issues", "list": "board", "position": 1}]}, [])
    monkeypatch.setattr(fix, "_read", lambda user_id, state, entry, named, split=False: {
        "issues": [{"code": "text_too_long", "field": "parts[0].text", "account_id": CID, "kind": "text"}],
        "accounts": {CID: {"platform": "x", "limit": 280}}})

    async def fake_shorten(ctx, op, post_id, ids, accounts):
        return [fix._result(op, "text_shortened", True, session_post_id=post_id, connection_ids=ids,
                            params={"length": 270, "limit": 280, "notes": []})]

    monkeypatch.setattr(fix, "_shorten", fake_shorten)
    monkeypatch.setattr(fix, "_undo_from", lambda state, post_id, before: None)

    events, state = await drive(_seed(), "fix them")

    assert reply(events) == "Post 1, X @me: shortened to 270 characters to fit its 280 limit."
    assert state["_noop"] is False


@pytest.mark.usefixtures("graph_env")
async def test_a_setup_turn_ends_with_codes_blocker_line_as_written(monkeypatch):
    from app.agents.graph.pipeline import blocker_line

    _env(monkeypatch, {"operations": [{"action": "set_accounts", "list": "board", "position": 1, "mode": "only",
                                       "connection_ids": [CID, TH], "accounts_quote": "only X and Threads"}]},
         [{"op": "set_accounts", "ok": True, "code": "accounts_set", "session_post_id": "p1",
           "connection_ids": [CID, TH], "params": {"added": [TH], "removed": []}}])
    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: [[RECONNECT] for _ in posts])

    events, _state = await drive(_seed(), "only X and Threads")

    assert reply(events).endswith(
        "\n\nHeads-up: post 1 can't go out yet on Threads @me_th (needs a reconnect) — reconnect it on the Channels "
        "page.")


@pytest.mark.usefixtures("graph_env")
async def test_a_setup_turn_with_a_reconnect_and_a_fixable_issue_keeps_fix_them(monkeypatch):
    from app.agents.graph.pipeline import blocker_line

    _env(monkeypatch, {"operations": [{"action": "set_accounts", "list": "board", "position": 1, "mode": "only",
                                       "connection_ids": [CID, TH], "accounts_quote": "only X and Threads"}]},
         [{"op": "set_accounts", "ok": True, "code": "accounts_set", "session_post_id": "p1",
           "connection_ids": [CID, TH], "params": {"added": [TH], "removed": []}}])
    too_long = {"code": "text_too_long", "field": "parts[0].text", "account_id": CID, "kind": "text"}
    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: [[RECONNECT, too_long]
                                                                                        for _ in posts])

    events, _state = await drive(_seed(), "only X and Threads")

    assert reply(events).endswith(
        "\n\nHeads-up: post 1 can't go out yet on Threads @me_th (needs a reconnect) and X @me (too long) — "
        'say "fix them" and I\'ll fix what I can.')
