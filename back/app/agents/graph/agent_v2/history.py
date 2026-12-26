"""Earlier turns' tool rounds out of their native form in chat_agent's request.

ADK's chat mode replays every earlier turn's function calls and results natively. Gemini 4
Hydrogen, the model until 2026-12-22, on OpenRouter (its fallback route; the
direct Gemini route keeps the signatures)
answers such a request with nothing far too often: the calls come back without the
thought signatures Gemini issued with them (ADK's LiteLLM route drops them), and the route ends
the call ``MALFORMED_RESPONSE`` — STOP, no parts, no usage after 15-19 s; twice in a row the turn
fails (``model.AnsweringLlm``). Live 11-28: 3 of 8 turns after a turn with a tool
call failed so. One such request replayed raw: as sent 3 of 8 answered; its earlier calls and
results as text 6 of 6, removed 5 of 5; a closing reply after each round 1 of 5.

So before each call, an EARLIER turn's tool rounds leave the native form, while this turn's own
rounds stay native, as the tool loop needs them. Never in a form the agent can copy as its answer:
the first take wrote each call as "[I called apply_actions with {...}]" in its own turns, and after
16 turns of such lines Hydrogen answered 4 of 27 requests with that line as text, no call made (
E1 walk). So an earlier call leaves the agent's turn; a read's result stays, as a data note
on the user's side (its memory of a read: refs, dates, numbers; a ``read_link`` page's text and the help sheet
not again: the tool gives them back, ``STUBBED_FIELDS``); a refused ``apply_actions`` round goes, and so does a
``use_skill`` one: a skill holds for its own turn. Read from the parts' kinds
and the turn's last user message, never their words.

The one round that stays native is an ACCEPTED ``apply_actions`` (:func:`accepted_rounds`). Its ``message`` ("I'm
drawing a new picture…") is in the chat as Postory's line; with the call gone the agent saw only turns answered by
such a sentence, and answered so itself, nothing drawn (Gemini Helium). That request replayed:
no call in 9 of 32 answers without the earlier calls, in 0 of 32 with them; a prompt rule against it did not help
(1 of 8).

An earlier turn may have run on another model (the user switches it mid-chat), and a thinking block or a thought
signature is good for the model that made it alone: another provider refuses the request (a 400). So no earlier turn
keeps either, whoever wrote it (:func:`without_thoughts`); this turn's own rounds do, one model on any of its routes.
The direct Gemini route signs an unsigned call itself (``gemini_direct.sign_unsigned_calls``).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

logger = logging.getLogger(__name__)


#: The opening of an earlier read's result as the agent sees it (:func:`_data_note`).
DATA_NOTE = "(Postory data from an earlier turn, not a message:"
#: Openings an answer copied from the history starts with: this module's own fixed text, its first
#: take's too (``model.copies_history``).
HISTORY_OPENINGS = (DATA_NOTE, "[I called ", "[Result of ", "[Postory]")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


#: An earlier ``read_link``'s page text is not replayed: the per-turn block names the chat's source, and
#: ``read_link`` of that link gives its text again from the store.
READ_TEXT_NOTE = "(not repeated: read_link gives it again)"
#: Bulky read results not replayed in later turns, each by its field: the tool gives it again for free (
#: ``get_postory_help``'s ~13k-character fact sheet rode every later call).
STUBBED_FIELDS = {"read_link": "text", "get_postory_help": "facts"}


def _data_note(result: types.FunctionResponse) -> types.Part:
    response = result.response or {}
    field = STUBBED_FIELDS.get(result.name or "")
    if field and isinstance(response, dict) and response.get(field):
        response = {**response, field: f"(not repeated: {result.name} gives it again)"}
    return types.Part(text=f"{DATA_NOTE} {result.name} returned {_json(response)})")


def without_tool_rounds(content: types.Content) -> Optional[types.Content]:
    """``content`` with no tool call or result in it (module docstring), None when nothing is left."""
    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME
    from app.agents.graph.agent_v2.tools import use_skill

    parts: list[types.Part] = []
    for part in content.parts or []:
        if part.function_call is not None:
            continue
        if part.function_response is not None:
            if part.function_response.name not in (TOOL_NAME, use_skill.__name__):
                parts.append(_data_note(part.function_response))
            continue
        parts.append(part)
    if not any(p.text and p.text.strip() and not p.thought for p in parts):
        return None
    role = "user" if any(p.function_response for p in content.parts or []) else content.role
    return types.Content(role=role, parts=parts)


def without_thoughts(content: types.Content) -> Optional[types.Content]:
    """``content`` with no thinking and no thought signature (module docstring), None when nothing is left; the
    session's own objects are never changed."""
    parts = content.parts or []
    if not any(p.thought or p.thought_signature for p in parts):
        return content
    kept = [p.model_copy(update={"thought_signature": None}) if p.thought_signature else p
            for p in parts if not p.thought]
    return content.model_copy(update={"parts": kept}) if kept else None


def accepted_rounds(contents: list[types.Content]) -> set[int]:
    """The indexes of each accepted ``apply_actions`` round, its call and its result (module docstring)."""
    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME

    kept: set[int] = set()
    for index in range(len(contents) - 1):
        calls = [p.function_call for p in contents[index].parts or [] if p.function_call]
        results = [p.function_response for p in contents[index + 1].parts or [] if p.function_response]
        if (len(calls) == len(results) == 1 and calls[0].name == results[0].name == TOOL_NAME
                and (results[0].response or {}).get("status") == "ok"):
            kept |= {index, index + 1}
    return kept


def current_turn_start(contents: list[types.Content]) -> int:
    """The index of this turn's user message: the last user content that is no tool result."""
    for index in range(len(contents) - 1, -1, -1):
        content = contents[index]
        if content.role == "user" and not any(p.function_response for p in content.parts or []):
            return index
    return 0


def flatten_earlier_tool_rounds(callback_context: Any, llm_request: LlmRequest) -> Optional[LlmResponse]:
    """``before_model_callback``: earlier turns' tool rounds out of their native form, but the accepted
    ``apply_actions`` ones, and their thinking out of all (module docstring)."""
    contents = llm_request.contents or []
    start = current_turn_start(contents)
    earlier: list[types.Content] = []
    changed = 0
    accepted = accepted_rounds(contents[:start])
    for index, original in enumerate(contents[:start]):
        content = without_thoughts(original)
        changed += content is not original
        if content is None:
            continue
        if index in accepted or not any(p.function_call or p.function_response for p in content.parts or []):
            earlier.append(content)
            continue
        changed += 1
        if (flat := without_tool_rounds(content)) is not None:
            earlier.append(flat)
    if changed:
        llm_request.contents = earlier + contents[start:]
        logger.debug("[CHAT_AGENT] %d earlier content(s) without their tool rounds or thinking", changed)
    return None


__all__ = ["DATA_NOTE", "HISTORY_OPENINGS", "accepted_rounds", "current_turn_start", "flatten_earlier_tool_rounds", "without_thoughts", "without_tool_rounds"]
