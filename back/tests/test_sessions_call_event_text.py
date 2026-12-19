"""A legacy assistant tool-call event's text never reaches the transcript.

The model wrote a preamble beside a function call ("I'll check that against
the EU route...") that the prompt forbade and that rendered above the call's
card. ``_parse_events_to_messages`` drops it for that legacy assistant only (its
old chats still render); the
answer after the tool response is its own event and stays.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.shared.event_authors import ASSISTANT_AGENT_NAME
from app.schemas.session import MessageType
from app.services.sessions.messages import _parse_events_to_messages

pytestmark = pytest.mark.unit

TS = 1_800_000_000.0


def _part(text=None, thought=False, function_call=None, function_response=None):
    return SimpleNamespace(
        text=text, thought=thought, function_call=function_call, function_response=function_response
    )


def _event(author, *parts):
    return SimpleNamespace(author=author, content=SimpleNamespace(parts=list(parts)), timestamp=TS)


def _call(name):
    return SimpleNamespace(name=name, id=f"call-{name}")


def _turn(author, tool):
    return [
        _event(author, _part("Let me save that for you."), _part(function_call=_call(tool))),
        _event("user", _part(function_response=SimpleNamespace(name=tool, id=f"call-{tool}", response={}))),
        _event(author, _part("Your draft is ready.")),
    ]


@pytest.mark.parametrize("tool", ["save_appeal_draft", "web_search"])
def test_the_assistants_call_event_text_is_dropped_and_its_answer_kept(tool):
    messages, _ = _parse_events_to_messages(_turn(ASSISTANT_AGENT_NAME, tool))

    assert [(m.type, m.content) for m in messages] == [
        (MessageType.tool_call, tool),
        (MessageType.agent, "Your draft is ready."),
    ]


def test_the_assistants_thought_beside_a_call_is_kept():
    messages, _ = _parse_events_to_messages(
        [_event(ASSISTANT_AGENT_NAME, _part("why", thought=True), _part(function_call=_call("web_search")))]
    )

    assert [m.type for m in messages] == [MessageType.thought, MessageType.tool_call]


def test_another_agents_call_event_keeps_its_text():
    messages, _ = _parse_events_to_messages(_turn("consultant", "web_search"))

    assert [(m.type, m.content) for m in messages] == [
        (MessageType.tool_call, "web_search"),
        (MessageType.agent, "Let me save that for you."),
        (MessageType.agent, "Your draft is ready."),
    ]
