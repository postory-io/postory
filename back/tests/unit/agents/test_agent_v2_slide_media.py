"""Chat v2's create says how a carousel's slides are made; text slides never start a paid draw.

"a text-only carousel … no images" drew four images and charged 24 credits: the action had no slide
media, so the plan took the planner's default.
"""

import pytest

from app.agents.graph.agent_v2.actions import Batch, CreateAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline import carousel
from app.agents.graph.pipeline.create_place import PLAN_ACTIONS_KEY
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.summaries import NO_PRIOR_CONVERSATION

pytestmark = pytest.mark.unit

ASK = "Create a text-only carousel for LinkedIn, four slides, no images and no slide numbers."
SLIDES = {"slides": 4, "slides_quote": "carousel for LinkedIn, four slides"}


def _state(message=ASK, **extra) -> dict:
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "language": [], "_turn_message": message,
            carousel.SENT_MESSAGE_KEY: message, "_turn_tail": NO_PRIOR_CONVERSATION,
            "social_connection_platform": "linkedin", **extra}


def _action(**fields) -> CreateAction:
    return CreateAction.model_validate({"kind": "create", "brief": "four topics", **SLIDES, **fields})


def _norm(state, action):
    return normalize_plan(state, PostPlan.model_validate(post_plan(state, action)))


@pytest.mark.parametrize("media,mode", [("text", "text"), ("draw", "draw"), (None, "draw")])
def test_the_choice_reaches_the_plan_and_text_draws_nothing(media, mode):
    state, action = _state(), _action(**({"slide_media": media} if media else {}))
    assert check_batch(state, [action], []) == []
    norm = _norm(state, action)
    assert (norm.slide_mode, norm.plan.slides) == (mode, 4)
    carousel.stage(state, "p1", norm, None, [{"headline": "h"}] if mode == "draw" else None)
    assert (carousel.staged(state, "p1")["mode"] == "draw") is (mode == "draw")
    assert ("p1" in carousel.deck_ids(state)) is (mode == "draw")


def test_text_slides_consume_an_image_ask_beside_them():
    state = _state()
    state[PLAN_ACTIONS_KEY] = {"media_request": "generate", "image_prompts": ["a", "b"], "image_each_post": True}
    assert _norm(state, _action(slide_media="text")).slide_mode == "text"
    assert state[PLAN_ACTIONS_KEY]["media_request"] == "none" and state[PLAN_ACTIONS_KEY]["image_prompts"] == []


def test_photos_are_the_slides(monkeypatch):
    monkeypatch.setattr(carousel, "carousel_photos", lambda state, plan: (list(plan.photos), ""))
    norm = _norm(_state(), _action(slide_media="photos", photos=[1, 2, 3, 4]))
    assert (norm.slide_mode, norm.slide_photos) == ("photos", [1, 2, 3, 4])


def test_the_text_brief_lets_the_user_have_no_numbers():
    section = carousel.brief_section(_norm(_state(), _action(slide_media="text")))
    assert "no marker at all" in section and "drawn" not in section


def test_the_choice_survives_the_stored_batch():
    """The batch is stored as dicts and read back when it runs, a resumed run too."""
    first = Batch.model_validate({"actions": [_action(slide_media="text").model_dump()]}).actions
    raw = [a.model_dump() for a in first]
    [action] = Batch.model_validate({"actions": raw}).actions
    assert action.slide_media == "text"


def test_a_redo_of_a_text_carousel_keeps_its_slides_and_the_recreate_button_draws_none():
    from app.agents.graph.pipeline.carousel import sent_this_turn
    from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
    from app.agents.shared.turn_quotes import AGENT_READ

    state = _state("Recreate all posts", posts=[{"id": "p1", "post": "One"}])
    assert check_batch(state, [_action(slide_media="text", replaces=["1"])], []) == []
    assert _norm(state, _action(slide_media="text")).slide_mode == "text"
    assert sent_this_turn(state, AGENT_READ)
    assert not sent_this_turn({**state, TURN_INTENT_KEY: RECREATE_INTENT}, AGENT_READ)  # its click asked no paid slides
