"""A Google model on the direct Gemini API: the first route of every call on one, the chat's fixed background model and a
catalogue row alike, OpenRouter's same model its fallback.

`fast_models.chat_agent_model` and `model_config._slug_model` give their `RetryingLiteLlm` a `DirectGemini` when ``GEMINI_API_KEY`` is
set (no key: OpenRouter alone, as before). `RetryingLiteLlm` tries it first; ANY error before a
response is yielded sends that call to the OpenRouter route, with no same-route retry here (genai's own
retries off, a 60 s deadline). A 402 (the key's prepaid credits spent) marks the route spent for
``SPENT_COOLDOWN_S``, process-wide: every call in that window goes straight to OpenRouter.

The direct call gets its own copy of the request: ADK's ``Gemini`` rewrites the request it is given
(labels, inline data, headers), and the fallback must get the request as the agent built it. On that
copy the effort is Gemini's ``thinking_level`` and the model's own unsigned function calls (rounds
OpenRouter answered: LiteLLM drops Gemini's thought signatures) carry ADK's skip-validator signature,
which Gemini 3+ asks of a current-turn call. No OpenRouter argument goes there (cache marks, reasoning
body, session id, output cap).
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Optional

from google.adk.models.llm_request import LlmRequest
from google.genai import types

logger = logging.getLogger(__name__)

#: What a direct answer's route (``llm_route``) starts with, its model after it (:attr:`DirectGemini.route`).
DIRECT_ROUTE_PREFIX = "gemini/"
#: ``custom_metadata`` key of a response OpenRouter answered after the direct route failed or was
#: skipped: why ("402", "402-cooldown", "429", "503", "timeout", an exception class).
FALLBACK_METADATA_KEY = "llm_fallback"
SPENT_REASON = "402"
COOLDOWN_REASON = "402-cooldown"
#: How long a 402 keeps every call off the direct route.
SPENT_COOLDOWN_S = 15 * 60
#: The direct call's deadline (litellm's request_timeout is 60 s too).
DIRECT_TIMEOUT_MS = 60_000

# time.monotonic() until which the direct route is spent; 0: not spent.
_spent_until = 0.0


def spent() -> bool:
    """True while a 402 keeps calls off the direct route (module docstring)."""
    return time.monotonic() < _spent_until


def mark_spent(exc: BaseException) -> None:
    """The key's direct route, whatever the model, spent for ``SPENT_COOLDOWN_S``; one WARNING when it is marked."""
    global _spent_until
    already = spent()
    _spent_until = time.monotonic() + SPENT_COOLDOWN_S
    if not already:
        logger.warning(
            "[LLM_ROUTE] direct Gemini is out of credits (402): every Gemini call goes to OpenRouter for %d min — %s",
            SPENT_COOLDOWN_S // 60, " ".join(str(exc).split())[:200],
        )


def _reset_spent() -> None:  # tests
    global _spent_until
    _spent_until = 0.0


def _timeout_classes() -> tuple[type[BaseException], ...]:
    classes: list[type[BaseException]] = [TimeoutError, asyncio.TimeoutError]
    try:
        import httpx

        classes.append(httpx.TimeoutException)
    except ImportError:  # pragma: no cover - genai depends on httpx
        pass
    return tuple(classes)


def fallback_reason(exc: BaseException) -> str:
    """Why the direct call failed, as a short label: genai's HTTP code, ``timeout``, else the class."""
    from google.genai import errors

    if isinstance(exc, errors.APIError) and isinstance(exc.code, int):
        return str(exc.code)
    if isinstance(exc, _timeout_classes()):
        return "timeout"
    return type(exc).__name__


def route_model_id(route: str) -> str:
    """The model a route names, without its transport: the direct route as OpenRouter names the same
    model ("gemini/gemini-helium" -> "google/gemini-helium")."""
    if route.startswith(DIRECT_ROUTE_PREFIX):
        return "google/" + route[len(DIRECT_ROUTE_PREFIX):]
    return route


def sign_unsigned_calls(contents: list[types.Content]) -> None:
    """A model turn's function calls that carry no thought signature at all (OpenRouter answered them)
    get ADK's skip-validator one on their first call, in place — Gemini signs only the first of parallel
    calls, so a content with any signed part is left as it is."""
    from google.adk.utils.content_utils import SKIP_THOUGHT_SIGNATURE_VALIDATOR

    for content in contents:
        if content.role != "model" or not content.parts:
            continue
        if any(part.thought_signature for part in content.parts):
            continue
        first = next((part for part in content.parts if part.function_call is not None), None)
        if first is not None:
            first.thought_signature = SKIP_THOUGHT_SIGNATURE_VALIDATOR


class DirectGemini:
    """One model's direct route at one effort: its ADK ``Gemini`` model and the request copy it sends."""

    def __init__(self, model: str, effort: str, api_key: str, base_url: Optional[str] = None) -> None:
        from google.adk.models.google_llm import Gemini

        self.model = model
        self.route = f"{DIRECT_ROUTE_PREFIX}{model}"
        self.effort = effort
        self.llm = Gemini(
            model=model,
            client_kwargs={
                "api_key": api_key,
                "http_options": types.HttpOptions(
                    timeout=DIRECT_TIMEOUT_MS,
                    base_url=base_url or None,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            },
        )

    def request(self, llm_request: LlmRequest) -> LlmRequest:
        """The request as this route sends it: its own copy (module docstring)."""
        config = (llm_request.config or types.GenerateContentConfig()).model_copy(deep=True)
        config.thinking_config = types.ThinkingConfig(thinking_level=self.effort.upper())
        if config.http_options is not None:
            config.http_options.extra_body = None
        contents = copy.deepcopy(llm_request.contents or [])
        sign_unsigned_calls(contents)
        return llm_request.model_copy(update={"model": self.model, "contents": contents, "config": config})


def direct_gemini(effort: str, model: str) -> Optional[DirectGemini]:
    """``model``'s (its bare id, ``gemini-helium``) direct route at ``effort``, or None with no ``GEMINI_API_KEY`` (OpenRouter alone)."""
    from app.config import settings

    if not settings.gemini_api_key:
        return None
    return DirectGemini(model, effort, settings.gemini_api_key, settings.gemini_base_url)
