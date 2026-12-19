"""What a provider's error says about the key that made the call.

A model call may walk several routes (`retrying_llm`: a direct route's keys, then
the same model through OpenRouter). Whether the KEY is spent — and must be skipped — or
the request is at fault is read from the provider's structured answer: the HTTP
status, the error ``type`` and ``error.details.error_code`` in the JSON body
Anthropic returns, and the ``retry-after`` header.

litellm keeps that body only inside its exception text (``AnthropicException -
{"type":"error","error":{...}}``) and, for a status it has no branch for (402 in
litellm 1.92), raises ``APIConnectionError`` with status 500. So the body is
decoded from the exception text and the status is taken from the original
exception when litellm kept one, else from the error ``type`` Anthropic sent.

OpenAI's error (``openai/...`` models, e.g. a 429 ``insufficient_quota`` /
``credit_balance_exhausted`` once our prepaid balance is spent) reaches us as a
litellm exception whose text and ``body`` carry nothing; the SDK's error object
survives as ``.body`` on an exception earlier in the chain (``__cause__`` /
``__context__``: litellm's ``OpenAIError``, then ``openai.RateLimitError``). When
the text holds no body, the first such ``.body`` with a string ``type`` is read:
``type`` is the error type, its top-level string ``code`` the error code.

No ADK or litellm import: `services/agent_error.py` reads this too, and it is
imported eagerly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

# Anthropic's error `type` → the HTTP status it is sent with
# (platform.claude.com/docs/en/api/errors).
_STATUS_BY_ERROR_TYPE = {
    "invalid_request_error": 400,
    "authentication_error": 401,
    "billing_error": 402,
    "permission_error": 403,
    "not_found_error": 404,
    "request_too_large": 413,
    "rate_limit_error": 429,
    "api_error": 500,
    "overloaded_error": 529,
}

# Statuses where the request itself is at fault: another key gets the same answer.
# Not 400: Anthropic answers a key over its user-set spend limit with a 400 too,
# so a 400 tries the next route.
REQUEST_FAULT_STATUSES = frozenset({404, 413})


@dataclass(frozen=True)
class ProviderError:
    status: Optional[int]
    error_type: Optional[str]
    message: Optional[str]
    error_code: Optional[str]
    retry_after: Optional[float]


def _int_status(obj: Any) -> Optional[int]:
    status = getattr(obj, "status_code", None)
    return status if isinstance(status, int) else None


def _error_body(text: str) -> Optional[dict]:
    """The first JSON object in ``text`` that carries an ``error`` object."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(text, start)
        except ValueError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("error"), dict):
            return value["error"]
        start = text.find("{", start + 1)
    return None


_CHAIN_DEPTH = 5


def _chained_body(exc: BaseException) -> Optional[dict]:
    """The provider SDK's error object kept as ``.body`` on an exception in the chain.

    OpenAI's ``.body`` is the error object itself; ``{"error": {...}}`` is accepted
    too. Only one carrying a string ``type`` counts.
    """
    seen: set[int] = set()
    current: list[BaseException] = [exc]
    for _ in range(_CHAIN_DEPTH):
        following: list[BaseException] = []
        for item in current:
            if id(item) in seen:
                continue
            seen.add(id(item))
            body = getattr(item, "body", None)
            if isinstance(body, dict) and isinstance(body.get("error"), dict):
                body = body["error"]
            if isinstance(body, dict) and isinstance(body.get("type"), str):
                return body
            for link in (
                item.__cause__,
                item.__context__,
                getattr(item, "original_exception", None),
            ):
                if isinstance(link, BaseException):
                    following.append(link)
        if not following:
            return None
        current = following
    return None


def _retry_after(exc: BaseException) -> Optional[float]:
    headers = getattr(exc, "litellm_response_headers", None)
    if headers is None:
        headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    try:
        value = headers.get("retry-after")
    except Exception:  # noqa: BLE001 — a header object we do not know
        return None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def read_provider_error(exc: BaseException) -> ProviderError:
    """Status, error type, message, error code and retry-after of ``exc``."""
    text_body = _error_body(str(exc))
    body = text_body or _chained_body(exc) or {}
    error_type = body.get("type") if isinstance(body.get("type"), str) else None
    message = body.get("message") if isinstance(body.get("message"), str) else None
    details = body.get("details") if isinstance(body.get("details"), dict) else {}
    error_code = details.get("error_code") if isinstance(details.get("error_code"), str) else None
    if error_code is None and text_body is None and isinstance(body.get("code"), str):
        error_code = body["code"]  # OpenAI: the error object's own ``code``

    status = None
    for source in (exc.__cause__, getattr(exc, "original_exception", None)):
        if source is not None and _int_status(source) is not None:
            status = _int_status(source)
            break
    if status is None:
        status = _int_status(exc)
    # Anthropic's types only: an OpenAI body (from the chain) keeps its own status.
    typed = _STATUS_BY_ERROR_TYPE.get(error_type or "") if text_body is not None else None
    # litellm's catch-all reports an unmapped Anthropic status (402) as 500.
    if typed is not None and (status is None or (status == 500 and typed != 500)):
        status = typed
    return ProviderError(status, error_type, message, error_code, _retry_after(exc))


def is_request_fault(exc: BaseException) -> bool:
    """The request itself was refused (404/413): another key fares the same."""
    return read_provider_error(exc).status in REQUEST_FAULT_STATUSES
