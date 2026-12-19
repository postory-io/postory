"""Publish now from a Studio chat through the real graph.

Same harness as ``test_graph_schedule_branch.py``: the real root workflow on a real
Runner, the router and the schedule planner replaced by stubs, the ops' DB half
(``schedule.run_plan``, ``schedule._accounts``) and the click's
(``schedule.confirm_offer``) faked — ``services/studio_publish`` runs on the
database in ``tests/unit/agents/test_studio_publish.py``. No model is called.

What it pins: a ``publish_now`` op only OFFERS — the offer is kept in state and
the reply carries one confirmation card without its tokens; the card's click
(``intent="publish_now"`` + ``offer_id``) reaches ``publish_confirmed`` with no
model and spends only the previous reply's offer; a typed "yes" never publishes
and drops the offer; the click turn is unbilled; the placing button's plan is
built in code.
"""

from __future__ import annotations

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import schedule as schedule_mod
from app.agents.graph.pipeline.schedule_ops import OFFER_PARAM
from app.agents.shared.constants import (
    ACTION_CARDS_LOG_KEY,
    PUBLISH_OFFER_KEY,
    TURN_INTENT_KEY,
    TURN_OFFER_ID_KEY,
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
OFFER = {
    "offer_id": "o1", "post_id": "d1", "session_post_id": "p1", "target_ids": [CID, CID2],
    "targets": [{"connection_id": CID, "token": "secret-1", "content_digest": "f1", "credits": 1},
                {"connection_id": CID2, "token": "secret-2", "content_digest": "f2", "credits": 1}],
    "content_digest": "f1|f2", "credits": 2, "preview": "A post about tea",
    "expires_at": "2026-11-15T10:10:00+00:00",
}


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
    seen: dict = {"confirm": []}

    def fake_run_plan(user_id, state, plan):
        seen["plan"] = plan
        return [dict(r, params=dict(r["params"])) for r in seen.get("results", [])], {}

    def fake_confirm(user_id, made, offer_id):
        seen["confirm"].append((made, offer_id))
        return list(seen.get("click", []))

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    monkeypatch.setattr(schedule_mod, "confirm_offer", fake_confirm)
    return seen


def _seed(**extra):
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id="22222222-2222-2222-2222-222222222222",
                       _timezone="UTC", social_connection_id=CID, **extra)


async def test_a_publish_request_only_offers_one_card_without_its_tokens(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub(
        "schedule_planner", {"operations": [{"action": "publish_now"}]}))
    env["results"] = [_result("publish_now", "publish_offered", params={"offer_id": "o1", "credits": 2,
                                                                        OFFER_PARAM: OFFER})]

    events, state = await drive(_seed(), "publish it now")

    assert reply(events) == "Post 1 is ready to publish on X, Bluesky — check the preview below and press Publish now."
    assert state[PUBLISH_OFFER_KEY] == OFFER  # kept for the click
    assert env["confirm"] == []  # nothing dispatched
    cards = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert cards == [{
        "kind": "publish_offer", "offer_id": "o1", "post_id": "d1", "session_post_id": "p1",
        "connection_ids": [CID, CID2], "preview": "A post about tea", "previews": [], "credits": 2,
        "expires_at": "2026-11-15T10:10:00+00:00", "pace_warnings": [], "next_allowed_at": None,
    }]
    assert "secret" not in repr(cards) and "secret" not in repr(state["_turn_actions"])
    assert state["_noop"] is True


async def test_the_click_publishes_with_no_model_and_spends_the_previous_offer(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", _no_model))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", _no_model))
    env["click"] = [_result("publish_now", "publishing", params={"task_ids": ["t1", "t2"], "offer_id": "o1"})]

    events, state = await drive(
        _seed(**{PUBLISH_OFFER_KEY: OFFER, TURN_INTENT_KEY: "publish_now", TURN_OFFER_ID_KEY: "o1"}),
        "Publish now",
    )

    assert env["confirm"] == [(OFFER, "o1")]  # the previous reply's offer, rotated aside
    assert reply(events) == "Publishing post 1 on X, Bluesky now — the status is below."
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["kind"] == "publish_status" and card["task_ids"] == ["t1", "t2"]
    assert card["offer_id"] == "o1"
    assert state[PUBLISH_OFFER_KEY] is None  # spent with this turn: a second click finds none
    assert state["_noop"] is True  # the click turn is unbilled


async def test_a_stale_click_is_refused_with_a_card(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", _no_model))
    env["click"] = [_result("publish_now", "publish_offer_spent", ok=False, post_id=None, session_post_id=None,
                            connection_ids=[])]

    events, state = await drive(
        _seed(**{TURN_INTENT_KEY: "publish_now", TURN_OFFER_ID_KEY: "o1"}), "Publish now",
    )

    assert env["confirm"] == [(None, "o1")]  # no offer on the previous reply
    assert reply(events) == "That Publish button has expired — ask me again to publish."
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["kind"] == "failure" and card["action"] == "publish_now" and card["code"] == "publish_offer_spent"


async def test_a_typed_yes_never_publishes_and_drops_the_offer(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub(
        "schedule_planner", {"operations": [], "error_code": "other"}))

    _events, state = await drive(_seed(**{PUBLISH_OFFER_KEY: OFFER}), "yes, publish it")

    assert env["confirm"] == []
    assert state[PUBLISH_OFFER_KEY] is None  # the card belongs to the reply that offered it


async def test_the_placing_button_builds_its_plan_in_code(monkeypatch, env):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", _no_model))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", _no_model))
    env["results"] = [_result("publish_now", "publish_offered", params={"offer_id": "o1", "credits": 2,
                                                                        OFFER_PARAM: OFFER})]

    _events, state = await drive(
        _seed(**{TURN_INTENT_KEY: "offer_publish", TURN_POST_IDS_KEY: ["p1"]}), "Publish now…",
    )

    [op] = env["plan"].operations
    assert (op.action, op.list, op.post_id) == ("publish_now", "board", "p1")
    assert state[PUBLISH_OFFER_KEY] == OFFER


@pytest.mark.parametrize("intent,action", [("queue_post", "schedule_next_slot"), ("save_post", "save_draft")])
def test_the_other_placing_buttons(intent, action):
    plan = schedule_mod.button_plan({TURN_INTENT_KEY: intent, TURN_POST_IDS_KEY: ["p1"]})
    assert plan == {"operations": [{"action": action, "list": "board", "post_id": "p1"}]}
    # A click naming no post plans nothing — never the planner's read of the label.
    assert schedule_mod.button_plan({TURN_INTENT_KEY: intent}) == {"operations": [], "error_code": "needs_post"}
    assert schedule_mod.button_plan({TURN_INTENT_KEY: "recreate", TURN_POST_IDS_KEY: ["p1"]}) is None
