"""A chat from the Studio input (``studio_source="agent"``).

The start page is one agent input, no mode cards. Its chats get the consultant arm
(web, knowledge base, post history, the writer hand-off), the router reads their own
``MODE: AGENT`` line, and the consultant answers from the source the chat has read —
for assist chats too. Old idea / link / draft / assist chats keep their value
and behaviour.
"""

from types import SimpleNamespace
from typing import get_args

import pytest

from app.agents.graph.consultant import (
    AGENT_CHAT_RULE,
    CONSULTANT_STATIC_INSTRUCTION,
    consultant_instruction,
    create_consultant_agent,
)
from app.agents.shared import state_helpers as sh
from app.agents.tools.link_tools.extract import PARSED_META_KEY
from app.schemas.studio import StudioSource

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

VIDEO_NOTES = "In this video: 1. Graphify 2. Impeccable 3. Ralph loop."


def _ctx(**state):
    return SimpleNamespace(state={"surface": "posts", **state})


def _with_source(**state):
    return _ctx(
        _parsed_url="https://www.youtube.com/watch?v=abc123",
        _parsed_content=VIDEO_NOTES,
        **{PARSED_META_KEY: {"source_type": "youtube_video", "condensed": False}},
        **state,
    )


def test_agent_is_a_studio_source_with_the_consultant_and_research():
    assert "agent" in get_args(StudioSource)
    assert "agent" in sh.STUDIO_SOURCES
    state = {"studio_source": "agent"}
    assert sh.is_agent_source(state)
    assert sh.is_assist_source(state)
    assert sh.allows_research(state)
    for other in ("idea", "link", "draft", "assist", None):
        assert not sh.is_agent_source({"studio_source": other})


@pytest.mark.parametrize("source", ["agent", "assist", None])
def test_the_consultant_answers_from_the_chat_source(source):
    """For the consultant: asked about a video the chat read, it has the text."""
    turn = consultant_instruction(_with_source(studio_source=source))
    assert "## The chat's source" in turn
    assert "It WAS read in this chat: notes taken from watching a YouTube video (not its transcript)." in turn
    assert VIDEO_NOTES in turn


def test_no_source_section_without_a_read_source():
    assert "## The chat's source" not in consultant_instruction(_ctx(studio_source="agent"))


@pytest.mark.parametrize("source,has_rule", [
    ("agent", True), ("assist", False), (None, False), ("idea", False),
])
def test_only_studio_input_chats_get_the_post_material_rule(source, has_rule):
    """MODE: IDEA turned a question-shaped draft into posts; a Studio input
    chat has no IDEA mode, so the consultant hands such a draft to the writer."""
    turn = consultant_instruction(_ctx(studio_source=source))
    assert (AGENT_CHAT_RULE in turn) is has_rule
    assert ("`hand_off_to_writer`" in AGENT_CHAT_RULE)


def test_the_agent_chat_names_itself_the_postory_assistant():
    """A greeting in an agent chat said "the Postory Post assistant", the old card's
    name: the agent chat's own rule names it."""
    assert "you are the Postory assistant" in AGENT_CHAT_RULE
    assert AGENT_CHAT_RULE in consultant_instruction(_ctx(studio_source="agent"))


def test_the_static_prompt_stays_one_cached_prefix_for_every_chat():
    """The rule and the source are per turn: the system prompt is the same bytes for
    an agent chat with a source and an assist chat without one."""
    agent = create_consultant_agent(None)
    assert agent.static_instruction == CONSULTANT_STATIC_INSTRUCTION
    assert AGENT_CHAT_RULE not in CONSULTANT_STATIC_INSTRUCTION
    assert "## The chat's source" not in CONSULTANT_STATIC_INSTRUCTION
    assert VIDEO_NOTES not in CONSULTANT_STATIC_INSTRUCTION
