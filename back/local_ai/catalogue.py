"""Virtual subscription catalogue and state labels."""
import time
from dataclasses import dataclass
from typing import Optional
from app.services.llm import local_ai_errors
from app.services.llm.local_ai_errors import READY, LOGGED_OUT, LIMITED, UNAVAILABLE, NAMES
from app.services.llm.local_ai_contracts import BRIDGE, OLLAMA, PROVIDERS, ROW_PROVIDER, server_model_of
from app.services.llm.local_ai_access import allowed_providers, current_ollama
STATUS_TTL_S = 5.0
_STATUS = {}

@dataclass(frozen=True)
class Row:
    """One subscription model row of the catalogue: its model runs the chat and writes the posts, on ``medium``
    effort; the provider's fast tier does the helpers' work."""

    slug: str
    provider: str
    #: The bridge's name for its model (``local_ai/bridge/common.py`` ``WRITERS``); None, the provider's own.
    writer: Optional[str]
    #: Its name in a model menu, under the subscription's header: the model that writes.
    name: str
    #: Its line there: who does the user's work and who helps.
    description: str
    #: Its calls' reasoning effort; None on an Ollama server, whose models take their own.
    effort: Optional[str] = "medium"

    @property
    def label(self) -> str:
        """Its name where no header says it: a session's model, the words a chat names it by, a post's mark."""
        return f"{self.name} (Ollama)" if self.provider == OLLAMA else f"{self.name} (subscription)"


ROWS = (
    Row("claude-subscription", "claude", "opus", "Claude Opus 5.6", "Opus chats and writes, Haiku assists"),
    Row("claude-subscription-sonnet", "claude", "sonnet", "Claude Sonnet 5.6", "Sonnet chats and writes, Haiku assists"),
    Row("codex-subscription", "codex", None, "ChatGPT 6.2 Sol", "Sol chats and writes, Luna assists"),
    # Short enough to fit one line in the menu.
    Row("codex-subscription-astra", "codex", "astra", "ChatGPT 6.3 Astra", "Astra chats and writes, Luna assists"),
    Row("grok-subscription", "grok", None, "Grok 4.7", "Grok 4.7 chats and writes, Fast assists",
        effort="low"),  # as its API row: at medium it thinks for a minute over one short post
    Row("gemini-subscription", "gemini", None, "Gemini Helium", "Helium chats and writes, Helium Low assists"),
    # Google AI Pro's further models.
    Row("gemini-subscription-neon", "gemini", "neon", "Gemini 4 Neon", "Neon chats and writes, Helium assists"),
    Row("gemini-subscription-carbon", "gemini", "carbon", "Gemini 4 Carbon", "Carbon chats and writes, Helium assists"),
)
ROW_OF = {row.slug: row for row in ROWS}


def _section_message(state: str, resets_at: Optional[str], provider: str = "") -> Optional[str]:
    if provider == OLLAMA:
        return {LOGGED_OUT: "The API key was refused.", UNAVAILABLE: "Your Ollama server isn't answering."}.get(state)
    if state == LOGGED_OUT:
        return "Not logged in."
    if state == LIMITED:
        when = local_ai_errors._when(resets_at)
        return f"Usage limit reached until {when}." if when else "Usage limit reached."
    if state == UNAVAILABLE:
        return "The local AI service isn't running."
    return None


def sections() -> list[dict]:
    """``model_sections`` of ``/api/references``: one per subscription with its state; [] when off."""
    out = []
    for name in allowed_providers():
        row = status().get(name) or {}
        state = row.get("state") if row.get("state") in (READY, LOGGED_OUT, LIMITED, UNAVAILABLE) else UNAVAILABLE
        resets_at = row.get("resets_at") if state == LIMITED else None
        bridge = PROVIDERS[name].transport == BRIDGE
        out.append({
            "key": name, "title": f"{NAMES[name]} subscription" if bridge else NAMES[name], "state": state,
            "message": _section_message(state, resets_at, name),
            "resets_at": resets_at, "transport": PROVIDERS[name].transport,
        })
    return out


def ollama_rows() -> list[Row]:
    """The models the user turned on on their Ollama server, as menu rows (``ollama-subscription-<model>``)."""
    config = current_ollama()
    if not config:
        return []
    prefix = PROVIDERS[OLLAMA].model_prefix
    return [Row(f"{prefix}{model}", OLLAMA, model, model, "On your Ollama server", effort=None) for model in config["models"]]


def _rows() -> list[Row]:
    return [row for row in ROWS if row.provider in allowed_providers()] + ollama_rows()


# --------------------------------------------------------------------------- #
# The catalogue
# --------------------------------------------------------------------------- #
def virtual_rows() -> list[dict]:
    """The subscription rows ``reference.get_all_references`` lists after the DB's; [] when off."""
    return [
        {"id": -1 - i, "name": row.label, "menu_name": row.name, "slug": row.slug, "description": row.description,
         "version": None, "is_disabled": False, "provider": ROW_PROVIDER, "api_name": row.provider,
         "order": 10_000 + i, "section": row.provider}
        for i, row in enumerate(_rows())
    ]


def gone_rows() -> set[str]:
    """The Ollama rows whose model the server no longer has: each is off on its own row (the server down or its key
    refused is the whole section's state). Blocking (a status read, cached): never on the event loop —
    ``virtual_rows`` stays free of it for the request paths that validate a choice."""
    rows = ollama_rows()
    if not rows:
        return set()
    from local_ai import ollama
    now = ollama.status(current_ollama())
    return {row.slug for row in rows if row.writer not in now["models"]} if now["state"] == READY else set()


def model_configs() -> dict[str, dict]:
    """The worker registry's virtual entries (``model_config._load_configs_from_db``), named by their labels
    (the words a chat names one by, a turn's model); {} when off."""
    return {row.slug: {"provider": ROW_PROVIDER, "api_name": row.provider, "reasoning_effort": row.effort,
                       "name": row.label} for row in _rows()}


def name_of(slug: str) -> Optional[str]:
    row = ROW_OF.get(slug)
    if row is None and (model := server_model_of(slug)):
        return Row(slug, OLLAMA, model, model, "").label
    return row.label if row else None


def writer_of(slug: Optional[str]) -> Optional[str]:
    """The bridge's name for a subscription row's model (None: the provider's own, and for any other slug); for an Ollama
    row, the model it runs (every tier of its turn runs that one model)."""
    row = ROW_OF.get(slug or "")
    return row.writer if row else server_model_of(slug)



def forget_status() -> None:
    _STATUS.clear()
    from local_ai import ollama
    ollama.forget_status()


def status() -> dict[str, dict]:
    """``{provider: {state, resets_at, detail, account}}``; {} when off. Never raises: a bridge
    that does not answer is every provider ``unavailable``. Blocking (a short HTTP read when stale)."""
    allowed = allowed_providers()
    bridged = tuple(p for p in allowed if PROVIDERS[p].transport == BRIDGE)
    states: dict[str, dict] = {}
    if bridged:
        at, cached = _STATUS.get(bridged, (0.0, {}))
        if cached and time.monotonic() - at < STATUS_TTL_S:
            states.update(cached)
        else:
            from local_ai import bridge
            read = bridge.status()
            _STATUS[bridged] = (time.monotonic(), read)
            states.update(read)
    if OLLAMA in allowed:
        from local_ai import ollama
        states[OLLAMA] = ollama.status(current_ollama())
    return states
