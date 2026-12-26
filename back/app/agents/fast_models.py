"""The graph's fast router/planner model and the chat agent's model, as ADK model
objects. Split out of ``model_config`` at its seam (the config cache grew
it past the file cap); ``model_config`` re-exports both, and every caller imports them
from there."""

from google.adk.models.lite_llm import LiteLlm

from app.agents.gemini_direct import direct_gemini
from app.agents.model_config import claude_model
from app.agents.retrying_llm import RetryingLiteLlm
from app.agents.route_args import ANTHROPIC_ROUTE_PREFIX, FAST_CACHE_TTL, _openrouter_args
from app.agents.shared.constants import (
    CHAT_AGENT_EFFORT,
    CHAT_AGENT_MODEL,
    FAST_MODEL,
    FAST_MODEL_EFFORT,
)


#: A router/planner call's own deadline on each route, under the global 60 s: they answer
#: in about 4 s (p50), 10 s (p95), 23 s at most, so a
#: connection the provider leaves hanging is cut at 30 s and retried, not held 60 s (local
#: 11-28: a post_planner call hung 60 s, its retry answered in 4 s; the turn took 74 s).
FAST_TIMEOUT_S = 30.0


def fast_model(
    model: str = FAST_MODEL, *, effort: str = FAST_MODEL_EFFORT, tier: str = "fast",
    cls: type[RetryingLiteLlm] = RetryingLiteLlm,
) -> LiteLlm:
    """The graph's fast router/planner model, as an ADK model object.

    `FAST_MODEL` is Claude Haiku 5.5 at ``effort`` (the planners' `FAST_MODEL_EFFORT`,
    the router's `ROUTER_MODEL_EFFORT`), built as any Claude model the system chose
    (`model_config.claude_model`), its prompt cached for 5 minutes (``FAST_CACHE_TTL``).
    Any other model string runs as given through OpenRouter, with no reasoning body.
    `FAST_MODEL` stays a string for tracking and tests; every Agent gets a
    fresh-or-shared LiteLlm from here (a `RetryingLiteLlm`). ``tier``: its calls' tier on a local
    subscription (`services/llm/local_ai`): fast, the thread planner's writing. ``cls``: the class it is built as.
    """
    if model.startswith(ANTHROPIC_ROUTE_PREFIX):
        return claude_model(
            model[len(ANTHROPIC_ROUTE_PREFIX):], effort, cache_ttl=FAST_CACHE_TTL, timeout=FAST_TIMEOUT_S, tier=tier,
            cls=cls,
        )
    return cls(model=model, timeout=FAST_TIMEOUT_S, tier=tier, **_openrouter_args(model))


def chat_agent_model(effort: str = CHAT_AGENT_EFFORT) -> RetryingLiteLlm:
    """The intent router's model (the agents that talk to the user run on the turn's own model:
    `model_config.chat_model_for`; the memory summary on `fast_model`):
    `CHAT_AGENT_MODEL` (Gemini Helium) at ``effort`` (`CHAT_AGENT_EFFORT`; the router's
    `ROUTER_MODEL_EFFORT`). Each call goes first to the direct Gemini
    API (`gemini_direct`) when ``GEMINI_API_KEY`` is set, then to Helium on
    OpenRouter — the same model on a second route; no other
    model ("…"). The OpenRouter route's transient error
    still gets its one same-route retry. On a local subscription (`services/llm/local_ai`) its calls take the
    fast tier: the chat one is the picked model's."""
    return RetryingLiteLlm(
        CHAT_AGENT_MODEL,
        tier="fast",
        extra_body={"reasoning": {"effort": effort}},
        failover=False,
        direct=direct_gemini(effort, CHAT_AGENT_MODEL.rsplit("/", 1)[-1]),
        **_openrouter_args(CHAT_AGENT_MODEL),
    )
