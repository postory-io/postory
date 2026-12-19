"""Subscription failures and their stable English copy, also read from historical closing metadata."""
from datetime import datetime, timezone
from typing import Optional

from app.services.llm.base import LLMUnavailableError
from app.services.llm.local_ai_contracts import PROVIDERS as _REGISTRY

PROVIDERS = tuple(_REGISTRY)
NAMES = {key: spec.name for key, spec in _REGISTRY.items()}
READY, LOGGED_OUT, LIMITED, UNAVAILABLE = "ready", "logged_out", "limited", "unavailable"
#: A video job the bridge no longer holds (``/video/*`` answered 404: a bridge restart, or acknowledged or expired);
#: the bridge client raises it as its own ``local_ai/bridge.LOST``, the same value.
LOST = "lost"
START_COMMAND = "docker compose -f local_ai/compose.yml up -d"
#: An Ollama server's own refusals (``back/local_ai/ollama.py``); its ``detail`` names the model.
MISSING_MODEL, NO_TOOLS, TIMEOUT = "missing_model", "no_tools", "timeout"
#: A picture sent to a model its server says cannot see one.
NO_VISION = "no_vision"
#: The model answered nothing the agent could use, twice (``agent_v2.model.AnsweringLlm``): most often one too small
#: to drive the agent's tools.
NO_ANSWER = "no_answer"

class SubscriptionError(LLMUnavailableError):
    """A subscription could not answer: ``code`` is the bridge's (``logged_out``, ``limited``,
    ``unavailable``, ``bad_request``, ``failed``); ``user_message`` the line the user reads.
    Never retried, never hidden behind a generic failure (module docstring). ``provider`` is a registry key
    (``local_ai_contracts.PROVIDERS``); any other is a programming error and raises ``ValueError``."""

    def __init__(self, provider: str, code: str, detail: Optional[str] = None,
                 resets_at: Optional[str] = None) -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"Unknown local subscription provider {provider!r}; known: {', '.join(PROVIDERS)}")
        super().__init__(f"{provider} subscription: {code}" + (f": {detail}" if detail else ""))
        self.provider = provider
        self.code = code
        self.detail = detail
        self.resets_at = resets_at

    @property
    def user_message(self) -> str:
        if self.provider == "ollama":
            return ollama_line(self.code, self.detail)
        return error_line(self.provider, self.code, self.resets_at)


def _when(resets_at: Optional[str]) -> Optional[str]:
    if not resets_at:
        return None
    try:
        at = datetime.fromisoformat(resets_at.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None
    return f"{at:%H:%M} UTC" if at - datetime.now(timezone.utc) < _DAY else f"{at:%b %d, %H:%M} UTC"


_DAY = datetime(2000, 1, 2) - datetime(2000, 1, 1)


def ollama_line(code: str, model: Optional[str] = None) -> str:
    """What the user reads when their Ollama server cannot answer (``model``: the one it was asked for)."""
    model = model or "This model"
    if code == UNAVAILABLE:
        return ("Your Ollama server isn't answering. Start it, or check its address under Settings → General, "
                "then send again.")
    if code == LOGGED_OUT:
        return "Your Ollama server refused the API key. Check it under Settings → General, then send again."
    if code == MISSING_MODEL:
        return f"{model} isn't on your Ollama server. Pull it there or pick another model, then send again."
    if code == NO_TOOLS:
        return (f"{model} can't call tools, so it can't run the Postory Agent. Turn on a model with tool support "
                "under Settings → General.")
    if code == NO_VISION:
        return (f"{model} can't read pictures. Turn on a model with vision under Settings → General, or send it "
                "without the picture.")
    if code == TIMEOUT:
        return "Your Ollama model didn't answer in time. A smaller model answers faster. Please try again."
    if code == NO_ANSWER:
        return ("Your Ollama model gave no answer the Postory Agent could use. Small models often can't run it: turn "
                "on a larger one (8B or more) under Settings → General, then send again.")
    return "Your Ollama model couldn't answer. Please try again."


def error_line(provider: str, code: str, resets_at: Optional[str] = None) -> str:
    """What the user reads when ``provider``'s subscription cannot answer."""
    if provider == "ollama":
        return ollama_line(code)
    name = f"{NAMES.get(provider, provider)} subscription"
    if code == LOGGED_OUT:
        return f"Your {name} isn't logged in. Connect your account under Settings → General or in the model menu, then send again."
    if code == LIMITED:
        when = _when(resets_at)
        return (f"Your {name} usage limit is reached" + (f" until {when}" if when else "")
                + ". Pick an API model, try again later, or reconnect another account under Settings → General.")
    if code == UNAVAILABLE:
        return f"The local AI service isn't running. Start it with `{START_COMMAND}`, then send again."
    if code == LOST:
        return "The local AI service restarted and lost this video. Please make it again."
    return f"Your {name} couldn't answer. Please try again."


