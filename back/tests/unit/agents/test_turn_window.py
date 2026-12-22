"""A message sent from the Create image / Create video window says so to the agent, whatever its words (AGENT audit
12-22, notes pasted over the box's "Make an image: " came back as a post)."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.prompt import window_line
from app.agents.shared.constants import TURN_WINDOW_KEY
from app.schemas.session import SendMessageRequest
from app.services.sessions.chat import _window


@pytest.mark.parametrize("fields,window", [
    ({"image_defaults": {"asked": True}}, "image"),
    ({"video_defaults": {"asked": True}}, "video"),
    ({"image_defaults": {"model": "m"}, "video_defaults": {"model": "m"}}, None),  # every message carries its settings
    ({}, None),
])
def test_the_window_a_message_came_from(fields, window):
    assert _window(SendMessageRequest(message="PLI AND INDUSTRIAL POLICY", **fields)) == window


def test_the_agent_is_told_the_window():
    assert "Create image window" in window_line({TURN_WINDOW_KEY: "image"})
    assert "Create video window" in window_line({TURN_WINDOW_KEY: "video"})
    assert window_line({TURN_WINDOW_KEY: None}) == window_line({}) == ""
