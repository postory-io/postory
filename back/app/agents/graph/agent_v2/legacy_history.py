"""A chat today's graph (``posts_wf``) wrote, as agent v2 reads it.

A card's chat (idea, link, draft) runs its first turn in ``posts_wf`` and every later one in v2
(``agent_runner.agent_v2_turn``); a Home chat from before v2 holds such turns too. Their state is a v2
chat's (the board, models, accounts, the read link in ``_parsed_content``, all in the per-turn block);
the turn's mode is bridged in ``state_helpers.get_studio_source``. What differs is the history:
``posts_wf`` left its plumbing in the chat unscoped — the router's and planners' JSON and its progress
chips — and ``chat_agent``, a chat-mode agent, is handed every unscoped event, each such one quoted as
"[intent_router] said: {...}" (v2's own chips are scoped, ``nodes.PROGRESS_SCOPE``; its writers too).

:func:`is_graph_plumbing` tells such an event from its author and its parts' kinds, never its words;
:func:`drop_graph_plumbing` takes the contents ADK built from them out of the request. Today's graph's
replies (``posts_wf``'s lines, ``studio_reply``, ``consultant``) stay: they are the conversation.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

logger = logging.getLogger(__name__)


def is_graph_plumbing(event: Any) -> bool:
    """An unscoped event no reader shows as a reply: a router's or planner's output
    (``event_authors.is_internal_graph_author``) or a progress chip alone."""
    from app.agents.graph.progress import parse_progress_marker
    from app.agents.shared.event_authors import is_internal_graph_author

    if getattr(event, "author", None) in (None, "user") or getattr(event, "isolation_scope", None):
        return False
    if is_internal_graph_author(event.author):
        return True
    texts = [p.text for p in (event.content.parts if event.content else None) or []
             if p.text and p.text.strip() and not p.thought]
    calls = [p for p in (event.content.parts if event.content else None) or []
             if p.function_call or p.function_response]
    return bool(texts) and not calls and all(parse_progress_marker(t) for t in texts)


def _key(content: types.Content) -> tuple:
    return tuple((p.text, bool(p.thought)) for p in content.parts or [])


def plumbing_contents(events: list, agent_name: str) -> set[tuple]:
    """The contents ADK builds for chat_agent from the plumbing among ``events`` (its own presenter)."""
    from google.adk.flows.llm_flows.context._fencing import _present_other_agent_message

    keys: set[tuple] = set()
    for event in events:
        if event.author == agent_name or not is_graph_plumbing(event):
            continue
        presented = _present_other_agent_message(event)
        if presented is not None and presented.content is not None:
            keys.add(_key(presented.content))
    return keys


def drop_graph_plumbing(callback_context: Any, llm_request: LlmRequest) -> Optional[LlmResponse]:
    """``before_model_callback``: the contents of today's graph's plumbing out of the request."""
    session = getattr(callback_context, "session", None) if callback_context is not None else None
    events = list(getattr(session, "events", None) or [])
    if not events or not llm_request.contents:
        return None
    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_NAME

    keys = plumbing_contents(events, CHAT_AGENT_NAME)
    if not keys:
        return None
    kept = [c for c in llm_request.contents if c.role != "user" or _key(c) not in keys]
    if len(kept) != len(llm_request.contents):
        logger.debug("[CHAT_AGENT] %d plumbing content(s) of today's graph dropped",
                     len(llm_request.contents) - len(kept))
        llm_request.contents = kept
    return None


#: How Postory's own lines (an executor's or today's graph's reply) reach chat_agent: one short tag in place of
#: ADK's ~409-character "another agent" preamble and fences around each (3.8k characters of preamble
#: around 2.5k of content in one chat). The static instruction says what these lines are.
POSTORY_TAG = "[Postory] "


def _said(text: str) -> Optional[str]:
    """The text inside ADK's own "[author] said:" fence (its framework's fixed form, ``_fencing``), else None."""
    from google.adk.flows.llm_flows.context._fencing import QUOTED_CONTENT_BEGIN, QUOTED_CONTENT_END

    head, sep, rest = text.partition(f" said:\n{QUOTED_CONTENT_BEGIN}\n")
    if not sep or not head.startswith("[") or not head.endswith("]") or "\n" in head:
        return None
    if not rest.endswith(f"\n{QUOTED_CONTENT_END}"):
        return None
    return rest[: -len(QUOTED_CONTENT_END) - 1]


def present_postory_lines(callback_context: Any, llm_request: LlmRequest) -> Optional[LlmResponse]:
    """``before_model_callback``: each relayed message whose every part is an "[author] said:" text becomes
    "[Postory] <text>" (:data:`POSTORY_TAG`); one that relays a tool call or result keeps ADK's form. After
    :func:`drop_graph_plumbing`, which finds plumbing by ADK's own presentation."""
    from google.adk.flows.llm_flows.context._fencing import OTHER_AGENT_CONTEXT_PREAMBLE

    changed = 0
    for content in llm_request.contents or []:
        parts = content.parts or []
        if content.role != "user" or len(parts) < 2 or parts[0].text != OTHER_AGENT_CONTEXT_PREAMBLE:
            continue
        said = [_said(p.text) if p.text and not p.thought else None for p in parts[1:]]
        if any(s is None for s in said):
            continue
        content.parts = [types.Part(text=POSTORY_TAG + s) for s in said]
        changed += 1
    if changed:
        logger.debug("[CHAT_AGENT] %d relayed message(s) shown as Postory's lines", changed)
    return None


__all__ = ["POSTORY_TAG", "drop_graph_plumbing", "is_graph_plumbing", "plumbing_contents", "present_postory_lines"]
