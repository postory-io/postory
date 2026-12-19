"""The create planner's conditional sections go only with their input — an Asked
request, the last turn's posts, a selected post, the chat's photos, an Assistant brief — so an
ordinary first create sends ~5.6k characters less on each of its planner calls."""

from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import planner_prompt as pp
from app.agents.graph.pipeline.last_created import LAST_CREATED_KEY
from app.agents.graph.pipeline.source_request import SOURCE_RETRY_KEY
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

pytestmark = pytest.mark.unit

SECTIONS = (pp.ASKED_SECTION, pp.LAST_TURN_SECTION, pp.SELECTED_ADD_SECTION, pp.PHOTOS_SECTION,
            pp.BRIEF_SECTION, pp.SELECTED_SCOPING_SECTION)


def _instruction(state: dict) -> str:
    return pp.planner_instruction(SimpleNamespace(state=state))


def test_each_section_is_a_whole_heading_section():
    for section in SECTIONS:
        assert section.startswith(("## ", "CRITICAL")) and pp._PLANNER_INSTRUCTION.count(section) == 1
    assert pp.PHOTOS_SECTION.startswith("## photos\n")


def test_an_empty_input_leaves_every_conditional_section_out():
    text = _instruction({})
    assert not any(section.strip() in text for section in SECTIONS)
    assert "## media_request" in text and "## placement" in text and "## output_language" in text
    assert len(text) < len(pp._PLANNER_INSTRUCTION) - 5_000


def test_a_section_goes_with_its_input(monkeypatch):
    monkeypatch.setattr("app.agents.graph.pipeline.photo_notes.live_entries", lambda state: [{"n": 1}])
    state = {
        ASKED_REQUEST_KEY: "Write an X post about our candle",
        LAST_CREATED_KEY: {"request": "r", "post_ids": ["p1"], "count": 1},
        "posts": [{"id": "p1", "post": "x"}],
        "selected_post_id": "p1",
        HANDOFF_BRIEF_KEY: "a brief",
    }
    assert _instruction(state) == pp._PLANNER_INSTRUCTION.rstrip()


def test_a_retried_source_request_shows_no_selected_post_so_its_sections_go():
    text = _instruction({"selected_post_id": "p1", SOURCE_RETRY_KEY: True})
    assert pp.SELECTED_ADD_SECTION.strip() not in text and pp.SELECTED_SCOPING_SECTION.strip() not in text
