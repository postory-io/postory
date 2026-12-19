"""A character or location sheet draws 16:9 over the image settings' shape; the words' shape still wins
(a 4:5 pick drew a character sheet as two short rows)."""

from unittest.mock import patch

from app.agents.graph.pipeline.create_place import planned_aspect
from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY

PICKED = "app.agents.graph.pipeline.image_offer_card.shape_picked"


def _turn(slug: str) -> dict:
    return {ACTIVE_SKILLS_KEY: [{"id": "s", "slug": slug, "kind": "image"}]}


def test_sheet_beats_picked_shape():
    with patch(PICKED, return_value=True):
        assert planned_aspect(_turn("create-character"), None) == "16:9"
        assert planned_aspect(_turn("create-location"), None) == "16:9"
        assert planned_aspect({}, "16:9") is None  # any other picture keeps the picked shape


def test_words_shape_beats_sheet():
    with patch(PICKED, return_value=True), \
            patch("app.agents.action_settings.action_image", return_value={"aspect": "9:16"}):
        assert planned_aspect(_turn("create-character"), None) is None


def test_unpicked_takes_plan():
    with patch(PICKED, return_value=False):
        assert planned_aspect(_turn("create-character"), "9:16") == "9:16"
