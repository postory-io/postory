"""Product analytics $ai_generation tracking for chat-agent model calls.

Every chat-agent model call runs through LiteLLM — on OpenRouter, or a direct API
first (`direct_routes`, `gemini_direct`) — so this is the only place chat spend is
reported. ``$ai_provider`` is the route that answered (``anthropic`` for a native
Claude route, ``google`` for the direct Gemini API, or ``openrouter``), read from the
``llm_route`` `RetryingLiteLlm` stamps on each response, and ``$ai_latency`` the model call's own duration, stamped
there too (``llm_latency_ms``). Until 2026-10-30 it was the gap since the previous
usage event: a tool, a source extraction or a parallel sibling's finish counted as
the call (a YouTube planner at 29.5 s, of which 27.4 s was extraction). It used to skip everything non-Google "for the
LiteLLM callback": no such callback is registered anywhere in this repo, so those
calls (every Anthropic/OpenAI/xAI writer, and the consultant on a picked model)
were simply never tracked. Since 2026-09-06 every usage-bearing event is counted
here, once.
"""

import logging
from uuid import UUID


from app.agents.gemini_direct import FALLBACK_METADATA_KEY, route_model_id
from app.agents.shared.constants import FAST_MODEL, ROUTER_MODEL_NAME
from app.agents.shared.llm_usage import cache_write_tokens
from app.services import analytics
from app.services.analytics import with_internal_flag

logger = logging.getLogger(__name__)

# The transport half of a litellm model string. It is ours, not the model's
# identity — product analytics groups on the vendor path ("google/gemini-3.5-flash-lite") or,
# for Claude, the model ("claude-sonnet-5-6"; "claude-sonnet-5.6" via OpenRouter).
_OPENROUTER_PREFIX = "openrouter/"
_ANTHROPIC_PREFIX = "anthropic/"
_OPENAI_DIRECT_PREFIX = "openai/"
_GEMINI_DIRECT_PREFIX = "gemini/"

# USD per million tokens (input, cache read, output) of the Claude models the chat
# runs on — Anthropic list prices (Haiku's up to 100K prompt tokens). Keyed by the
# model id with dots as dashes. A model not listed gets no cost property.
_PRICES_PER_MTOK = {
    "claude-sonnet-5-6": (2.00, 0.10, 10.00),
    "claude-opus-5-6": (4.00, 0.20, 20.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.50),
}

# Graph LLM nodes that ALWAYS run on the fast model (routers, planners, the
# planners). Everything else with usage_metadata is either an agent on the turn's model
# (`agent_turn_model.TALKING_AUTHORS`) or a writer_<slug> looked up in the model config.
_GRAPH_FAST_MODEL_AUTHORS = {
    "post_planner",
    "edit_planner",
    "thread_planner",
    "thread_renumberer",
    "manage_planner",
    "schedule_planner",
    "image_planner",
    "manager",
}

# The Studio intent router runs on its own model and effort (constants.ROUTER_MODEL_NAME).
_GRAPH_ROUTER_MODEL_AUTHORS = {"intent_router"}



def model_id(litellm_model: str) -> str:
    """A litellm model string (or a response's model) as the model id product analytics
    groups on: the transport prefixes stripped."""
    for prefix in (_OPENROUTER_PREFIX, _ANTHROPIC_PREFIX, _GEMINI_DIRECT_PREFIX):
        if litellm_model.startswith(prefix):
            litellm_model = litellm_model[len(prefix):]
    return litellm_model


def _provider(route: str | None) -> str:
    """``anthropic`` for a native Claude route, ``google`` for the direct Gemini API (`gemini_direct`),
    ``openai`` for an OpenAI route (`llm/openrouter_standin`), ``openrouter`` for the rest."""
    route = route or ""
    if route.startswith(_ANTHROPIC_PREFIX):
        return "anthropic"
    if route.startswith(_GEMINI_DIRECT_PREFIX):
        return "google"
    return "openai" if route.startswith(_OPENAI_DIRECT_PREFIX) else "openrouter"


def _cost_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int):
    prices = _PRICES_PER_MTOK.get(model.replace(".", "-"))
    if prices is None:
        return None
    price_in, price_cached, price_out = prices
    fresh = max(input_tokens - cached_tokens, 0)
    return round(
        (fresh * price_in + cached_tokens * price_cached + output_tokens * price_out) / 1e6, 8
    )


def _config_model_id(slug: str) -> str:
    """The model id behind an `ai_models` slug, via the real routing rule."""
    from app.agents.model_config import _build_litellm_model, _get_config

    config = _get_config(slug)
    return model_id(
        _build_litellm_model(
            config["provider"], config.get("api_name") or "unknown-model"
        )
    )


