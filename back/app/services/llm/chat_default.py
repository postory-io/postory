"""The chat's default model: Claude Sonnet while a Claude row can serve calls, Gemini 4 Hydrogen
while none can (`direct_routes.claude_available`).

One function for every layer that needs the default — the session routes pinning a
client's slug (`sessions/modes.py`), `model_config`'s unknown-slug fallback, and
``/api/references``' ``default_model_slug`` the composer opens on. No litellm or ADK
import: the web process reads it on every request.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.llm import direct_routes

#: The ``ai_models`` row the chat defaults to while Claude can serve.
CLAUDE_DEFAULT_SLUG = "sonnet"
#: The row it defaults to otherwise: Gemini 4 Hydrogen (Gemini Helium, at the same price, for three
#: days before). No one picked this model, so it stays a cheap one.
FALLBACK_DEFAULT_SLUG = "gemini-hydrogen"
#: The defaults before it: an unpicked session stamped with one follows the current default.
FORMER_DEFAULT_SLUGS = ("gemini-helium", "chatgpt")
#: The unpicked rows only the system puts in a session: an unpicked session stamped with one
#: follows the current default.
SYSTEM_SLUGS = (FALLBACK_DEFAULT_SLUG, *FORMER_DEFAULT_SLUGS, *direct_routes.SYSTEM_SLUGS)


def default_chat_model_slug(
    enabled_slugs: Sequence[str], *, available: bool | None = None
) -> str | None:
    """The default among ``enabled_slugs`` (dropdown order): Sonnet while Claude can serve,
    else Hydrogen; the other if the chosen row is not enabled; else the first enabled row; None
    for an empty catalogue. ``available``: `direct_routes.claude_available` already read."""
    if available is None:
        available = direct_routes.claude_available()
    first, second = (
        (CLAUDE_DEFAULT_SLUG, FALLBACK_DEFAULT_SLUG) if available else (FALLBACK_DEFAULT_SLUG, CLAUDE_DEFAULT_SLUG)
    )
    for slug in (first, second):
        if slug in enabled_slugs:
            return slug
    return enabled_slugs[0] if enabled_slugs else None
