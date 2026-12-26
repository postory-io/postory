"""Async OpenRouter chat-completions client with retries and product analytics logging.

The route of every single call (``client.py``), Claude's too (`openrouter_claude_id`).
Callers use ``get_llm_client()`` from ``client.py``, never this class directly.
A call the key's own spend limit refuses may run on a stand-in (``openrouter_standin``).
"""

import asyncio
import contextvars
import json
import logging
import re
import time
from contextlib import contextmanager
from typing import Any, Optional

import httpx

from app.config import settings
from app.services.analytics import capture as analytics_capture
from app.services.llm import openrouter_limit, openrouter_standin
from app.services.llm.base import LLMError, LLMResult

logger = logging.getLogger(__name__)


# Per-call attribution so llm_call events can be tied back to the user/run
# that triggered them. The analyzer task sets this via `llm_attribution()`;
# callers outside an attribution context get distinct_id="server".
_LLM_ATTRIBUTION: contextvars.ContextVar[dict[str, Any] | None] = (
    contextvars.ContextVar("_LLM_ATTRIBUTION", default=None)
)


@contextmanager
def llm_attribution(
    *, user_id: Any, run_id: Optional[Any] = None, props: Optional[dict[str, Any]] = None,
    timers: Optional[dict[str, float]] = None,
):
    """Attach user_id (and optional run_id) to llm_call events emitted inside
    this `with` block. Stacks via contextvars — safe with asyncio/Celery.
    ``props`` are extra ``llm_call`` properties from the caller (the post
    assistant's stage timings), never a new event; ``timers`` maps a property
    name to a ``time.perf_counter()`` start, sent as the ms elapsed when the
    event fires (the caller's wall time up to the answer)."""
    token = _LLM_ATTRIBUTION.set({
        "user_id": str(user_id) if user_id else "", "run_id": str(run_id) if run_id else "",
        "props": dict(props or {}), "timers": dict(timers or {}),
    })
    try:
        yield
    finally:
        _LLM_ATTRIBUTION.reset(token)


class OpenRouterError(LLMError):
    """A failed call on the OpenRouter route."""


# Model families that refuse a ``temperature``.
_NO_TEMPERATURE_PREFIXES = ("anthropic/", "openai/")
CLAUDE_VENDOR = "anthropic/"


def openrouter_claude_id(model: str) -> str:
    """OpenRouter's id of a Claude model named by its native id: ``claude-haiku-5-5`` →
    ``anthropic/claude-haiku-5.5`` (the version's dash becomes a dot, as OpenRouter writes it);
    an id that is OpenRouter's already stays as it is."""
    if model.startswith(CLAUDE_VENDOR):
        return model
    return CLAUDE_VENDOR + re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", model)


def openai_strict_ok(schema: Any) -> bool:
    """True when OpenAI's strict structured output takes ``schema`` as it is: every
    object with properties lists them all in ``required`` and sets
    ``additionalProperties: false`` (recursively)."""
    if isinstance(schema, list):
        return all(openai_strict_ok(s) for s in schema)
    if not isinstance(schema, dict):
        return True
    props = schema.get("properties")
    if isinstance(props, dict) and props:
        if set(schema.get("required") or []) != set(props) or schema.get("additionalProperties") is not False:
            return False
    children: list[Any] = [schema.get(k) for k in ("items", "anyOf", "oneOf", "allOf")]
    for k in ("properties", "$defs", "definitions"):
        if isinstance(schema.get(k), dict):
            children.extend(schema[k].values())
    return all(openai_strict_ok(c) for c in children)


class OpenRouterClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        *,
        timeout_s: float = 60.0,
        max_retries: int = 2,
    ):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = httpx.Timeout(timeout_s)
        self._max_retries = max_retries

    async def complete(self, prompt: str, **kwargs: Any) -> Any:
        """The JSON-decoded answer (or raw text) of :meth:`complete_result`."""
        return (await self.complete_result(prompt, **kwargs)).content

    async def complete_result(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        schema: Optional[dict] = None,
        image_url: Optional[str] = None,
        image_urls: Optional[list[str]] = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
        purpose: str,
        model: Optional[str] = None,
        cache_system: bool = False,
        effort: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> LLMResult:
        """One completion with retries.

        ``cache_system`` marks the system prompt as a cache breakpoint. Gemini and
        Claude behind OpenRouter cache a prefix only where the request marks it, and
        Gemini 3 only from ~4k tokens: set it for a static system prompt that large.
        ``effort`` is OpenRouter's reasoning effort (default ``minimal``). A Claude
        model (``anthropic/…``) gets no ``temperature``: Claude 5.5 rejects it; nor
        does an OpenAI one (GPT-6 takes none). An OpenAI model gets a strict schema
        only when every object lists all its properties as required (its strict
        mode refuses anything else); otherwise the schema goes non-strict.
        """
        messages: list[dict] = []
        if system and cache_system:
            messages.append({"role": "system", "content": [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}},
            ]})
        elif system:
            messages.append({"role": "system", "content": system})

        urls: list[str] = []
        if image_url:
            urls.append(image_url)
        if image_urls:
            urls.extend(image_urls)
        if urls:
            content: list[dict] = [{"type": "text", "text": prompt}]
            for u in urls:
                content.append({"type": "image_url", "image_url": {"url": u}})
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": prompt})

        model_id = model or self._model
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            # Least chain-of-thought to keep latency/cost low; analyzer prompts are
            # structured-output. Gemini 3.5 Flash Lite refuses reasoning off
            # (enabled:false / effort none → 400); minimal spends 0 reasoning tokens.
            "reasoning": {"effort": effort or "minimal"},
        }
        if not model_id.startswith(_NO_TEMPERATURE_PREFIXES):
            payload["temperature"] = temperature
        if schema:
            strict = not model_id.startswith("openai/") or openai_strict_ok(schema)
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": purpose, "schema": schema, "strict": strict},
            }

        if (instead := await openrouter_standin.chat_instead(
            self, payload, purpose=purpose, schema=schema, timeout=timeout,
        )) is not None:
            return instead

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": settings.public_origin(),
            "X-Title": "Postory Analyzer",
            # Which call this is: the tests tell the calls apart by it.
            "X-Postory-Purpose": purpose,
        }
        request_timeout = httpx.Timeout(timeout) if timeout else self._timeout

        # Providers that returned an unrecoverable error for this request. We
        # add to this set and retry so OpenRouter routes to a healthy provider
        # (e.g. Google AI Studio 404s on preview Gemini slugs that Vertex serves).
        ignored_providers: list[str] = []

        last_error: Optional[str] = None
        # Holds a successfully-fetched but non-dict payload from a schema'd call.
        # We retry hoping for valid JSON, but if retries run out we return it so
        # callers can apply their own isinstance(...) fallback instead of crashing.
        last_non_dict: Optional[LLMResult] = None
        for attempt in range(self._max_retries + 1):
            if ignored_providers:
                payload["provider"] = {"ignore": ignored_providers, "allow_fallbacks": True}
            started = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=request_timeout) as client:
                    resp = await client.post(url, json=payload, headers=headers)
            except httpx.HTTPError as e:
                last_error = f"network: {e!s}"
                await self._backoff(attempt)
                continue

            latency_ms = int((time.monotonic() - started) * 1000)

            if resp.status_code >= 500 or resp.status_code == 429:
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                await self._backoff(attempt)
                continue

            if resp.status_code == openrouter_limit.KEY_LIMIT_STATUS and (instead := await openrouter_standin.chat_instead(
                self, payload, purpose=purpose, schema=schema, timeout=timeout,
                refusal=(resp.status_code, self._error_object(resp)),
            )) is not None:
                return instead

            if resp.status_code != 200:
                bad_provider = self._failed_provider(resp)
                if bad_provider and bad_provider not in ignored_providers:
                    ignored_providers.append(bad_provider)
                    last_error = f"HTTP {resp.status_code} from {bad_provider}: {resp.text[:200]}"
                    logger.warning("OpenRouter provider %s failed for %s, retrying without it", bad_provider, purpose)
                    continue
                raise OpenRouterError(
                    f"OpenRouter error {resp.status_code}: {resp.text[:500]}",
                    status=resp.status_code,
                )

            # OpenRouter answers 200 with the provider's failure in the body, for the whole call or for its one choice.
            body, failure = self._answer(resp)
            if failure is not None:
                status, detail = failure
                if status is not None and status < 500 and status not in (408, 429):
                    raise OpenRouterError(f"OpenRouter error {status}: {detail}", status=status)
                last_error = f"HTTP 200 with an error ({status}): {detail}"
                await self._backoff(attempt)
                continue

            usage = body.get("usage") or {}
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            cached_tokens = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            cost = usage.get("cost")
            track_llm_call(
                purpose=purpose,
                model=payload["model"],
                provider="openrouter",
                key_id=None,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                latency_ms=latency_ms,
                cost_usd=cost,
                effort=payload["reasoning"]["effort"],
            )
            text = (body["choices"][0].get("message") or {}).get("content")
            parsed = self._parse_content(text, purpose=purpose)
            result = LLMResult(
                content=parsed,
                text=text,
                provider="openrouter",
                key_id=None,
                model=payload["model"],
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
            )
            # A schema'd call must yield an object. Gemini occasionally ignores
            # the json_schema and emits prose; retry rather than hand a str back
            # to callers that index it like a dict.
            if schema and not isinstance(parsed, dict):
                last_non_dict = result
                last_error = f"non-dict payload for {purpose}: {type(parsed).__name__}"
                logger.warning("OpenRouter returned non-dict for schema'd call %s, retrying", purpose)
                await self._backoff(attempt)
                continue
            return result

        # Retries exhausted. If the only problem was a non-dict payload, hand it
        # back so the caller's fallback handles it; a hard transport/HTTP failure
        # has no usable payload, so raise.
        if last_non_dict is not None:
            logger.warning("OpenRouter returning non-dict for %s after exhausting retries", purpose)
            return last_non_dict
        raise OpenRouterError(f"OpenRouter exhausted retries. Last error: {last_error}")

    @staticmethod
    def _answer(resp: httpx.Response) -> tuple[dict, Optional[tuple[Optional[int], str]]]:
        """A 200's body, and its failure as (code, text) when it holds an error or no choice. The code is None
        when the body names none."""
        try:
            body = resp.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return {}, (None, resp.text[:500])
        choices = body.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        error = body.get("error") or (choice or {}).get("error")
        if choice is not None and not error:
            return body, None
        try:
            code = int(error["code"])
        except (KeyError, TypeError, ValueError):
            code = None
        return body, (code, json.dumps(error or body)[:500])

    @staticmethod
    def _error_object(resp: httpx.Response) -> Optional[dict]:
        try:
            error = resp.json().get("error")
        except (ValueError, AttributeError):
            return None
        return error if isinstance(error, dict) else None

    async def _backoff(self, attempt: int) -> None:
        await asyncio.sleep(0.5 * (2 ** attempt))

    @staticmethod
    def _failed_provider(resp: httpx.Response) -> Optional[str]:
        """Extract the provider slug from an OpenRouter-wrapped provider error
        so we can exclude it on retry. Returns e.g. 'google-ai-studio'."""
        try:
            name = resp.json().get("error", {}).get("metadata", {}).get("provider_name")
        except (ValueError, AttributeError):
            return None
        if not name:
            return None
        return name.lower().replace(" ", "-")

    def _parse_content(self, content: str, *, purpose: str) -> Any:
        if content is None:
            raise OpenRouterError(f"Empty content for {purpose}")
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Not every purpose forces JSON output (e.g., roast narrative).
            return content


