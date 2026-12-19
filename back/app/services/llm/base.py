"""What every LLM route shares: the result of one call and the errors.

Callers catch ``LLMError``; the subclasses say why.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class LLMResult:
    """One completed call. ``content`` is the JSON-decoded answer when it parses
    (always, for a schema'd call), else ``text``; ``text`` is the raw answer."""

    content: Any
    text: str
    provider: str  # "openrouter", or the direct route's ("anthropic", "openai": `direct_routes`, `openrouter_standin`)
    key_id: Optional[str]  # the key of a keyed route (`direct_routes.keys`), None on OpenRouter
    model: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    cost_usd: Optional[float]
    latency_ms: int


class LLMError(Exception):
    """Any failure of a single LLM call, whichever provider served it."""

    def __init__(self, message: str = "", *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


class LLMUnavailableError(LLMError):
    """No provider answered: every route failed or timed out."""


class LLMNotConfiguredError(LLMUnavailableError):
    """No provider key is set at all (a local or e2e stack): no call was attempted.
    A best-effort caller may skip on it quietly; anything else treats it as unavailable."""


class ImageFetchError(LLMError):
    """An input image could not be downloaded or decoded before the call.

    ``status`` is the HTTP status of the download (None when it never got one:
    a network error, a refused URL, bytes that are not an image).
    """

    def __init__(self, url: str, *, status: Optional[int] = None, reason: str = "") -> None:
        shown = url if not url.startswith("data:") else url[:40] + "…"
        super().__init__(f"image fetch failed ({status or reason}): {shown}", status=status)
        self.url = url
        self.reason = reason


class LLMRefusalError(LLMError):
    """The model declined (``stop_reason == "refusal"``); ``category`` from stop_details."""

    def __init__(self, message: str = "", *, category: Optional[str] = None) -> None:
        super().__init__(message)
        self.category = category
