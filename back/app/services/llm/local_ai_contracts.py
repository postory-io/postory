"""Stable execution source and receipt identifiers, readable without the development adapter.

:data:`PROVIDERS` is the one registry of local subscription providers: static, data only, so historical readers,
refusals and schemas work with the mode off or the adapter absent. Every other provider table here derives from it;
a new provider is one row (the bridge's ``local_ai/bridge/providers.py`` names the same keys and capabilities,
``tests/unit/agents/test_local_ai_upkeep.py`` holds them together)."""
from dataclasses import dataclass
from typing import Literal, Optional

CHAT, SEARCH, IMAGE, VIDEO = "chat", "search", "image", "video"
BRIDGE, OLLAMA = "bridge", "ollama"
CAPABILITIES = (CHAT, SEARCH, IMAGE, VIDEO)


@dataclass(frozen=True)
class ProviderSpec:
    #: Its id on the bridge's wire, in stored receipts and in ``local_subscriptions``.
    key: str
    #: Its name for people ("Your Claude subscription …").
    name: str
    #: What it does for Postory, a subset of :data:`CAPABILITIES`.
    capabilities: tuple[str, ...]
    #: Its chat model rows (``back/local_ai/catalogue.ROWS``), the first its receipt slug; kept after a row retires.
    chat_slugs: tuple[str, ...] = ()
    #: Its picture models (``services/images/models.SUBSCRIPTION_IMAGE_MODELS`` builds each).
    image_models: tuple[str, ...] = ()
    #: Its video models (``services/videos/models.SUBSCRIPTION_VIDEO_MODELS`` builds each from its facts there).
    video_models: tuple[str, ...] = ()
    #: What turning it on gives, said in Settings: its uses, how it is reached and the plan it needs.
    description: str = ""
    #: How its calls are made: ``bridge`` (the CLI container, ``local_ai/README.md``) or ``ollama`` (an Ollama
    #: server's own HTTP API, ``back/local_ai/ollama.py``). Only bridge providers are the bridge's registry.
    transport: str = BRIDGE

    def __post_init__(self) -> None:
        unknown = set(self.capabilities) - set(CAPABILITIES)
        if unknown:
            raise ValueError(f"{self.key}: unknown capabilities {sorted(unknown)}")
        for capability, ids in ((CHAT, self.chat_slugs), (IMAGE, self.image_models), (VIDEO, self.video_models)):
            if bool(ids) != (capability in self.capabilities):
                raise ValueError(f"{self.key}: {capability} in capabilities needs its model ids, and only then")

    @property
    def source(self) -> str:
        """Its ``ai_source`` value."""
        return f"{self.key}_subscription"

    @property
    def model_prefix(self) -> Optional[str]:
        """A server provider's model rows are the models its server has, each ``<prefix><model name>``
        (``ollama-subscription-qwen3:14b``); None for a bridge provider, whose rows are fixed."""
        return f"{self.chat_slugs[0]}-" if self.transport != BRIDGE else None


PROVIDERS: dict[str, ProviderSpec] = {spec.key: spec for spec in (
    ProviderSpec("claude", "Claude", (CHAT, SEARCH), chat_slugs=("claude-subscription", "claude-subscription-sonnet"),
                 description="Chat, post writing and web search with Claude Opus, Sonnet and Haiku, through Claude "
                             "Code. Needs Claude Pro or Max."),
    ProviderSpec("codex", "Codex", (CHAT, SEARCH, IMAGE), chat_slugs=("codex-subscription", "codex-subscription-astra"),
                 image_models=("codex-subscription-image",),
                 description="Chat, post writing, web search and ChatGPT Images, through OpenAI Codex. "
                             "Needs ChatGPT Plus or Pro."),
    # Grok's CLI has no web search we can drive: a chat on it searches nothing (tools/web_search says so).
    ProviderSpec("grok", "Grok", (CHAT, IMAGE, VIDEO), chat_slugs=("grok-subscription",),
                 image_models=("grok-subscription-image",), video_models=("grok-subscription-video",),
                 description="Chat, post writing, Grok Imagine pictures and video, through Grok Build. No web search. "
                             "Needs SuperGrok or X Premium+."),
    # Google's official Antigravity CLI on a Google AI plan; no web search either.
    ProviderSpec("gemini", "Gemini", (CHAT, IMAGE), chat_slugs=("gemini-subscription", "gemini-subscription-neon",
                                                              "gemini-subscription-carbon"),
                 image_models=("gemini-subscription-image",),
                 description="Chat, post writing and Nano Banana pictures, through Google Antigravity. No web search. "
                             "Needs a Google AI plan."),
    # Models an Ollama server runs, on this computer or another one; Ollama's cloud is not offered in v1
    # (its API has no structured outputs, which post writing needs).
    ProviderSpec("ollama", "Ollama", (CHAT,), chat_slugs=("ollama-subscription",), transport=OLLAMA,
                 description="Chat, post writing and editing on the models your own Ollama server runs, on this "
                             "computer or another one. Text only; the agent needs a model with tools."),
)}
#: A whole operation's deadline on a server provider's model (an MCP or API format_post): its model's cold load into
#: memory plus the writing tier's own deadline (``back/local_ai/ollama.TIER_TIMEOUT_S``), past the 30 s an API model
#: gets.
SERVER_CALL_BUDGET_S = 300.0