def _writer_slug(agent_name: str) -> str:
    """`writer_<safe_slug>` node name -> the real `ai_models.slug`.

    Delegates to the writers module, which owns both directions of the mangling
    (the node name folds '-' AND '.' into '_', so a plain '_'->'-' remap loses
    dotted slugs and drops their spend). Analytics may never break a chat turn,
    hence the fallback.
    """
    try:
        from app.agents.graph.pipeline.writers import slug_from_writer_name
        return slug_from_writer_name(agent_name)
    except Exception:
        logger.debug("[TRACKING] writer slug resolution failed", exc_info=True)
        return agent_name.replace("writer_", "", 1).replace("_", "-")


def _latency_properties(meta: dict) -> dict:
    """Product analytics' latency properties, in seconds, from the stamp `RetryingLiteLlm`
    puts on each response."""
    props = {}
    for key, prop in (("llm_latency_ms", "$ai_latency"), ("llm_route_latency_ms", "llm_route_latency")):
        value = meta.get(key)
        if isinstance(value, (int, float)):
            props[prop] = value / 1000
    return props


def track_generation(
    user_id: UUID,
    session_id: str,
    event,
    selected_model_slug: str | None = None,
) -> None:
    """Send a $ai_generation event to product analytics for one model call.

    ``$ai_latency`` (seconds) is the call's own duration, retries and failover
    included; ``llm_route_latency`` the answering route's attempt alone. Both are
    left out when the response carries no stamp (a model outside `RetryingLiteLlm`):
    no number beats a wrong one.

    ``selected_model_slug`` is the turn's model — only consulted for the agents that run on it
    (`agent_turn_model.TALKING_AUTHORS`), when the response names no model of its own."""
    if not analytics.enabled():
        return
    if not event.usage_metadata:
        return

    usage = event.usage_metadata
    agent_name = event.author or "unknown"

    # ADK reports the model that actually answered, including failover, and
    # `RetryingLiteLlm` the route (with its transport prefix) and key. Older events
    # may omit them, in which case resolve from the graph author as before.
    meta = getattr(event, "custom_metadata", None) or {}
    route = meta.get("llm_route")
    actual_model = getattr(event, "model_version", None)
    if agent_name in _GRAPH_ROUTER_MODEL_AUTHORS:
        configured = ROUTER_MODEL_NAME
    elif agent_name in _GRAPH_FAST_MODEL_AUTHORS:
        configured = FAST_MODEL
    else:
        configured = None
    if route and route.startswith(_GEMINI_DIRECT_PREFIX):
        # The Gemini API names the bare model ("gemini-helium"): grouped with the same
        # model on OpenRouter ("google/gemini-helium").
        model = model_id(route_model_id(route))
    elif actual_model:
        model = model_id(actual_model)
    elif configured:
        model = model_id(configured)
    else:
        # Writer agents: look up model from DB config. Losing the model name is
        # acceptable; losing the spend record is not.
        from app.services.agent_turn_model import TALKING_AUTHORS

        slug = (selected_model_slug or agent_name) if agent_name in TALKING_AUTHORS else _writer_slug(agent_name)
        try:
            model = _config_model_id(slug)
        except Exception:
            model = slug
    provider = _provider(route or configured)

    # Extract output text if available
    output_text = None
    if event.content and event.content.parts:
        text_parts = [
            p.text for p in event.content.parts
            if hasattr(p, "text") and p.text and not getattr(p, "thought", False)
        ]
        if text_parts:
            output_text = "\n".join(text_parts)

    input_tokens = getattr(usage, "prompt_token_count", 0) or 0
    output_tokens = getattr(usage, "candidates_token_count", 0) or 0
    cached_tokens = getattr(usage, "cached_content_token_count", 0) or 0
    cache_write = cache_write_tokens(event)
    cost = _cost_usd(model, input_tokens, cached_tokens, output_tokens)

    try:
        analytics.send(
            distinct_id=str(user_id),
            event="$ai_generation",
            properties=with_internal_flag(user_id, {
                "$ai_model": model,
                "$ai_provider": provider,
                "$ai_input_tokens": input_tokens,
                "$ai_output_tokens": output_tokens,
                "$ai_cache_read_input_tokens": cached_tokens,
                "$ai_cache_creation_input_tokens": cache_write,
                **({"$ai_total_cost_usd": cost} if cost is not None else {}),
                **({"llm_key": meta["llm_key"]} if meta.get("llm_key") else {}),
                **({"llm_fallback": meta[FALLBACK_METADATA_KEY]} if meta.get(FALLBACK_METADATA_KEY) else {}),
                **_latency_properties(meta),
                "$ai_is_error": False,
                "$ai_trace_id": session_id,
                "agent_name": agent_name,
                "session_id": session_id,
            }),
        )
    except Exception:
        logger.debug("[RUNNER] Failed to send the $ai_generation analytics event", exc_info=True)
