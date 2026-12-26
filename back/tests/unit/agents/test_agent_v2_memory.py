"""Agent v2's conversation memory is bounded (agent_v2/memory.py): ADK's compaction summarizes the chat past
its token threshold, the summary is chat_agent's next contents (never a chat message), and a char backstop
trims the oldest turns when a summary failed. No model is called: the summarizer's LLM is a fake."""

from __future__ import annotations

import logging
from typing import AsyncGenerator

import pytest
from google.adk.apps.compaction import _run_compaction_for_token_threshold_config
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions, EventCompaction
from google.adk.flows.llm_flows.context._contents import _get_contents
from google.adk.models.base_llm import BaseLlm
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds
from app.agents.graph.agent_v2.memory import (
    COMPACTION_TOKENS, KEEP_EVENTS, MIN_FOLD_CHARS, compaction_config, foldable_chars, trim_oldest_turns,
)
from app.agents.graph.agent_v2.workflow import CHAT_AGENT_NAME, create_chat_agent
from app.agents.model_config import fast_model

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

SUMMARY = "Conversation language: English. The user wants three posts about cat adoption."


class FakeSummaryLlm(BaseLlm):
    model: str = "fake-summary"
    prompts: list = []

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        self.prompts.append(llm_request.contents[0].parts[0].text)
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=SUMMARY)]),
                          usage_metadata=types.GenerateContentResponseUsageMetadata(
                              prompt_token_count=900, candidates_token_count=40))


def _text(role: str, text: str) -> types.Content:
    return types.Content(role=role, parts=[types.Part(text=text)])


async def _chat(turns: int, prompt_tokens: int):
    service = InMemorySessionService()
    session = await service.create_session(app_name="postory", user_id="u1")
    ts = 1000.0
    for n in range(turns):
        ts += 1
        await service.append_event(session, Event(author="user", invocation_id=f"i{n}", timestamp=ts,
                                                  content=_text("user", f"turn {n}: " + "cats " * 200)))
        ts += 1
        await service.append_event(session, Event(
            author=CHAT_AGENT_NAME, invocation_id=f"i{n}", timestamp=ts, content=_text("model", f"reply {n}"),
            usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=prompt_tokens)))
    return service, session


def _config(threshold: int, keep: int, min_chars: int = 0):
    config = compaction_config(token_threshold=threshold, keep_events=keep, min_chars=min_chars)
    config.summarizer._llm = FakeSummaryLlm(prompts=[])
    return config


def test_the_v2_app_compacts_by_tokens_with_our_summarizer():
    config = compaction_config()
    assert config.summarizer._llm.model == fast_model().model      # the cheap one, whatever the chat runs on
    assert (config.token_threshold, config.event_retention_size) == (COMPACTION_TOKENS, KEEP_EVENTS) == (30_000, 20)
    assert config.compaction_interval is None and config.overlap_size is None      # no sliding window
    assert "{conversation_history}" in config.summarizer._prompt_template


@pytest.mark.asyncio
async def test_past_the_threshold_the_earlier_chat_becomes_one_summary_in_the_next_contents():
    service, session = await _chat(turns=12, prompt_tokens=2000)   # the last prompt chat_agent sent
    config = _config(threshold=1000, keep=4)
    agent = create_chat_agent()

    # Under the threshold: nothing.
    low = _config(threshold=10_000, keep=4)
    assert not await _run_compaction_for_token_threshold_config(
        config=low, session=session, session_service=service, agent=agent, agent_name=CHAT_AGENT_NAME)

    assert await _run_compaction_for_token_threshold_config(
        config=config, session=session, session_service=service, agent=agent, agent_name=CHAT_AGENT_NAME)
    summary_event = session.events[-1]
    assert summary_event.actions.compaction and summary_event.content is None      # no message of its own
    assert "turn 0:" in config.summarizer._llm.prompts[0]

    contents = _get_contents(None, session.events, CHAT_AGENT_NAME)
    texts = [p.text for c in contents for p in c.parts or [] if p.text]
    assert texts[0] == SUMMARY and contents[0].role == "model"                     # chat_agent's own memory
    assert not any(t.startswith("turn 0:") for t in texts)                         # the raw turns went
    assert any(t.startswith("turn 11:") for t in texts)                            # the last events stay

    # The request callbacks keep it: the summary is no tool round, and the backstop keeps the head.
    request = LlmRequest(contents=list(contents) + [_text("user", "what were we writing about?")])
    flatten_earlier_tool_rounds(None, request)
    trim_oldest_turns(None, request, limit=10)
    assert request.contents[0].parts[0].text == SUMMARY
    assert request.contents[-1].parts[0].text == "what were we writing about?"