def call_budget(ai_source: Optional[str], default: float) -> float:
    """An operation's deadline for ``ai_source``: :data:`SERVER_CALL_BUDGET_S` on a server provider, else ``default``."""
    engine = SOURCES.get(ai_source or "") if isinstance(ai_source, str) else None
    spec = PROVIDERS.get(engine or "")
    return max(default, SERVER_CALL_BUDGET_S) if spec is not None and spec.transport != BRIDGE else default


#: The providers the CLI bridge serves (``local_ai/bridge/providers.py`` names the same).
BRIDGE_PROVIDERS = tuple(key for key, spec in PROVIDERS.items() if spec.transport == BRIDGE)

API = "api"
AiSource = Literal[(API, *(spec.source for spec in PROVIDERS.values()))]  # type: ignore[valid-type]
#: ``ai_source`` → its engine (``"api"`` or a provider key).
SOURCES = {API: API, **{spec.source: key for key, spec in PROVIDERS.items()}}
#: A chat-capable provider → its receipt slug (the model an assistant request it answered is stored under).
SLUGS = {key: spec.chat_slugs[0] for key, spec in PROVIDERS.items() if CHAT in spec.capabilities}
#: A subscription picture model id → its provider.
SUBSCRIPTION_IMAGE_MODELS = {mid: key for key, spec in PROVIDERS.items() for mid in spec.image_models}
#: A subscription video model id → its provider.
SUBSCRIPTION_VIDEO_MODELS = {mid: key for key, spec in PROVIDERS.items() for mid in spec.video_models}


class _ProviderOf(dict):
    """Every subscription model id (chat slug, picture or video model) → its provider: the fixed ids, and a server
    provider's ``<prefix><model name>`` (``ProviderSpec.model_prefix``)."""

    def _server(self, slug):
        if isinstance(slug, str):
            for key, spec in PROVIDERS.items():
                prefix = spec.model_prefix
                if prefix and slug.startswith(prefix) and len(slug) > len(prefix):
                    return key
        return None

    def __missing__(self, slug):
        key = self._server(slug)
        if key is None:
            raise KeyError(slug)
        return key

    def __contains__(self, slug):
        return dict.__contains__(self, slug) or self._server(slug) is not None

    def get(self, slug, default=None):
        return dict.get(self, slug) or self._server(slug) or default


#: Every subscription model id (chat slug, picture or video model) → its provider.
PROVIDER_OF = _ProviderOf({**{slug: key for key, spec in PROVIDERS.items() for slug in spec.chat_slugs},
                           **SUBSCRIPTION_IMAGE_MODELS, **SUBSCRIPTION_VIDEO_MODELS})


def server_model_of(slug: Optional[str]) -> Optional[str]:
    """The model name a server provider's row runs (``ollama-subscription-qwen3:14b`` → ``qwen3:14b``); None for
    any other id."""
    key = PROVIDER_OF._server(slug)
    return slug[len(PROVIDERS[key].model_prefix):] if key else None
ROW_PROVIDER = "local_ai"
ROUTE_PREFIX = "local_ai/"
IMAGE_FAILURES = {"logged_out": "subscription_logged_out", "limited": "subscription_limited",
                  "unavailable": "subscription_unavailable"}
#: A subscription video's failure codes (``video_generations.error_code``) by the bridge's: the picture's, and a job
#: the bridge no longer holds (a bridge restart). Any other refusal of the bridge's is ``provider_failed``.
VIDEO_FAILURES = {**IMAGE_FAILURES, "lost": "subscription_lost"}


def engine_of(slug):
    return PROVIDER_OF.get(slug, API) if slug else API


def source_of(model_id: Optional[str]) -> str:
    """The ``ai_source`` a model id runs on: its provider's for a subscription model, else ``"api"``."""
    provider = PROVIDER_OF.get(model_id or "")
    return PROVIDERS[provider].source if provider else API


def provider_of_image(model_id: Optional[str]) -> Optional[str]:
    """The provider that draws a subscription picture model; None for an API model or any other id."""
    return SUBSCRIPTION_IMAGE_MODELS.get(model_id or "")


def provider_of_video(model_id: Optional[str]) -> Optional[str]:
    """The provider that makes a subscription video model; None for an API model or any other id."""
    return SUBSCRIPTION_VIDEO_MODELS.get(model_id or "")
