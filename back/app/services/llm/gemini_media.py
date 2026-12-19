"""Google's Gemini API asked about media (a YouTube link's notes, an uploaded video's sound and frames): the one
client, the meaning of its errors and the record of each call. Who asks keeps its own prompt, retries and words."""

from __future__ import annotations

from typing import Any, Optional

MODEL = "gemini-3.5-flash-lite"
#: USD per million tokens, sound and pictures at the text price (thinking is output).
INPUT_USD_PER_M = 0.30
OUTPUT_USD_PER_M = 2.50

# What a refused call means, by HTTP code and ``ErrorInfo`` alone.
TIMEOUT = "timeout"
ROUTE_DOWN = "route_down"
#: The key or the project refused it (an alarm), never the media or a passing outage.
MISCONFIGURED = "misconfigured"
UNAVAILABLE = "unavailable"
REFUSED = "refused"


def client(timeout_s: float):
    """No retries of its own. A client a read: turns run on their own loops."""
    from google import genai
    from google.genai import types

    from app.config import settings

    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(
            timeout=int(timeout_s * 1000),
            base_url=settings.gemini_base_url or None,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def _error_reason(exc: Any) -> Optional[str]:
    """The ``ErrorInfo.reason`` of a Gemini API error (API_KEY_INVALID, SERVICE_DISABLED…); None when it has none."""
    details = exc.details if isinstance(exc.details, dict) else {}
    error = details.get("error") if isinstance(details.get("error"), dict) else details
    for item in error.get("details") or []:
        if isinstance(item, dict) and item.get("reason"):
            return str(item["reason"])
    return None


def error_kind(exc: Any) -> tuple[str, str]:
    """A Gemini ``APIError`` as ``(kind, detail for the log)``."""
    reason = _error_reason(exc)
    detail = f"HTTP {exc.code} {exc.status or ''} {reason or ''}".strip()
    if exc.code == 504:
        return TIMEOUT, detail
    if exc.code == 429 or exc.code >= 500:
        return ROUTE_DOWN, detail
    if reason or exc.code in (401, 402):
        return MISCONFIGURED, detail
    return (UNAVAILABLE if exc.code in (403, 404) else REFUSED), detail


def passing(exc: Any) -> bool:
    """Whether asking again may help."""
    return exc.code == 429 or exc.code >= 500


def track(purpose: str, effort: str, usage: Any, latency_ms: int) -> float:
    """One call's record and price (USD)."""
    from app.services.llm.openrouter import track_llm_call

    prompt = (usage.prompt_token_count or 0) if usage else 0
    output = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
    cached = (usage.cached_content_token_count or 0) if usage else 0
    cost = round((prompt * INPUT_USD_PER_M + output * OUTPUT_USD_PER_M) / 1_000_000, 8)
    track_llm_call(
        purpose=purpose, model=MODEL, provider="google", key_id=None,
        prompt_tokens=prompt, completion_tokens=output, cached_tokens=cached, latency_ms=latency_ms,
        cost_usd=cost, effort=effort.lower(),
    )
    return cost
