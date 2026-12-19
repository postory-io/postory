"""One client for every single LLM call: ``get_llm_client().complete(...)``.

Routing by model id:

- ``claude-*`` → ``LLMClient._claude`` (`direct_routes.ClaudeRoutes`): Claude through OpenRouter,
  its native id read as OpenRouter's (``claude-haiku-5-5`` → ``anthropic/claude-haiku-5.5``) at the
  call's effort, its cap with room for the thinking that counts toward it (`anthropic_max_tokens`);
- anything else → OpenRouter, as given (``openrouter.py``).

A local run on a subscription goes to its bridge before either (`local_ai`).

Not here: the chat agent (ADK + LiteLLM, ``agents/model_config.py``) and
embeddings (OpenRouter).
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import urllib.parse
from typing import Any, Optional


from app.config import settings
from app.services import ai_access
from app.services.llm import local_ai
from app.services.llm.base import ImageFetchError, LLMNotConfiguredError, LLMResult, LLMUnavailableError
from app.services.llm.direct_routes import ClaudeRoutes
from app.services.llm.openrouter import OpenRouterClient

logger = logging.getLogger(__name__)


# ── Effort and output caps per purpose ────────────────────────────────────────
from app.services.llm.purpose import (
    DEFAULT_TUNING as DEFAULT_TUNING, PURPOSE_EFFORT as PURPOSE_EFFORT, PurposeTuning as PurposeTuning, tuning_for,
)

# Claude's adaptive thinking spends from max_tokens before the answer; the caller's cap
# was written for the answer alone.
THINKING_HEADROOM = {"low": 2048, "medium": 4096, "high": 8192, "xhigh": 12288, "max": 12288}
MIN_MAX_TOKENS = 2048
# A non-streaming call is refused a cap whose expected duration passes 10 min
# (~21k tokens); stay under it.
MAX_MAX_TOKENS = 20000


def anthropic_max_tokens(purpose: str, caller_max_tokens: int, effort: str, thinking: bool = True) -> int:
    tuned = tuning_for(purpose).max_tokens
    if tuned:
        return min(tuned, MAX_MAX_TOKENS)
    headroom = THINKING_HEADROOM.get(effort, THINKING_HEADROOM["medium"]) if thinking else 0
    wanted = caller_max_tokens + headroom
    return max(MIN_MAX_TOKENS, min(wanted, MAX_MAX_TOKENS))


# ── Images ────────────────────────────────────────────────────────────────────
_MEDIA_TYPES = {"JPEG": "image/jpeg", "MPO": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
# Base64 of this stays under the 5 MB per-image limit of the strictest API (Anthropic's).
_MAX_IMAGE_BYTES = 3_750_000
_MAX_IMAGE_SIDE = 2048


def normalize_image(url: str, data: bytes) -> tuple[str, bytes]:
    """``(media_type, bytes)`` a model API accepts: jpeg/png/gif/webp under the size cap.

    BMP, TIFF and any other format Pillow reads become PNG; an oversized image is
    shrunk and re-encoded, decoding at most ``SEND_MAX_PIXELS`` (``open_to_send``).
    Bytes Pillow cannot read, or too many pixels to decode, raise ``ImageFetchError``.
    """
    from app.services.media_image_size import TooLargeToSend, open_to_send

    try:
        img = open_to_send(data)
        fmt = (img.format or "").upper()
    except TooLargeToSend as exc:
        raise ImageFetchError(url, status=None, reason="too_large: more pixels than a model call decodes") from exc
    except Exception as exc:  # noqa: BLE001 — anything unreadable is "not an image"
        raise ImageFetchError(url, status=None, reason=f"undecodable: {type(exc).__name__}") from exc

    if fmt in _MEDIA_TYPES and len(data) <= _MAX_IMAGE_BYTES:
        return _MEDIA_TYPES[fmt], data

    try:
        img.load()
        if max(img.size) > _MAX_IMAGE_SIDE or len(data) > _MAX_IMAGE_BYTES:
            img.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE))
        out = io.BytesIO()
        if fmt not in _MEDIA_TYPES:
            img.save(out, format="PNG")
            media_type = "image/png"
        if fmt in _MEDIA_TYPES or out.tell() > _MAX_IMAGE_BYTES:
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=85)
            media_type = "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        raise ImageFetchError(url, status=None, reason=f"unconvertible: {type(exc).__name__}") from exc
    return media_type, out.getvalue()


async def load_image(url: str) -> tuple[str, bytes]:
    """Decode a ``data:`` URI and normalize one input image. Every caller has the bytes already, so an
    address is refused: nothing here fetches from the network."""
    if not url.startswith("data:"):
        raise ImageFetchError(url[:80], status=None, reason="refused: only a data: URI")
    header, _, payload = url.partition(",")
    try:
        if ";base64" in header:
            data = base64.b64decode(payload, validate=False)
        else:
            data = urllib.parse.unquote_to_bytes(payload)
    except Exception as exc:  # noqa: BLE001
        raise ImageFetchError(url, status=None, reason="bad data URI") from exc
    return normalize_image(url, data)


# ── Model ids ─────────────────────────────────────────────────────────────────
def is_claude(model: str) -> bool:
    return model.startswith("claude-")


# ── The client ────────────────────────────────────────────────────────────────
class LLMClient(ClaudeRoutes):
    """``complete()`` keeps ``OpenRouterClient.complete``'s signature, plus
    ``effort`` (overrides ``PURPOSE_EFFORT``), ``timeout`` (seconds, the whole
    call's deadline across every route) and ``thinking`` (False: a Claude call needs
    no thinking, where its route can turn it off). ``aclose()`` closes what the
    client opened (`ClaudeRoutes`): a caller with its own instance on a throwaway
    loop (a worker's ``asyncio.run``) ends it there."""

    def __init__(self) -> None:
        super().__init__()
        self._openrouter: Optional[OpenRouterClient] = None
        self._openrouter_access: Optional[ai_access.Access] = None

    def _openrouter_client(self) -> OpenRouterClient:
        access = ai_access.openrouter() or ai_access.Access("", settings.openrouter_base_url)
        if self._openrouter is None or self._openrouter_access != access:
            self._openrouter_access = access
            self._openrouter = OpenRouterClient(
                api_key=access.key, base_url=access.url, model=settings.llm_default_model,
            )
        return self._openrouter

    async def complete(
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
        thinking: bool = True,
    ) -> Any:
        """The JSON-decoded answer (the raw text when it is not JSON)."""
        result = await self.complete_result(
            prompt,
            system=system,
            schema=schema,
            image_url=image_url,
            image_urls=image_urls,
            max_tokens=max_tokens,
            temperature=temperature,
            purpose=purpose,
            model=model,
            cache_system=cache_system,
            effort=effort,
            timeout=timeout,
            thinking=thinking,
        )
        return result.content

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
        thinking: bool = True,
    ) -> LLMResult:
        """The whole result: text, parsed content, provider, key, tokens, cost."""
        model_id = model or settings.llm_default_model
        urls = [u for u in ([image_url] if image_url else []) + list(image_urls or []) if u]
        # A local run on a subscription (llm/local_ai.py): the call goes to the bridge, never on to an API.
        if (engine := await local_ai.engine_for_call()) is not None:
            return await local_ai.complete(
                engine, prompt=prompt, system=system, schema=schema, image_urls=urls, purpose=purpose,
                effort=effort or tuning_for(purpose).effort, timeout=local_ai.call_timeout(timeout),
            )
        kwargs = dict(
            prompt=prompt, system=system, schema=schema, urls=urls, max_tokens=max_tokens,
            temperature=temperature, purpose=purpose, model=model_id, cache_system=cache_system,
            effort=effort or tuning_for(purpose).effort, timeout=timeout,
        )
        call = (
            self._claude(**kwargs, thinking=thinking) if is_claude(model_id)
            else self._openrouter_call(**{**kwargs, "effort": None})
        )
        if not timeout:
            return await call
        try:
            return await asyncio.wait_for(call, timeout)
        except asyncio.TimeoutError as exc:
            raise LLMUnavailableError(f"{purpose}: no answer within {timeout:g} s") from exc

    async def _openrouter_call(self, *, urls, model, effort, **kw) -> LLMResult:
        """``model`` on OpenRouter at ``effort`` (None: its own reasoning setting, as a non-Claude
        model always ran)."""
        if ai_access.openrouter() is None:
            raise LLMNotConfiguredError("OPENROUTER_API_KEY is not set")
        return await self._openrouter_client().complete_result(
            kw["prompt"], system=kw["system"], schema=kw["schema"], image_urls=urls or None,
            max_tokens=kw["max_tokens"], temperature=kw["temperature"], purpose=kw["purpose"],
            model=model, cache_system=kw["cache_system"], effort=effort, timeout=kw["timeout"],
        )


_singleton: Optional[LLMClient] = None


def get_llm_client() -> LLMClient:
    global _singleton
    if _singleton is None:
        _singleton = LLMClient()
    return _singleton
