"""Backward-compatible model slug normalization.

Maps old versioned slugs (e.g. "opus-4-6") to stable family slugs (e.g. "opus").
Applied at read boundaries so old session state data works without migration.
"""

from app.agents.action_settings import action_model_slug
from app.agents.generation_turn import field_of

_SLUG_MAP: dict[str, str] = {
    "opus-4-5": "opus",
    "opus-4-6": "opus",
    "chatgpt-5-2": "chatgpt",
    "gpt-5.2-chat": "chatgpt",
    "chatgpt-5-4": "chatgpt",
    "gpt-5.4-chat": "chatgpt",
    "gpt-5.6-luna": "chatgpt",
    "gemini-3-pro": "gemini-pro",
    "kimi-k2": "kimi-k",
    "kimi-k2-5": "kimi-k",
    "grok-4-1": "grok",
    "grok-4": "grok",
    "grok-4-20-beta": "grok",
    "grok-4-3": "grok",
    "grok-4-5": "grok",
}


def normalize_model_slug(slug: str | None) -> str | None:
    """Normalize a model slug to its family slug.

    Known versioned slugs are mapped to their family slug.
    Unknown slugs (including family slugs themselves) pass through unchanged.
    """
    if slug is None:
        return None
    return _SLUG_MAP.get(slug, slug)


def session_model_slug(state) -> str | None:
    """The chat's own model (the composer's, picked or its default), if any."""
    models = state.get("models")
    return normalize_model_slug(models.get("slug")) if isinstance(models, dict) else None


def base_model_slug(state) -> str | None:
    """The request/chat source shared by a turn's graph tasks; no temporary action override."""
    return field_of(state, "model") or session_model_slug(state)


def turn_model_slug(state) -> str | None:
    """The model this turn writes with, if any: the field's of a ``generate_post`` request,
    else the one this action's words name, else the chat's own."""
    return field_of(state, "model") or action_model_slug(state) or session_model_slug(state)


def picked_model_slug(state) -> str | None:
    """The model a user picked, else None: a ``generate_post`` request's field, else the one this
    action's words name, else the session model's slug when it was picked in a picker.

    ``state["models"]["picked"]`` is written from the client's model option
    (``ModelOption.picked``); a stored model without it — the composer's default,
    a session before the flag — is the system's choice.
    """
    if named := field_of(state, "model") or action_model_slug(state):
        return named
    data = state.get("models")
    if isinstance(data, dict) and data.get("picked") is True:
        return normalize_model_slug(data.get("slug"))
    return None
