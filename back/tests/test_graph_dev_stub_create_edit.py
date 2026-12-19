"""The dev stub's CREATE and EDIT forms through the real graph (Studio fix round 2, #5).

With ``settings.studio_stub_turn`` on, ``stub:`` + JSON naming CREATE or EDIT runs
that branch with the stub's plan in place of the router and the planner, and the
stub's ``writer`` output in place of every writer model call; the other networks'
versions get the canned writer (``services/sessions/stub_turn.py``). The real
harness (``tests/factories/graph_pipeline_harness.py``) drives the root workflow;
both model agents are replaced by stubs that fail the test if they run.
"""

from __future__ import annotations

import json

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import versions
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.services.images.models import DEFAULT_ASPECT, DEFAULT_MODEL, IMAGE_MODELS
from app.services.sessions import stub_turn
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture import)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    pending_posts,
    reply,
)
from tests.support.fakes.graph import DRAWN_LINE, FakeCtx, fake_image_draw
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

X1, TH = "x-1", "threads-1"


def _no_model(*_a, **_k):
    raise AssertionError("a model ran under the dev stub")


@pytest.fixture()
def stub_on(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", True)
    for factory, name in (("create_intent_router", "intent_router"), ("create_post_planner", "post_planner"),
                          ("create_edit_planner", "edit_planner")):
        monkeypatch.setattr(pw, factory, agent_stub(name, _no_model))


def _stub(intent: str, plan: dict, writer: dict | None) -> str:
    body = {"intent": intent, "plan": plan, **({"writer": writer} if writer is not None else {})}
    return "stub:" + json.dumps(body)


async def test_an_edit_stub_edits_the_board_post_and_re_adapts_its_versions(stub_on):
    post = make_post("p1", "The old text.", per_connection_settings={
        TH: {"target": True, "parts_override": ["Old Threads text."]},
    })
    state = graph_state(
        posts=[post], social_connection_id=X1, social_connection_platform="x",
        _social_connection_data={"verified_type": None}, social_connection_ids=[X1, TH],
        **{CONTEXTS_KEY: {TH: {"platform": "threads", "username": "th", "text_limit": 500,
                               "thread_state": "available"}}},
    )
    message = _stub("EDIT", {"operations": [{"post_id": 1, "op": "polish", "instruction": "Shorter"}]},
                    {"text": "The new text."})

    events, after = await drive(state, message)

    update = after["_pending_update:p1"]
    assert update["content"] == "The new text."
    threads = update["per_connection_settings"][TH]["parts_override"]
    assert threads and "The new text." in threads[0] and "written for Threads" in threads[0]
    assert after["_turn_intent"] == "EDIT"
    assert reply(events).startswith("Updated post 1.")


async def test_a_create_stub_draws_its_image_after_the_post(stub_on, monkeypatch):
    drawn = fake_image_draw(monkeypatch)
    message = _stub("CREATE", {"sub_mode": "FROM_TEXT", "brief": "A post", "count": 1, "count_explicit": True,
                               "count_quote": "one post", "media_request": "generate",
                               "image_prompt": "a red bike"}, {"text": "A new post about bikes."})

    events, after = await drive(graph_state(), message)

    posts = pending_posts(after)
    assert [p["post"] for p in posts] == ["A new post about bikes."]
    assert [{k: v for k, v in c.items() if k != "offer_id"} for c in drawn] == [{
        "kind": "image_offer", "session_post_id": posts[0]["id"], "prompt": "a red bike",
        "model": DEFAULT_MODEL, "price_credits": IMAGE_MODELS[DEFAULT_MODEL].price_credits,
        "aspect": DEFAULT_ASPECT, "resolution": IMAGE_MODELS[DEFAULT_MODEL].default_resolution, "references": [],
        "target": {"kind": "post", "session_post_id": posts[0]["id"]},
        "replace_media_id": None, "replace_place": None, "verbatim": False, "prompt_language": "English",
    }]
    assert not after.get(ACTION_CARDS_LOG_KEY)  # no offer card: it was drawn
    assert reply(events) == f"Wrote post 1.\n\n{DRAWN_LINE}"
    assert after["_turn_intent"] == "CREATE"


async def test_an_image_ask_for_a_board_post_is_an_unbilled_edit_that_draws_it(stub_on, monkeypatch):
    """"generate an image for this post" → the edit planner's image ask → drawn
    in the turn on the post named; no text op, no chat credits."""
    drawn = fake_image_draw(monkeypatch)
    state = graph_state(posts=[make_post("p1", "Tea at dawn."), make_post("p2", "A reading nook.")])
    message = _stub("EDIT", {"operations": [], "media_request": "generate", "referenced_position": 2,
                             "image_prompt": "A cozy reading nook by a window"}, {"text": "unused"})

    events, after = await drive(state, message)

    assert [(c["session_post_id"], c["prompt"], c["model"], c["price_credits"]) for c in drawn] == [
        ("p2", "A cozy reading nook by a window", DEFAULT_MODEL, IMAGE_MODELS[DEFAULT_MODEL].price_credits),
    ]
    assert after["_noop"] is True
    assert not after.get("_pending_update:p2")
    assert reply(events) == DRAWN_LINE


@pytest.mark.parametrize("message", [
    _stub("CREATE", {"brief": "x"}, None),  # a CREATE / EDIT stub carries its writer
    _stub("EDIT", {"operations": []}, None),
    _stub("MANAGE", {"operations": []}, {"text": "x"}),
    "stub: write a post",
])
def test_only_a_structured_create_or_edit_stub_is_read(stub_on, message):
    state = {"_turn_message": message, "posts": [make_post("p1")]}

    assert stub_turn.structured_stub(message) is None
    assert stub_turn.stub_writer_output(state) is None
    assert stub_turn.stub_edit_plan(state) is None


def test_an_edit_stub_names_a_post_by_its_board_position(stub_on):
    plan = {"operations": [{"post_id": -1, "op": "polish", "instruction": "a"},
                           {"post_id": 1, "op": "polish", "instruction": "b"},
                           {"post_id": "p2", "op": "polish", "instruction": "c"}]}
    state = {"_turn_message": _stub("EDIT", plan, {"text": "t"}), "posts": [make_post("p1"), make_post("p2")]}

    assert [op["post_id"] for op in stub_turn.stub_edit_plan(state)["operations"]] == ["p2", "p1", "p2"]


def test_with_the_flag_off_the_writer_seam_is_the_model(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)
    ctx = FakeCtx(state={"_turn_message": _stub("CREATE", {"brief": "x"}, {"text": "t"})})

    assert stub_turn.stub_writer_output(ctx.state) is None
    assert versions._model_writer(ctx, "sonnet") is not stub_turn._canned_writer


def test_with_the_flag_on_versions_take_the_canned_writer(stub_on):
    ctx = FakeCtx(state={"_turn_message": _stub("CREATE", {"brief": "x"}, {"text": "t"})})

    assert stub_turn.stub_writer_output(ctx.state) == WriterOutput(text="t")
    assert versions._model_writer(ctx, "sonnet") is stub_turn._canned_writer
