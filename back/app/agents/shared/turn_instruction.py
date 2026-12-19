"""A per-turn instruction that keeps its place in the conversation for every model
call of one turn.

With a ``static_instruction`` (the cached system prompt) ADK sends an agent's dynamic
``instruction`` as a labelled user message. ADK 2.14 puts it before the latest user
message on a turn's first call but AFTER the tool result on a tool round's follow-up
call (``LlmRequest._insert_transient_user_content``), so the conversation before the
model's own reply differs between the two calls.

Claude binds each thinking block to the conversation that
preceded it, and a replayed block whose preceding content moved is refused: 400
"Invalid `signature` in `thinking` block. The block is bound to a different
conversation" (every consultant tool round).

So an agent that calls tools gets its per-turn block from
``anchored_turn_instruction`` instead of ``instruction=``: a ``before_model_callback``
that inserts the same labelled block where ADK puts it on the first call — at the start
of the latest batch of the user's own messages — on every call, so the follow-up call
replays the thinking block after exactly the content it was created after.
"""

import inspect
from typing import Any, Awaitable, Callable, Optional, Union

from google.adk.flows.llm_flows.prompt._instructions import _label_dynamic_instruction
from google.adk.models.llm_request import LlmRequest
from google.genai import types

InstructionBuilder = Callable[[Any], Union[str, Awaitable[str]]]


def _is_users_own(content: types.Content) -> bool:
    """A user message that is not a tool result."""
    return content.role == "user" and not any(
        part.function_response for part in content.parts or []
    )


def turn_anchor_index(contents: list[types.Content]) -> int:
    """Where a turn's block goes: the start of the latest batch of the user's own
    messages, before any tool round of this turn (model calls, tool results).
    With no tool round this is the index ADK itself inserts at."""
    index = len(contents)
    while index > 0 and not _is_users_own(contents[index - 1]):
        index -= 1
    if index == 0:
        return 0
    while index > 0 and _is_users_own(contents[index - 1]):
        index -= 1
    return index


def anchored_turn_instruction(
    build: InstructionBuilder,
) -> Callable[[Any, LlmRequest], Awaitable[None]]:
    """A ``before_model_callback`` that inserts ``build(context)`` — labelled as ADK
    labels a dynamic instruction — at `turn_anchor_index` of every model call.
    Returns None, so the model call goes on."""

    async def insert_turn_instruction(callback_context: Any, llm_request: LlmRequest) -> Optional[Any]:
        text = build(callback_context)
        if inspect.isawaitable(text):
            text = await text
        if not text:
            return None
        block = types.Content(
            role="user", parts=[types.Part(text=_label_dynamic_instruction(text))]
        )
        index = turn_anchor_index(llm_request.contents)
        llm_request.contents[index:index] = [block]
        return None

    return insert_turn_instruction
