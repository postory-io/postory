"""chat_agent's model: today's chat model (`model_config.chat_agent_model`, Gemini Helium on the
direct Gemini API, then on OpenRouter; no other model) that asks once more when it answers nothing.

Live 2026-11-28 Gemini 4 Hydrogen, the model then, at low effort ended 2 of 14
chat_agent calls with STOP, no parts and no usage after ~8.5 s; ADK marks that MODEL_RETURNED_NO_CONTENT and the
turn ended with no reply, billed. Here an empty answer gets one more call of the same
request; a second empty one raises, so the turn fails with the generic error (unbilled,
the user can send again) instead of a silent blank.

An answer that opens with the history's own fixed text (``history.HISTORY_OPENINGS``: a copied
earlier round, written as text, no call made) is asked once more the same way,
told to call the tool itself; a second such answer fails the turn as an empty one does.

On the user's own Ollama server an empty answer is most often a call to a tool that is not in the list: the server
drops it and sends nothing (: qwen3:14b called ``create``, the apply_actions kind, as a tool, twice
alike). So its second ask carries ``UNLISTED_TOOL_NOTE``, which names the one tool that makes changes. A second empty
answer there is theirs to fix (a model too small to drive the agent's tools, final qa: qwen3:0.6b copied the
history twice): it raises the subscription's NO_ANSWER line, which says to turn on a larger model, never the generic
error.
"""

from __future__ import annotations

import logging
from typing import AsyncGenerator

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app.agents.graph.agent_v2.history import HISTORY_OPENINGS

from app.agents.model_config import chat_agent_model
from app.agents.retrying_llm import RetryingLiteLlm

logger = logging.getLogger(__name__)

ANSWER_ATTEMPTS = 2


class EmptyModelAnswer(RuntimeError):
    """The model answered nothing (or the history's text) twice."""


def answers(response: LlmResponse) -> bool:
    """True when ``response`` carries something the agent can act on: a tool call, or text
    that is not reasoning and not blank. A response the route marked as an error counts as
    an answer here — its error stands as ADK reports it."""
    if response.partial or response.error_code is not None:
        return True
    for part in (response.content.parts if response.content else None) or []:
        if part.function_call is not None or part.function_response is not None:
            return True
        if not getattr(part, "thought", False) and part.text and part.text.strip():
            return True
    return False


#: Said to the model after an answer that copied the history (module docstring).
COPIED_HISTORY_NOTE = (
    "(Postory: your answer wrote a tool call or an earlier turn's data as text; the user would see it. "
    "To change posts, call apply_actions itself; otherwise reply to the user in plain words.)"
)


#: Said to a model on the user's Ollama server after an empty answer (module docstring).
UNLISTED_TOOL_NOTE = (
    "(Postory: your answer reached the user empty. A call to a tool that is not in your list is dropped: call only "
    "the listed tools, by their exact names. New posts and every change go through apply_actions, e.g. "
    '{"actions": [{"kind": "create", "brief": "..."}]}; otherwise reply to the user in plain words.)'
)


def _on_ollama(llm: "AnsweringLlm") -> bool:
    """Whether this call runs on the user's own Ollama server."""
    from app.services.llm import local_ai
    from app.services.llm.local_ai_contracts import OLLAMA

    return (llm.engine or local_ai.act_engine()) == OLLAMA


def copies_history(responses: list[LlmResponse]) -> bool:
    """True when the answer's first text opens with the history's fixed text and it calls no tool."""
    parts = [p for r in responses for p in ((r.content.parts if r.content else None) or [])]
    if any(p.function_call is not None for p in parts):
        return False
    text = next((p.text.strip() for p in parts if not getattr(p, "thought", False) and p.text and p.text.strip()), "")
    return text.startswith(HISTORY_OPENINGS)


class AnsweringLlm(RetryingLiteLlm):
    """``RetryingLiteLlm`` whose empty answer is asked once more (module docstring)."""

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        ollama = None
        for attempt in range(1, ANSWER_ATTEMPTS + 1):
            responses: list[LlmResponse] = []
            async for response in super().generate_content_async(llm_request, stream):
                responses.append(response)
            if copies_history(responses):
                logger.warning("[CHAT_AGENT] model=%s wrote the history's text as its answer (attempt %d of %d)",
                               self.model, attempt, ANSWER_ATTEMPTS)
                llm_request.contents = [*(llm_request.contents or []), types.Content(
                    role="user", parts=[types.Part(text=COPIED_HISTORY_NOTE)])]
                continue
            if any(answers(r) for r in responses):
                for response in responses:
                    yield response
                return
            last = responses[-1] if responses else None
            usage = getattr(last, "usage_metadata", None)
            if ollama is None:
                ollama = _on_ollama(self)
            logger.warning("[CHAT_AGENT] model=%s answered nothing (attempt %d of %d) finish=%s out_tokens=%s "
                           "thoughts=%s", "ollama" if ollama else self.model, attempt, ANSWER_ATTEMPTS,
                           getattr(last, "finish_reason", None), getattr(usage, "candidates_token_count", None),
                           getattr(usage, "thoughts_token_count", None))
            if ollama:
                llm_request.contents = [*(llm_request.contents or []), types.Content(
                    role="user", parts=[types.Part(text=UNLISTED_TOOL_NOTE)])]
        # On the user's Ollama server it is their model that could not drive the agent: say so, and what helps.
        if ollama:
            from app.services.llm import local_ai
            from app.services.llm.local_ai_contracts import OLLAMA
            from app.services.llm.local_ai_errors import NO_ANSWER, SubscriptionError
            raise local_ai.failed(SubscriptionError(OLLAMA, NO_ANSWER))
        raise EmptyModelAnswer(f"{self.model} answered nothing {ANSWER_ATTEMPTS} times")


def chat_model(effort: str) -> AnsweringLlm:
    """`chat_agent_model` at ``effort``, the same routes and arguments, as an AnsweringLlm."""
    return chat_agent_model(effort, cls=AnsweringLlm)
