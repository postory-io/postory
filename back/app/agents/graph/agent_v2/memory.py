"""Agent v2's conversation memory, bounded (~40k chars of conversation).

``chat_agent`` is a chat-mode agent: ADK hands it the whole session as its contents, and every turn
and every read's data note grows it — a long chat got slower and dearer each turn until the context
limit. Two bounds:

1. ADK's own token-based compaction (``EventsCompactionConfig`` on the v2 Runner's ``App``): before
   each model call (SingleFlow's ``CompactionRequestProcessor``) ADK reads the last prompt token count
   chat_agent's own call reported; past ``COMPACTION_TOKENS`` it folds every event but the last
   ``KEEP_EVENTS``, when they carry ``MIN_FOLD_CHARS``, into one summary event (``actions.compaction``, no
   content of its own: never a chat message), which the contents builder puts back in their place as
   chat_agent's own earlier turn.
   The summarizer is explicit (our root is a Workflow, which ADK cannot take one from): the system's
   cheap model (``fast_model``) at low effort, whatever model the chat runs on, its
   call and the route that answered it logged ``[LLM_USAGE] agent=memory_summary`` like every internal
   call. The board, posts and settings are NOT memory: the per-turn instruction renders them fresh each
   turn, so the summary keeps the conversation only.
2. A hard backstop, ``trim_oldest_turns`` (a ``before_model_callback``): a failed or lagging summary
   leaves ADK on the full history (it logs a warning and goes on), so past ``MAX_HISTORY_CHARS`` the
   request's oldest whole earlier turns go; this turn and the summary at the top stay.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any, Optional

from google.adk.apps.app import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.events.event import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app.agents.gemini_direct import FALLBACK_METADATA_KEY
from app.agents.graph.agent_v2.history import accepted_rounds, current_turn_start, without_tool_rounds
from app.agents.retrying_llm import LATENCY_METADATA_KEY, ROUTE_METADATA_KEY, RetryingLiteLlm

logger = logging.getLogger(__name__)

#: chat_agent's last prompt past this many tokens: the earlier conversation is summarized, when it is worth it
#: (``MIN_FOLD_CHARS``). Most of a prompt is no conversation and no summary shrinks it: an empty chat is 20k+
#: (static prefix, tools, the turn's block) and a skill read adds about 10k.
COMPACTION_TOKENS = 30_000
#: What the events to fold must put in a request, in characters (about 6k tokens of English, more of Ukrainian):
#: less, and the summary saves next to nothing while the user waits for it. Without this a chat past the threshold
#: would be summarized on almost every turn, seconds each, the prompt no smaller.
MIN_FOLD_CHARS = 24_000
#: Raw events kept after the summary (about the last few turns, their tool rounds included).
KEEP_EVENTS = 20
#: The backstop: earlier turns past this many characters in one request go, oldest first.
MAX_HISTORY_CHARS = 200_000
#: The summarizer's name in the usage log.
SUMMARIZER_NAME = "memory_summary"

SUMMARY_PROMPT = """You keep the memory of a chat between a user and Postory's assistant, which writes,
edits and schedules social media posts for them. Below is the earlier part of the chat; it may start
with an earlier summary of this memory. Write the new memory that replaces it all.

Write it in the language the user writes in, and say that language on the first line
("Conversation language: ..."). Keep, briefly and exactly:
- what the user asked for, decided and settled, in order (topics, angles, networks and accounts,
  tone, length, timing), and what they turned down;
- their preferences and corrections, in their own words where short;
- the posts named in the chat (their number on the board or their ref, and what each is about) and
  what was done to them;
- facts the assistant read for them (numbers, dates, slots) that the chat still leans on;
- every question or task still open, and what the assistant promised.

Do not restate the current text of posts, the board or the user's settings: they are shown fresh
every turn. No greeting, no advice, no new ideas: only what happened.

{conversation_history}"""


#: The summarizer call's last response stamp (``RetryingLiteLlm``'s ``custom_metadata``): ADK's summary event
#: does not carry it, so ``_RouteNotingLlm`` keeps it here for the usage line.
_SUMMARY_META: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("summary_meta", default=None)


class _RouteNotingLlm(RetryingLiteLlm):
    """The summarizer's model, each response's route stamp noted for ``_LoggedSummarizer``'s line."""

    async def generate_content_async(self, llm_request, stream: bool = False):
        async for response in super().generate_content_async(llm_request, stream):
            _SUMMARY_META.set(dict(response.custom_metadata or {}))
            yield response


