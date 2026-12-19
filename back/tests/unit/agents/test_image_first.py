"""An image asked with a save or a schedule is drawn first, then the post saved.

"Add an AI image of a calendar icon to this post, then save it as a draft" routed MANAGE,
saved, and said "Saved to drafts!" — the image silently dropped. The router's
``image_requested`` (its quote this turn's words) now sends the turn through the IMAGE
planner and draw with the picture held on the post, then on to the save or schedule,
whose reply leads with what came of the image. No model is called: the router's decision
and the image plan are given, the draw is stubbed.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph.pipeline import image_first, image_planner, post_media
from app.agents.graph.pipeline.image_planner import ImagePlan, image_offers_node, offer_cards
from app.agents.graph.routing import domain_entry_node, route_mapper
from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY
from app.services.chat_attachments import registry
from tests.support.fakes.graph import FakeCtx

ASK = "Add an AI image of a simple calendar icon on a blue background to this post, then save it as a draft."
QUOTE = "Add an AI image of a simple calendar icon on a blue background"


def _state(message: str = ASK, **extra) -> dict:
    return {
        "posts": [{"id": "a", "post": "Post a about tea."}],
        registry.REGISTRY_KEY: [], post_media.POST_MEDIA_KEY: {},
        "_turn_message": message, "_turn_tail": "", "studio_source": "agent", **extra,
    }


def _decision(intent="MANAGE", requested=True, quote=QUOTE) -> dict:
    return {"intent": intent, "reason": "save", "image_requested": requested, "image_quote": quote}


@pytest.mark.parametrize("intent", ["MANAGE", "SCHEDULE"])
def test_a_save_or_schedule_with_an_image_ask_goes_through_the_image_branch_first(intent):
    ctx = FakeCtx(_state())
    event = route_mapper(ctx, _decision(intent))
    assert event.actions.route == "IMAGE"
    assert image_first.then_branch(ctx.state) == intent
    assert ctx.state["_turn_intent"] == intent


@pytest.mark.parametrize("decision", [
    _decision(requested=False, quote=""),          # a plain save: no image, no extra model call
    _decision(quote="a picture of a cat"),         # a quote the message does not hold
    _decision(quote=""),                           # no quote at all
    _decision(intent="EDIT"),                      # only a save or a schedule comes after an image
])
def test_without_a_true_image_ask_the_branch_runs_as_before(decision):
    ctx = FakeCtx(_state())
    assert route_mapper(ctx, decision).actions.route == decision["intent"]
    assert image_first.then_branch(ctx.state) is None


def test_a_plain_image_ask_still_routes_image_with_nothing_after():
    ctx = FakeCtx(_state("generate an image for this post"))
    assert route_mapper(ctx, {"intent": "IMAGE"}).actions.route == "IMAGE"
    assert image_first.then_branch(ctx.state) is None


def test_every_turn_starts_with_no_image_first():
    state = _state(**{image_first.IMAGE_FIRST_KEY: "MANAGE", image_first.IMAGE_FIRST_TEXT_KEY: "old"})
    domain_entry_node(FakeCtx(state), None)
    assert state[image_first.IMAGE_FIRST_KEY] is None and state[image_first.IMAGE_FIRST_TEXT_KEY] is None


def test_the_picture_goes_on_the_post_even_when_the_chat_is_the_chosen_place():
    plan = ImagePlan.model_validate({"images": [{"prompt": "A calendar icon on blue", "target": "chat"}]})
    chat = {TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, "target": {"kind": "chat", "post_id": None}}}
    [held], _ = offer_cards(_state(**chat), plan)
    assert held["target"] == {"kind": "chat"}
    [on_post], _ = offer_cards(_state(**chat), plan, on_post=True)
    assert on_post["target"] == {"kind": "post", "session_post_id": "a"}


def _offers(state: dict, plan: dict, monkeypatch, drawn=("Here is your image — photo 1, added to post 1.",), patch_draw=True):
    async def draw(_state, cards):
        from google.adk.events import Event

        # draw's output: the cards as they ended (here each on its post) and the reply lines.
        yield Event(output=([{**card, "placed": {"session_post_id": "a"}} for card in cards], list(drawn)))

    async def localize(_state, text, *a, **k):
        return text

    if patch_draw:
        monkeypatch.setattr("app.agents.graph.pipeline.image_draw.draw", draw)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", localize)

    async def go():
        return [e async for e in image_offers_node(FakeCtx(state), plan)]

    return asyncio.run(go())


def test_the_image_is_drawn_then_the_turn_goes_on_to_the_save(monkeypatch):
    state = _state(**{image_first.IMAGE_FIRST_KEY: "MANAGE"})
    events = _offers(state, {"images": [{"prompt": "A calendar icon on blue", "place_named": True,
                                         "target": "selected"}]}, monkeypatch)
    assert events[-1].actions.route == "MANAGE" and events[-1].content is None
    assert state[image_first.IMAGE_FIRST_TEXT_KEY] == "Here is your image — photo 1, added to post 1."


def test_nothing_to_draw_neither_saves_nor_schedules_and_says_why(monkeypatch):
    # "Add an image and schedule it": no image, no schedule — the post is not scheduled bare.
    state = _state(**{image_first.IMAGE_FIRST_KEY: "SCHEDULE"})
    events = _offers(state, {"images": [], "error_code": "no_subject"}, monkeypatch)
    assert events[-1].actions.route == image_planner.IMAGE_DONE_ROUTE
    assert events[-1].content.parts[0].text == f'{image_planner._NO_IMAGE["no_subject"]} {image_planner.NOT_SAVED["SCHEDULE"]}'


def test_an_image_that_did_not_land_on_its_post_stops_the_save(monkeypatch):
    async def draw(_state, cards):
        from google.adk.events import Event

        yield Event(output=([{**card, "placed": None} for card in cards], ["The image couldn't be made."]))

    state = _state(**{image_first.IMAGE_FIRST_KEY: "MANAGE"})
    monkeypatch.setattr("app.agents.graph.pipeline.image_draw.draw", draw)
    events = [e for e in _offers(state, {"images": [{"prompt": "A calendar icon on blue", "place_named": True,
                                                     "target": "selected"}]}, monkeypatch, patch_draw=False)]
    assert events[-1].actions.route == image_planner.IMAGE_DONE_ROUTE
    assert events[-1].content.parts[0].text.endswith(image_planner.NOT_SAVED["MANAGE"])


def test_a_plain_image_turn_replies_and_ends(monkeypatch):
    state = _state()
    events = _offers(state, {"images": [{"prompt": "A calendar icon on blue"}]}, monkeypatch)
    assert events[-1].actions.route == image_planner.IMAGE_DONE_ROUTE
    assert events[-1].content.parts[0].text.startswith("Here is your image")
    assert state.get(image_first.IMAGE_FIRST_TEXT_KEY) is None


def test_the_save_reply_leads_with_the_image_never_a_bare_saved(monkeypatch):
    from app.agents.graph.manage_finalize import manage_finalize_node

    state = _state(**{image_first.IMAGE_FIRST_TEXT_KEY: "Here is your image — photo 1, added to post 1."})
    event = asyncio.run(manage_finalize_node(FakeCtx(state), {"done": 1, "failed": 0, "kind": "save_to_drafts"}))
    assert event.content.parts[0].text == "Here is your image — photo 1, added to post 1.\n\nSaved to drafts!"
    # A failed save keeps the image's line too.
    event = asyncio.run(manage_finalize_node(FakeCtx(state), {"done": 0, "failed": 0, "error": "Nothing to save."}))
    assert event.content.parts[0].text.startswith("Here is your image")


def test_the_schedule_reply_leads_with_the_image():
    from app.agents.graph.schedule_finalize import schedule_finalize_node

    state = _state(**{image_first.IMAGE_FIRST_TEXT_KEY: "Here is your image — photo 1, added to post 1."})
    event = asyncio.run(schedule_finalize_node(FakeCtx(state), {"question": "Which time?"}))
    assert event.content.parts[0].text.startswith("Here is your image — photo 1, added to post 1.\n\n")


def test_the_router_carries_the_image_ask_as_fields():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION
    from app.agents.graph.route_decision import RouteDecision

    assert {"image_requested", "image_quote"} <= set(RouteDecision.model_fields)
    rule = " ".join(_INTENT_ROUTER_INSTRUCTION.split())
    assert "set image_requested=true ONLY when the intent is MANAGE (a save to drafts) or SCHEDULE" in rule
    # The priority tiers keep the intent once; the field rule above says how it is set.
    assert "\"add an AI image to it, then save it as a draft\", \"fix the typo and save it to drafts\") stays MANAGE" in rule
    assert '"Add an image and schedule it for 9" and "make it shorter and schedule it for Fri 9" stay SCHEDULE' in rule


@pytest.mark.parametrize("intent", ["MANAGE", "SCHEDULE"])
def test_with_no_post_on_the_board_nothing_is_drawn_and_the_branch_runs_alone(intent):
    # The last turn asked a question instead of writing: an image drawn now would go only to
    # the chat, charged, beside "I couldn't find that post".
    ctx = FakeCtx(_state("add an image and schedule it for tomorrow 9:00", posts=[]))
    event = route_mapper(ctx, _decision(intent, quote="add an image"))
    assert event.actions.route == intent
    assert image_first.then_branch(ctx.state) is None


def test_with_no_post_to_point_to_the_image_is_not_drawn_and_the_reply_says_which(monkeypatch):
    two = [{"id": "a", "post": "Post a."}, {"id": "b", "post": "Post b."}]  # none selected, none just written
    plan = ImagePlan.model_validate({"images": [{"prompt": "A calendar icon on blue"}]})
    assert offer_cards(_state(posts=two), plan, on_post=True) == ([], [image_planner.NO_POST])
    state = _state(posts=two, **{image_first.IMAGE_FIRST_KEY: "MANAGE"})
    events = _offers(state, {"images": [{"prompt": "A calendar icon on blue"}]}, monkeypatch)
    assert events[-1].actions.route == image_planner.IMAGE_DONE_ROUTE
    assert events[-1].content.parts[0].text == f"{image_planner.NO_POST} {image_planner.NOT_SAVED['MANAGE']}"