def track_llm_call(
    *,
    purpose: str,
    model: str,
    provider: str,
    key_id: Optional[str],
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
    cached_tokens: int = 0,
    cost_usd: Optional[float] = None,
    effort: Optional[str] = None,
) -> None:
    """Product analytics ``llm_call`` for one served completion, attributed to the user/run."""
    attribution = _LLM_ATTRIBUTION.get() or {}
    distinct_id = attribution.get("user_id") or "server"
    props: dict[str, Any] = {
        "purpose": purpose,
        "model": model,
        "provider": provider,
        "key_id": key_id,
        "effort": effort,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "cost_usd": cost_usd,
        "latency_ms": latency_ms,
    }
    if attribution.get("run_id"):
        props["run_id"] = attribution["run_id"]
    for key, value in (attribution.get("props") or {}).items():
        props.setdefault(key, value)
    for key, started in (attribution.get("timers") or {}).items():
        props.setdefault(key, int((time.perf_counter() - started) * 1000))
    # The direct calls (link_summary, reply_language, account_language, chat_photos) run outside
    # ADK: this line is their only record on a stack with product analytics off (dev).
    logger.info(
        "[LLM_CALL] purpose=%s model=%s provider=%s prompt=%s cached=%s completion=%s latency_ms=%s",
        purpose, model, provider, prompt_tokens, cached_tokens, completion_tokens, latency_ms,
    )
    analytics_capture(distinct_id=distinct_id, event="llm_call", properties=props)
