"""A message that changes a board post AND asks for a new post ("make post 1
shorter and write one about composting") runs the edit first, then CREATE — it ran CREATE
alone, the edit dropped and the change written as one more new post. Single-intent turns
route as before."""

import pytest

from app.agents.graph.pipeline import edit_first
from app.agents.graph.pipeline.image_first import IMAGE_FIRST_TEXT_KEY
from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY
from app.agents.graph.routing import route_mapper
from tests.support.fakes.graph import FakeCtx

POSTS = [{"id": "p1", "post": "A long post about spring seedlings."}, {"id": "p2", "post": "Tea at 80C."}]


def _ctx(message: str) -> FakeCtx:
    return FakeCtx({"_turn_message": message, "posts": [dict(p) for p in POSTS], "mode": {"slug": "auto"}})


def _route(message: str, decision: dict):
    ctx = _ctx(message)
    event = route_mapper(ctx, decision)
    return event.actions.route, ctx.state


@pytest.mark.parametrize("message,edit,create", [
    ("Make post 1 even shorter, and also write one new post about composting kitchen scraps",
     "Make post 1 even shorter", "write one new post about composting kitchen scraps"),
    ("write a post about composting and make post 1 shorter", "make post 1 shorter", "write a post about composting"),
])
def test_an_edit_with_a_new_post_runs_the_edit_then_create(message, edit, create):
    # The router's stray regenerate id for the edited post never replaces it.
    route, state = _route(message, {"intent": "CREATE", "edit_requested": True, "edit_quote": edit,
                                    "create_quote": create, "regenerate_post_ids": ["p1"]})
    assert route == "EDIT"
    assert edit_first.then_branch(state) == "CREATE"
    assert state["_turn_intent"] == "CREATE"
    assert not state.get(REGENERATE_IDS_KEY)
    assert state[edit_first.MIXED_QUOTES_KEY] == {"edit": edit, "create": create}
    assert create in edit_first.create_planner_line(state)
    assert edit in edit_first.edit_planner_line(state) and create in edit_first.edit_planner_line(state)


def test_an_edit_the_router_named_with_a_new_post_goes_on_to_create():
    message = "Make post 2 shorter. Then write a new post about worm bins."
    route, state = _route(message, {"intent": "EDIT", "create_quote": "write a new post about worm bins"})
    assert route == "EDIT"
    assert edit_first.then_branch(state) == "CREATE"
    assert state["_turn_intent"] == "CREATE"


@pytest.mark.parametrize("message,decision,route", [
    ("make post 1 shorter", {"intent": "EDIT"}, "EDIT"),
    ("write a post about composting", {"intent": "CREATE"}, "CREATE"),
    # An edit flag with no new-post ask, or a quote that is not this turn's words: the router's intent stands.
    ("make post 1 shorter", {"intent": "CREATE", "edit_requested": True, "edit_quote": "make post 1 shorter"}, "CREATE"),
    ("make post 1 shorter", {"intent": "EDIT", "create_quote": "write one about tomatoes"}, "EDIT"),
    ("redo post 1", {"intent": "CREATE", "regenerate_post_ids": ["p1"]}, "CREATE"),
])
def test_single_intent_turns_route_as_before(message, decision, route):
    got, state = _route(message, decision)
    assert got == route
    assert edit_first.then_branch(state) is None
    assert edit_first.create_planner_line(state) == "" and edit_first.edit_planner_line(state) == ""


@pytest.mark.asyncio
async def test_a_failed_edit_still_hands_on_to_create_and_leads_its_reply():
    state = _ctx("make post 9 shorter and write one about tea").state
    state.update({edit_first.EDIT_FIRST_KEY: "CREATE", "_noop": True})
    assert await edit_first.hand_on(state, "I couldn't find post 9.", False) == "CREATE"
    assert state["_noop"] is False  # the new post bills as any create
    assert edit_first.create_reply(state, "Wrote post 3.") == "I couldn't find post 9.\n\nWrote post 3."
    assert not state.get(IMAGE_FIRST_TEXT_KEY)


@pytest.mark.asyncio
async def test_a_failed_edit_before_a_schedule_still_holds_the_schedule():
    state = _ctx("make it shorter and schedule it").state
    state[edit_first.EDIT_FIRST_KEY] = "SCHEDULE"
    assert await edit_first.hand_on(state, "Failed.", False) is None


def test_the_new_posts_writer_reads_only_the_new_post_ask():
    from google.genai import types

    message = "Change post 1 so it starts with 'Hot tip:' and add another post about mulching"
    route, state = _route(message, {"intent": "CREATE", "edit_requested": True,
                                    "edit_quote": "Change post 1 so it starts with 'Hot tip:'",
                                    "create_quote": "add another post about mulching"})
    turn = types.Content(role="user", parts=[types.Part(text=message)])
    assert edit_first.writer_turn(state, turn).parts[0].text == "add another post about mulching"
    edit_first.start_turn(state)
    assert edit_first.writer_turn(state, turn) is turn