@pytest.mark.asyncio
async def test_a_short_chat_past_the_threshold_is_not_summarized_and_a_long_one_is():
    """The prompt is past the threshold by its static part and a skill, not by the chat: the user never waits
    for a summary that saves nothing (one on almost every turn of a chat)."""
    agent = create_chat_agent()
    for turns, folded in ((14, False), (40, True)):                                 # ~1k characters a turn
        service, session = await _chat(turns=turns, prompt_tokens=33_000)
        config = _config(threshold=COMPACTION_TOKENS, keep=4, min_chars=MIN_FOLD_CHARS)
        assert await _run_compaction_for_token_threshold_config(
            config=config, session=session, session_service=service, agent=agent,
            agent_name=CHAT_AGENT_NAME) is folded
        assert bool(config.summarizer._llm.prompts) is folded                       # refused before the paid call


def test_what_a_later_request_drops_is_not_worth_a_summary():
    def result(name: str, response: dict) -> Event:
        return Event(author=CHAT_AGENT_NAME, invocation_id="i0", timestamp=1.0, content=types.Content(
            role="user", parts=[types.Part(function_response=types.FunctionResponse(id="c", name=name, response=response))]))

    thought = Event(author=CHAT_AGENT_NAME, invocation_id="i0", timestamp=1.0, content=types.Content(
        role="model", parts=[types.Part(text="t" * 9_000, thought=True), types.Part(text="ok")]))
    assert foldable_chars([result("use_skill", {"text": "s" * 40_000}), thought]) == 2
    assert foldable_chars([result("get_my_posts", {"posts": "p" * 5_000})]) > 5_000   # a read is replayed
    batch = Event(author=CHAT_AGENT_NAME, invocation_id="i0", timestamp=1.0, content=types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(id="c", name="apply_actions", args={"message": "b" * 5_000}))]))
    assert foldable_chars([batch, result("apply_actions", {"status": "ok"})]) > 5_000   # so is an accepted batch
    assert foldable_chars([batch, result("apply_actions", {"status": "error"})]) == 0


def test_the_summary_is_never_a_chat_message():
    from app.services.sessions.messages import events_to_messages

    compaction = Event(author="user", invocation_id="c1", timestamp=5.0, actions=EventActions(
        compaction=EventCompaction(start_timestamp=1.0, end_timestamp=4.0, compacted_content=_text("model", SUMMARY))))
    events = [Event(author="user", invocation_id="i0", timestamp=1.0, content=_text("user", "hi")),
              Event(author=CHAT_AGENT_NAME, invocation_id="i0", timestamp=2.0, content=_text("model", "hello")),
              compaction]
    messages, _ = events_to_messages(events)
    assert [m.content for m in messages] == ["hi", "hello"]


def test_the_backstop_drops_the_oldest_whole_turns_and_keeps_this_one():
    head = _text("model", SUMMARY)
    turns = []
    for n in range(5):
        turns += [_text("user", f"q{n} " + "x" * 1000), _text("model", f"a{n} " + "y" * 1000)]
    now = _text("user", "now")
    request = LlmRequest(contents=[head, *turns, now])

    trim_oldest_turns(None, request, limit=4_500)
    kept = [c.parts[0].text.split(" ")[0] for c in request.contents]
    assert kept[0] == SUMMARY.split(" ")[0] and kept[-1] == "now"
    assert kept[1:-1] == ["q3", "a3", "q4", "a4"]                                   # whole turns, newest kept

    small = LlmRequest(contents=[head, *turns[:2], now])
    trim_oldest_turns(None, small)
    assert len(small.contents) == 4                                                 # under the limit: untouched


async def test_the_summary_line_names_the_model_and_the_route_that_answered(monkeypatch, caplog):
    async def answer(self, llm_request, stream=False):
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text="Conversation language: English")]),
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=900, cached_content_token_count=600, candidates_token_count=40))

    monkeypatch.setattr(LiteLlm, "generate_content_async", answer)
    events = [Event(author="user", invocation_id="i1",
                    content=types.Content(role="user", parts=[types.Part(text="hi")]))]

    with caplog.at_level(logging.INFO, logger="app.agents.graph.agent_v2.memory"):
        assert await compaction_config(min_chars=0).summarizer.maybe_summarize_events(events=events)

    line = next(r.getMessage() for r in caplog.records if "agent=memory_summary" in r.getMessage())
    assert f"model={fast_model().model} route=openrouter/" in line and "cached=600" in line
