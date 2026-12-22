"""A chat video needs a model the user chose: the pill's, one the words name, or a
remade AI video's own; an uploaded clip remade has none (it crashed with KeyError 'model')."""
from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.video_adapters import _model_chosen
from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

pytestmark = pytest.mark.unit


def _action(**over) -> VideoAction:
    return VideoAction(kind="video", quote="", prompt="", **over)


def test_no_model_anywhere_is_refused():
    assert not _model_chosen({}, _action())


def test_the_pill_or_the_words_choose_it():
    assert _model_chosen({TURN_VIDEO_DEFAULTS_KEY: {"model": "grok-imagine-lite"}}, _action())
    assert _model_chosen({}, _action(model="grok-imagine-lite"))


def test_a_remade_ai_video_keeps_its_model_an_uploaded_one_has_none():
    assert _model_chosen({}, _action(from_video=2), {"model": "seedance-2.6"})
    # An uploaded clip's inputs carry no model: without the pill's it is refused, never a default model's run.
    assert not _model_chosen({}, _action(from_video=2), {"start": None, "reference_videos": []})
    assert _model_chosen({TURN_VIDEO_DEFAULTS_KEY: {"model": "seedance-2.6"}}, _action(from_video=2), {})
