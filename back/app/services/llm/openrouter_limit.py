"""An OpenRouter key over its own spend limit, as OpenRouter answers it, and the embeddings call.

OpenRouter refuses a call for the key's own limit with HTTP 403 and ``error.metadata.scope``
``key_limit`` (`is_key_limit`), read from the status and the structured body, never the message:
the image and video calls read it as the provider unable to pay, never as the
provider refusing the user's content. What runs in OpenRouter's place meanwhile, if anything, is
`openrouter_standin`'s.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.config import settings
from app.services.llm.base import LLMError

#: OpenRouter's refusal for a key over its own spend limit: the status and
#: ``error.metadata.scope`` (``{"code":403,"metadata":{"scope":"key_limit",…}}``).
KEY_LIMIT_STATUS = 403
KEY_LIMIT_SCOPE = "key_limit"
REASON = f"{KEY_LIMIT_STATUS} {KEY_LIMIT_SCOPE}"

OPENROUTER_PREFIX = "openrouter/"
OPENAI_PREFIX = "openai/"


def is_key_limit(status: Optional[int], error: Any) -> bool:
    """OpenRouter's answer says the key is over its spend limit (``error`` is the body's
    ``error`` object)."""
    if status != KEY_LIMIT_STATUS or not isinstance(error, dict):
        return False
    meta = error.get("metadata")
    return isinstance(meta, dict) and meta.get("scope") == KEY_LIMIT_SCOPE


#: Retries of one embedding request on a network error, 408/409/429 or 5xx, as the OpenAI SDK
#: under ``litellm.aembedding`` retried (its default ``max_retries`` 2); backoff 0.5 s, 1 s.
EMBED_RETRIES = 2
_RETRY_STATUSES = frozenset({408, 409, 429})


@dataclass(frozen=True)
class EmbeddingResponse:
    """One embeddings answer: ``data`` holds ``{"embedding": [...], "index": i}`` per input, in
    input order (the shape ``litellm.aembedding``'s answer had)."""

    data: list[dict]
    model: str
    usage: dict


async def _embed_backoff(attempt: int) -> None:
    await asyncio.sleep(0.5 * (2 ** (attempt - 1)))


async def _post_embeddings(url: str, *, key: Optional[str], model: str, input: list[str], timeout: float,
                           headers: Optional[dict] = None) -> httpx.Response:
    """POST one embeddings request with :data:`EMBED_RETRIES`; the last answer of a retried status
    comes back as it is, a network error past the retries raises ``LLMError``."""
    body = {"model": model, "input": input, "encoding_format": "float"}
    request_headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", **(headers or {})}
    last_error: Optional[Exception] = None
    for attempt in range(EMBED_RETRIES + 1):
        if attempt:
            await _embed_backoff(attempt)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
                response = await client.post(url, json=body, headers=request_headers)
        except httpx.HTTPError as exc:
            last_error = exc
            continue
        if (response.status_code in _RETRY_STATUSES or response.status_code >= 500) and attempt < EMBED_RETRIES:
            continue
        return response
    raise LLMError(f"embeddings request failed: {type(last_error).__name__}: {last_error}")


def _error_object(response: httpx.Response) -> Optional[dict]:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return None
    return error if isinstance(error, dict) else None


def _embedding_response(response: httpx.Response, model: str) -> EmbeddingResponse:
    """The answer's vectors in input order; ``LLMError`` for a refusal or a body with no vectors
    (OpenRouter answers some failures 200 with an ``error`` object)."""
    if response.status_code != 200:
        raise LLMError(f"embeddings error {response.status_code}: {response.text[:500]}",
                       status=response.status_code)
    try:
        payload = response.json()
    except ValueError:
        payload = None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or not all(isinstance(item, dict) and isinstance(item.get("embedding"), list)
                                             for item in data):
        error = _error_object(response)
        status = error.get("code") if error and isinstance(error.get("code"), int) else None
        raise LLMError(f"embeddings answer has no vectors: {response.text[:500]}", status=status)
    ordered = sorted(data, key=lambda item: item.get("index", 0))
    return EmbeddingResponse(
        data=[{"embedding": item["embedding"], "index": n} for n, item in enumerate(ordered)],
        model=str(payload.get("model") or model), usage=payload.get("usage") or {},
    )


async def aembedding(*, model: str, input: list[str], api_key: Optional[str], timeout: float,
                     base_url: Optional[str] = None) -> EmbeddingResponse:
    """One embeddings call on OpenRouter's ``/embeddings`` (``model`` as ``openrouter/<vendor>/<m>``),
    or on its stand-in while the key is over its own limit (`openrouter_standin.embed_instead`). A
    direct HTTP call: litellm (~210 MB) stays out of the API and KB processes."""
    from app.services.llm import openrouter_standin

    if (instead := await openrouter_standin.embed_instead(model, input, timeout)) is not None:
        return instead
    routed = model[len(OPENROUTER_PREFIX):] if model.startswith(OPENROUTER_PREFIX) else model
    response = await _post_embeddings(
        f"{(base_url or settings.openrouter_base_url).rstrip('/')}/embeddings", key=api_key, model=routed, input=input,
        timeout=timeout, headers={"HTTP-Referer": settings.public_origin(), "X-Title": "Postory"},
    )
    if response.status_code == KEY_LIMIT_STATUS and (instead := await openrouter_standin.embed_instead(
        model, input, timeout, refusal=(response.status_code, _error_object(response)),
    )) is not None:
        return instead
    return _embedding_response(response, model)
