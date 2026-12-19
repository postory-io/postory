"""Authenticated local subscription opt-in; importing this never imports the adapter.

Two transports (``local_ai_contracts.ProviderSpec.transport``): the CLI bridge's providers, open where the bridge mode
is on (``settings.local_ai_on``), and Ollama, open where ``settings.ollama_on`` says (the open edition; a cloud
development stack). Both need the adapter package ``back/local_ai`` in the image (no production cloud image has it)."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

from app.services.llm.local_ai_contracts import BRIDGE, OLLAMA, PROVIDERS

_PROVIDERS = tuple(PROVIDERS)
#: The providers this request's user turned on, and their Ollama server (``ollama_config``), or None.
_ALLOWED = ContextVar("local_subscription_permissions", default=())
_OLLAMA = ContextVar("local_ollama_config", default=None)


def _adapter_present() -> bool:
    return (Path(__file__).resolve().parents[3] / "local_ai" / "__init__.py").is_file()


def bridge_available() -> bool:
    from app.config import settings
    return settings.local_ai_on and _adapter_present()


def ollama_available() -> bool:
    from app.config import settings
    return bool(getattr(settings, "ollama_on", False)) and _adapter_present()


def provider_available(key: str) -> bool:
    """Whether this installation can run ``key`` at all (its transport is on here)."""
    spec = PROVIDERS.get(key)
    if spec is None:
        return False
    return bridge_available() if spec.transport == BRIDGE else ollama_available()


def available() -> bool:
    """Whether any local provider can run here."""
    return bridge_available() or ollama_available()


def may_opt_in(user) -> bool:
    """Whether this user may turn a subscription on. Every run reads the choice they stored, and
    ``creator_settings.update_agent_preferences`` stores it for nobody else."""
    from app.config import settings
    return not settings.LOCAL_AI_FOR_OWNER_ALONE or bool(user.is_admin)


def open_to(user) -> bool:
    return available() and may_opt_in(user)


def preferences(value) -> dict[str, bool]:
    stored = value if isinstance(value, dict) else {}
    flags = stored.get("local_subscriptions")
    flags = flags if isinstance(flags, dict) else {}
    return {p: flags.get(p) is True for p in _PROVIDERS}


def ollama_config(value) -> Optional[dict]:
    """The Ollama server a user stored (``agent_preferences["ollama"]``: ``base_url`` and the ``models`` they turned
    on; never a key, which is the installation's environment's), or None when there is none."""
    stored = value.get(OLLAMA) if isinstance(value, dict) else None
    if not isinstance(stored, dict) or not isinstance(stored.get("base_url"), str) or not stored["base_url"]:
        return None
    models = [m for m in (stored.get("models") or []) if isinstance(m, str) and m]
    return {"base_url": stored["base_url"], "models": models}


def _allowed(preferences_value) -> tuple[str, ...]:
    flags = preferences(preferences_value)
    return tuple(p for p in _PROVIDERS if flags[p])


def allowed_providers() -> tuple[str, ...]:
    """The providers this request's user turned on that this installation can run."""
    return tuple(p for p in _ALLOWED.get() if provider_available(p)) if available() else ()


def current_ollama() -> Optional[dict]:
    """This request's user's Ollama server (``ollama_config``), while Ollama is one of their allowed providers."""
    return _OLLAMA.get() if OLLAMA in allowed_providers() else None


def bind(preferences_value):
    return (_ALLOWED.set(_allowed(preferences_value)), _OLLAMA.set(ollama_config(preferences_value)))


def reset(token):
    allowed, ollama = token
    _ALLOWED.reset(allowed)
    _OLLAMA.reset(ollama)


@contextmanager
def permissions(preferences_value):
    token = bind(preferences_value)
    try:
        yield
    finally:
        reset(token)


def advertised_sources() -> list[str]:
    """The ``ai_source`` values a schema offers here: the API, and each provider this installation can run (an
    Ollama-only server offers no subscription's). Validation still takes every registry source, so a held choice
    gets its typed refusal."""
    return ["api", *(spec.source for key, spec in PROVIDERS.items() if provider_available(key))]


def advertised_source_type():
    """``AiSource`` as a schema advertises it here (:func:`advertised_sources`)."""
    from typing import Annotated

    from pydantic import WithJsonSchema

    from app.services.llm.local_ai_contracts import AiSource
    return Annotated[AiSource, WithJsonSchema({"enum": advertised_sources(), "type": "string"})]