class _LoggedSummarizer(LlmEventSummarizer):
    """ADK's summarizer, called only for a conversation worth folding (``MIN_FOLD_CHARS``), its call logged as
    every internal model call is (``log_model_usage``'s line)."""

    def __init__(self, llm: BaseLlm, prompt_template: str, min_chars: int) -> None:
        super().__init__(llm=llm, prompt_template=prompt_template)
        self._min_chars = min_chars

    async def maybe_summarize_events(self, *, events: list[Event]) -> Optional[Event]:
        if foldable_chars(events) < self._min_chars:
            return None  # ADK goes on with the full history; nothing is kept of the refusal
        _SUMMARY_META.set(None)
        event = await super().maybe_summarize_events(events=events)
        usage = getattr(event, "usage_metadata", None) if event is not None else None
        meta = _SUMMARY_META.get() or {}
        logger.info(
            "[LLM_USAGE] agent=%s model=%s route=%s fallback=%s latency_ms=%s events=%d prompt=%s cached=%s "
            "completion=%s reasoning=%s summarized=%s",
            SUMMARIZER_NAME, self._llm.model, meta.get(ROUTE_METADATA_KEY), meta.get(FALLBACK_METADATA_KEY) or "-",
            meta.get(LATENCY_METADATA_KEY), len(events), getattr(usage, "prompt_token_count", None) or 0,
            getattr(usage, "cached_content_token_count", None) or 0, getattr(usage, "candidates_token_count", None) or 0,
            getattr(usage, "thoughts_token_count", None) or 0, event is not None,
        )
        return event


def compaction_config(token_threshold: int = COMPACTION_TOKENS, keep_events: int = KEEP_EVENTS,
                      min_chars: int = MIN_FOLD_CHARS) -> EventsCompactionConfig:
    """The v2 App's compaction: token-based only (no sliding window), our summarizer."""
    from app.agents.model_config import fast_model

    return EventsCompactionConfig(
        token_threshold=token_threshold,
        event_retention_size=keep_events,
        summarizer=_LoggedSummarizer(llm=fast_model(effort="low", cls=_RouteNotingLlm), prompt_template=SUMMARY_PROMPT,
                                     min_chars=min_chars),
    )


def _chars(content: types.Content) -> int:
    total = 0
    for part in content.parts or []:
        if part.text:
            total += len(part.text)
        if part.function_call is not None:
            total += len(str(part.function_call.args or {})) + len(part.function_call.name or "")
        if part.function_response is not None:
            total += len(str(part.function_response.response or {}))
    return total


def foldable_chars(events: list[Event]) -> int:
    """What ``events`` put in a later turn's request, in characters: their messages and reads as
    ``history.flatten_earlier_tool_rounds`` leaves them (an earlier skill's text is gone already, an accepted batch
    stays), no thoughts."""
    total = 0
    contents = [event.content for event in events if event.content]
    accepted = accepted_rounds(contents)
    for index, original in enumerate(contents):
        if index in accepted:
            total += _chars(types.Content(role=original.role, parts=[p for p in original.parts or [] if not p.thought]))
            continue
        content = without_tool_rounds(original)
        if content is not None:
            total += sum(len(part.text) for part in content.parts or [] if part.text and not part.thought)
    return total


def _turn_starts(contents: list[types.Content]) -> list[int]:
    """Where each earlier turn starts: a user content that is no tool result."""
    return [i for i, c in enumerate(contents)
            if c.role == "user" and not any(p.function_response for p in c.parts or [])]


def trim_oldest_turns(callback_context: Any, llm_request: LlmRequest,
                      limit: int = MAX_HISTORY_CHARS) -> Optional[LlmResponse]:
    """``before_model_callback``: past ``limit`` characters, the oldest whole earlier turns leave the
    request (module docstring, 2). What comes before the first turn (the summary) and this turn stay."""
    contents = llm_request.contents or []
    start = current_turn_start(contents)
    earlier = contents[:start]
    total = sum(_chars(c) for c in earlier)
    if total <= limit:
        return None
    starts = _turn_starts(earlier)
    if not starts:
        return None
    head = earlier[:starts[0]]
    turns = [earlier[a:b] for a, b in zip(starts, starts[1:] + [start])]
    sizes = [sum(_chars(c) for c in turn) for turn in turns]
    budget = limit - sum(_chars(c) for c in head)
    dropped = 0
    while dropped < len(turns) and sum(sizes[dropped:]) > budget:
        dropped += 1
    if dropped:
        llm_request.contents = head + [c for turn in turns[dropped:] for c in turn] + contents[start:]
        logger.warning("[CHAT_AGENT] memory backstop: %d oldest turn(s) left the request (%d chars, limit %d)",
                       dropped, total, limit)
    return None


__all__ = [
    "COMPACTION_TOKENS", "KEEP_EVENTS", "MAX_HISTORY_CHARS", "MIN_FOLD_CHARS", "SUMMARY_PROMPT", "compaction_config",
    "foldable_chars", "trim_oldest_turns",
]
