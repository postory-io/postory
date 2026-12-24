"""Publish now from a Studio chat through the real graph.

Same harness as ``test_graph_schedule_branch.py``: the real root workflow on a real
Runner, the router and the schedule planner replaced by stubs, the ops' DB half
(``schedule.run_plan``, ``schedule._accounts``) faked — ``services/studio_publish``
runs on the database in ``tests/unit/agents/test_studio_publish.py``. No model is called.

What it pins: a ``publish_now`` op publishes in that turn — the reply says so with the
status card, never a card to confirm; the card's button is a plan built in code for its
one post, no model; the turn is unbilled.
"""

from __future__ import annotations

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import schedule as schedule_mod
from app.agents.shared.constants import (
    ACTION_CARDS_LOG_KEY,
    TURN_INTENT_KEY,
    TURN_POST_IDS_KEY,
)
from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture import)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    reply,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

CID, CID2 = "11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333"

def _result(op, code, ok=True, **extra) -> dict:
    base = {"op": op, "ok": ok, "code": code, "params": {}, "post_id": "d1", "session_post_id": "p1",
            "scheduled_post_ids": [], "connection_ids": [CID, CID2], "at": None, "next_allowed_at": None,
            "issues": []}
    return {**base, **extra}


def _no_model(*_a, **_k):
    raise AssertionError("a model ran on a button turn")


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: ([], {CID: "x @me", CID2: "bluesky @me"}))
    seen: dict = {}

    def fake_run_plan(user_id, state, plan):
        seen["plan"] = plan
        return [dict(r, params=dict(r["params"])) for r in seen.get("results", [])], {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return seen


def _seed(**extra):
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id="22222222-2222-2222-2222-222222222222",
                       _timezone="UTC", social_connection_id=CID, **extra)


async def test_a_publish_request_publishes_with_no_card_to_confirm(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub(
        "schedule_planner", {"operations": [{"action": "publish_now"}]}))
    env["results"] = [_result("publish_now", "publishing", params={"task_ids": ["t1", "t2"]})]

    events, state = await drive(_seed(), "publish it now")

    assert reply(events) == "Publishing post 1 on X, Bluesky now — the status is below."
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["kind"] == "publish_status" and card["task_ids"] == ["t1", "t2"]
    assert state["_noop"] is True


async def test_the_cards_button_publishes_its_post_with_no_model(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", _no_model))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", _no_model))
    env["results"] = [_result("publish_now", "publishing", params={"task_ids": ["t1"]})]

    events, state = await drive(
        _seed(**{TURN_INTENT_KEY: "offer_publish", TURN_POST_IDS_KEY: ["p1"]}), "Publish now",
    )

    [op] = env["plan"].operations
    assert (op.action, op.list, op.post_id) == ("publish_now", "board", "p1")
    assert reply(events).startswith("Publishing post 1")
    assert [c["kind"] for c in state[ACTION_CARDS_LOG_KEY][-1]["cards"]] == ["publish_status"]


@pytest.mark.parametrize("intent,action", [("queue_post", "schedule_next_slot"), ("save_post", "save_draft")])
def test_the_other_placing_buttons(intent, action):
    plan = schedule_mod.button_plan({TURN_INTENT_KEY: intent, TURN_POST_IDS_KEY: ["p1"]})
    assert plan == {"operations": [{"action": action, "list": "board", "post_id": "p1"}]}
    # A click naming no post plans nothing — never the planner's read of the label.
    assert schedule_mod.button_plan({TURN_INTENT_KEY: intent}) == {"operations": [], "error_code": "needs_post"}
    assert schedule_mod.button_plan({TURN_INTENT_KEY: "recreate", TURN_POST_IDS_KEY: ["p1"]}) is None
