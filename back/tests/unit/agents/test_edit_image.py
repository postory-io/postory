"""An edit turn's image ask for a board post (``pipeline/edit_image``).

The planner plans no text op and sets ``media_request="generate"``; code picks the
post from ids and plan fields and queues what to draw for ``edit_draw``.
"""

from __future__ import annotations

from app.agents.graph.pipeline.edit_image import edit_image_offer, image_target, wants_image
from app.agents.graph.pipeline.last_created import LAST_CREATED_KEY
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.graph.pipeline.image_draw import DRAW_SLOT
from app.agents.shared.constants import TURN_DRAW_QUEUE_KEY


def _posts(*ids: str) -> list[dict]:
    return [{"id": pid, "post": f"Post {pid} text."} for pid in ids]


def _plan(**over) -> EditPlan:
    return EditPlan(**{"media_request": "generate", **over})


def test_an_image_ask_is_read_from_the_plans_fields_whatever_its_error():
    assert wants_image(_plan())
    assert wants_image(_plan(error="Not a text edit", error_code="not_text_edit"))
    assert not wants_image(EditPlan(error="x", error_code="not_text_edit"))
    assert not wants_image(_plan(operations=[EditOperation(post_id="a", op="polish", instruction="i")]))
    assert EditPlan(media_request="attach").media_request == "none"


def test_the_target_is_the_named_then_the_selected_then_the_only_then_the_last_written_post():
    state = {"posts": _posts("a", "b", "c"), "selected_post_id": "b"}
    assert image_target(state, _plan(referenced_position=3))["id"] == "c"
    assert image_target(state, _plan())["id"] == "b"
    assert image_target({"posts": _posts("a")}, _plan())["id"] == "a"
    assert image_target({"posts": _posts("a", "b"), LAST_CREATED_KEY: {"post_ids": ["b"]}}, _plan())["id"] == "b"
    assert image_target({"posts": _posts("a", "b"), LAST_CREATED_KEY: {"post_ids": ["a", "b"]}}, _plan()) is None


def test_with_no_post_meant_the_image_goes_in_the_chat():
    """No post named, none selected, several on the board (or none) — the image
    stays in the chat (the plan's rule), no "which post?" question."""
    state = {"posts": _posts("a", "b")}
    assert edit_image_offer(state, _plan(image_prompt="A lamp")) == DRAW_SLOT
    assert state[TURN_DRAW_QUEUE_KEY][0]["target"] == {"kind": "chat"}
    empty = {"posts": []}
    assert edit_image_offer(empty, _plan()) == "Describe the picture you want, and I'll make it."
    assert TURN_DRAW_QUEUE_KEY not in empty


def test_a_post_named_past_the_end_gets_no_card():
    state = {"posts": _posts("a", "b")}
    assert edit_image_offer(state, _plan(referenced_position=5)).startswith("There's no post 5")
    assert TURN_DRAW_QUEUE_KEY not in state


def test_the_planner_never_points_the_image_model_at_a_previous_image():
    """"refresh its image in the same style" planned "…in the same style as the previous
    image" — a picture the image model never sees. With the replaced image as base the prompt
    is the change only; with none, the style is written out."""
    from app.agents.graph.pipeline.edit_planner_prompt import _EDIT_PLANNER_INSTRUCTION

    rule = " ".join(_EDIT_PLANNER_INSTRUCTION.split())
    assert 'never says "in the same style as the previous image"' in rule
    assert "with the replaced image as base" in rule and "say only the change" in rule
    assert "with no base, write the style out" in rule
