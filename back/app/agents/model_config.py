"""Model configuration for multi-model post generation.

Loads model configs (provider, api_name) from the ai_models DB table. Every row runs
through LiteLLM on OpenRouter (``OPENROUTER_API_KEY``): ``openrouter/<provider>/<api_name>``.
A Claude row (``anthropic``) is built by `claude_model`, whose routes
`services/llm/direct_routes` may start before OpenRouter (`RetryingLiteLlm` walks them per call).

Provider-specific routing logic (reasoning effort) stays in code; model identity
(which API to call) lives in the DB.
"""

import asyncio
import hashlib
import json
import logging
import random
import time
from typing import Optional

import litellm
from google.adk.models.lite_llm import LiteLlm

from app.agents.gemini_direct import DIRECT_ROUTE_PREFIX, direct_gemini
from app.agents.retrying_llm import RetryingLiteLlm
from app.agents.route_args import (  # noqa: F401 — re-exported: the route arguments' old home
    ANTHROPIC_ROUTE_PREFIX, FAST_CACHE_TTL, OPENROUTER_MAX_OUTPUT_TOKENS, OPENROUTER_ROUTE_PREFIX,
    _openrouter_args, _prefix_cache_args, with_last_message_cache,
)
from app.services.llm import direct_routes, local_ai
from app.services.llm.chat_default import default_chat_model_slug
from app.services.llm.openrouter import openrouter_claude_id

logger = logging.getLogger(__name__)

# Global timeout for all LiteLLM calls — prevents a single slow
# model from hanging the entire parallel generation run.
litellm.request_timeout = 60  # seconds

# Providers that need reasoning disabled (they have it ON by default on OpenRouter)
_REASONING_OFF_PROVIDERS = {"openai", "moonshotai"}
_REASONING_ON_PROVIDERS: set[str] = set()
# Providers that run with minimal reasoning effort (fast, but not fully off).
# A row's own ai_models.reasoning_effort wins over these defaults.
_REASONING_MINIMAL_PROVIDERS = {"x-ai"}
# Providers that run with LOW reasoning effort. Gemini 3 cannot disable thinking
# at all, so LOW is its floor — this is the OpenRouter spelling of the
# `thinking_level="LOW"` the native path used to pass for google rows.
_REASONING_LOW_PROVIDERS = {"google"}

# The effort ladder the OpenRouter unified reasoning API accepts. The
# `ai_models.reasoning_effort` column must hold one of these (or NULL for the
# provider's lowest); anything else is ignored with a warning rather than
# risking a 400 on every writer call. This is a coarse gate, not per-provider
# validation — e.g. GPT-5.6 took none/low/medium/high/xhigh/max (default
# medium) but NOT "minimal", which is x-ai/older-GPT vocabulary. The `chatgpt`
# catalogue row sets "medium".
_VALID_EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
# The efforts Claude takes (its ``output_config.effort``). Sonnet/Haiku 5.5 cannot turn
# thinking off, so "none"/"minimal" are not sent: the model's own default runs.
_CLAUDE_EFFORTS = {"low", "medium", "high", "xhigh", "max"}

CLAUDE_PROVIDER = direct_routes.CLAUDE_PROVIDER
#: A Google row is called on the Gemini API first, when its key is set (`gemini_direct`).
GOOGLE_PROVIDER = "google"

# Cached model configs loaded from DB, swapped whole on each load:
# slug -> {"provider": ..., "api_name": ..., "reasoning_effort": ... | None}
_model_configs: dict[str, dict[str, str]] = {}
_configs_loaded = False
# The rows' hash: agent_runner.get_runner keeps its runners only while it holds.
_configs_generation: Optional[str] = None
_loaded_at = 0.0
#: Rows are re-read after this: a model switched off leaves a turn worker within it.
CONFIG_TTL_S = 60.0

# The backups of a failed call: enabled catalogue rows, one of each provider, good writers at a
# middle price, so a cheap model's outage is never paid at the dearest one's.
# Order is shuffled for each failover.
FAILOVER_MODEL_SLUGS = ("sonnet", "gemini-hydrogen", "terra")


def _load_configs_from_db() -> None:
    """Load the ENABLED model configs from the ai_models table into module cache.

    ``is_disabled`` rows are excluded on purpose: this cache is the only thing
    standing between a slug and a real API call, and the slug can arrive from
    session state that predates the route-level pin (`_resolve_model_state` in
    app/services/sessions/modes.py) or from a model switched off after the
    session was created. Dropping disabled rows here makes `_get_config` treat
    them exactly like an unknown slug — fall back to the chat default
    (`chat_default.default_chat_model_slug`) —
    instead of happily billing us at the withdrawn tier's rates.

    ``is_disabled`` is Boolean NOT NULL (server_default 'false', see
    models/reference.py), so the filter drops nothing legitimate. Re-read after
    ``CONFIG_TTL_S``; a turn reads it off its loop (``refresh_model_configs``).
    """
    global _model_configs, _configs_loaded, _configs_generation, _loaded_at

    from app.database import SessionLocal

    db = SessionLocal()
    try:
        from sqlalchemy import text
        rows = db.execute(
            text(
                "SELECT slug, provider, api_name, reasoning_effort, name FROM ai_models "
                "WHERE is_disabled = false "
                "AND provider IS NOT NULL AND api_name IS NOT NULL "
                'ORDER BY "order"'
            )
        ).fetchall()
        configs: dict[str, dict[str, str]] = {}
        for row in rows:
            slug, provider, api_name, reasoning_effort, name = row
            configs[slug] = {
                "provider": provider,
                "api_name": api_name,
                "reasoning_effort": reasoning_effort,
                "name": name,
            }
        generation = hashlib.sha1(json.dumps(configs, sort_keys=True, default=str).encode()).hexdigest()
        if generation != _configs_generation:
            logger.info(f"[MODEL_CONFIG] Loaded {len(configs)} model configs from DB: {list(configs)}")
        _model_configs, _configs_generation, _configs_loaded = configs, generation, True
    except Exception:
        logger.exception("[MODEL_CONFIG] Failed to load model configs from DB")
    finally:
        _loaded_at = time.monotonic()  # a failed read too: retried after the TTL
        db.close()


def _configs_stale() -> bool:  # rows set by hand (tests: no generation) are never re-read
    return not _configs_loaded or (_configs_generation is not None and time.monotonic() - _loaded_at > CONFIG_TTL_S)


def _ensure_configs() -> None:
    """A cold cache always loads; a stale one only off an event loop (a turn refreshed it)."""
    if not _configs_loaded:
        _load_configs_from_db()
    elif _configs_stale():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            _load_configs_from_db()


async def refresh_model_configs() -> None:
    """Re-read the rows once they are older than ``CONFIG_TTL_S``, off the event loop."""
    if _configs_stale():
        from app.services.loop_safe_locks import run_off_loop  # services -> agents cycle

        await run_off_loop(_load_configs_from_db)


def model_configs_generation() -> Optional[str]:
    """The rows' hash as loaded (loading them if the cache is cold); None until a load succeeds."""
    _ensure_configs()
    return _configs_generation


def reset_model_configs() -> None:
    """Clear the cached model configs so they are reloaded from DB on next access."""
    global _model_configs, _configs_loaded, _configs_generation
    _model_configs, _configs_loaded, _configs_generation = {}, False, None
    logger.info("[MODEL_CONFIG] Model config cache cleared")


def model_configs_snapshot() -> Optional[dict[str, dict[str, str]]]:
    """The enabled rows' configs as loaded (loading them if the cache is cold), or
    None when the load failed.

    A copy: the caller compares it with a later one to learn whether a graph built
    from the earlier rows is still the graph the current rows would build
    (`agent_runner`).
    """
    _ensure_configs()
    if not _configs_loaded:
        return None
    return {slug: dict(config) for slug, config in _model_configs.items()}


def get_active_model_slugs() -> list[str]:
    """Return slugs of all enabled models (is_disabled=false) that have provider/api_name set."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        from sqlalchemy import text
        rows = db.execute(
            text(
                "SELECT slug FROM ai_models "
                "WHERE is_disabled = false "
                "AND provider IS NOT NULL "
                "AND api_name IS NOT NULL "
                "ORDER BY \"order\""
            )
        ).fetchall()
        slugs = [row[0] for row in rows]
        logger.info(f"[MODEL_CONFIG] Active model slugs: {slugs}")
        return slugs
    except Exception:
        logger.exception("[MODEL_CONFIG] Failed to load active model slugs from DB")
        return []
    finally:
        db.close()


def loaded_model_slugs() -> list[str]:
    """Slugs currently in the in-process cache, WITHOUT triggering a DB load.

    For callers that need the catalogue opportunistically on a hot path (Product analytics
    writer-node tracking) and must never open a DB session to get it.
    """
    return list(_model_configs)


def _get_config(slug: str) -> dict[str, str]:
    """Get model config for a slug, loading from DB if needed."""
    _ensure_configs()

    local_ai.validate_model(slug)
    config = local_ai.model_configs().get(slug) or _model_configs.get(slug)
    if config:
        return config
    default = default_chat_model_slug(list(_model_configs))
    config = _model_configs.get(default) if default else None
    if not config:
        raise RuntimeError(f"No model config found for slug '{slug}' or default '{default}'")
    return config


def openrouter_model(provider: str, api_name: str) -> str:
    """The OpenRouter litellm id of a row.

    The "openrouter" provider carries the full vendor path in api_name
    (e.g. "google/gemini-3.8-flash"): openrouter/{api_name}. Every other
    provider is openrouter/{provider}/{api_name}.
    """
    if provider == "openrouter":
        return f"{OPENROUTER_ROUTE_PREFIX}{api_name}"
    return f"{OPENROUTER_ROUTE_PREFIX}{provider}/{api_name}"


def _build_litellm_model(provider: str, api_name: str) -> str:
    """The litellm id a row is called by first: OpenRouter, unless `direct_routes.first_route`
    names a route before it; a subscription's own route on a local run."""
    if provider == local_ai.ROW_PROVIDER:
        return f"{local_ai.ROUTE_PREFIX}{api_name}"
    return direct_routes.first_route(provider, api_name) or openrouter_model(provider, api_name)


def _route_ids(provider: str, api_name: str) -> set[str]:
    """Every route a row's answer may be stamped with: its OpenRouter id too when it is called elsewhere first."""
    if provider == local_ai.ROW_PROVIDER:
        return {_build_litellm_model(provider, api_name)}
    ids = {_build_litellm_model(provider, api_name), openrouter_model(provider, api_name)}
    return ids | {f"{DIRECT_ROUTE_PREFIX}{api_name}"} if provider == GOOGLE_PROVIDER else ids


def _resolve_effort(slug: str, config: dict[str, str]) -> Optional[str]:
    """The effort this model's calls should carry, or None for no reasoning body.

    A per-model `ai_models.reasoning_effort` value wins; NULL (or an invalid
    value) falls back to the provider's lowest supported effort — which is
    exactly the pre-column behavior.
    """
    effort = config.get("reasoning_effort")
    if effort is not None and effort not in _VALID_EFFORTS:
        logger.warning(
            "[MODEL_CONFIG] ai_models.%s has invalid reasoning_effort %r — "
            "expected one of %s; using the provider default",
            slug, effort, sorted(_VALID_EFFORTS),
        )
        effort = None
    if effort is not None:
        return effort

    provider = config["provider"]
    if provider in _REASONING_OFF_PROVIDERS:
        return "none"
    # Minimal reasoning effort (x-ai/Grok).
    if provider in _REASONING_MINIMAL_PROVIDERS:
        return "minimal"
    # Gemini's floor — it cannot think less than LOW.
    if provider in _REASONING_LOW_PROVIDERS:
        return "low"
    return None


def claude_model(
    api_name: str, effort: Optional[str], *, user_picked: bool = False, cache_ttl: Optional[str] = None,
    timeout: Optional[float] = None, tier: Optional[str] = None, cls: type[RetryingLiteLlm] = RetryingLiteLlm,
    failover: bool = True, same_twin: bool = False,
) -> RetryingLiteLlm:
    """A Claude model: a row's ``api_name`` (``claude-sonnet-5.6``) or a native id
    (``claude-haiku-5-5``, `fast_model`) at ``effort``.

    Built by `direct_routes.claude_model` where it has routes before OpenRouter
    (``user_picked``: the chat model a user picked, which they may treat apart from a
    system-chosen agent; ``same_twin``: the agent that talks to the user keeps its Claude on
    every route, picked or not); else on OpenRouter (``openrouter/anthropic/<id>``,
    `openrouter_claude_id`) with its effort as OpenRouter's ``extra_body.reasoning``, its
    system prompt cached by mark (``cache_ttl``). No ``temperature``/``top_p``/``top_k``
    and no forced ``tool_choice``: Claude Sonnet 5.5 and later answer those with a 400.
    """
    if effort is not None and effort not in _CLAUDE_EFFORTS:
        logger.warning(
            "[MODEL_CONFIG] effort %r is not a Claude effort %s; using the model default",
            effort, sorted(_CLAUDE_EFFORTS),
        )
        effort = None
    built = direct_routes.claude_model(
        api_name, effort, user_picked=user_picked, cache_ttl=cache_ttl, timeout=timeout, tier=tier,
        cls=cls, failover=failover, same_twin=same_twin,
    )
    if built is not None:
        return built
    route = f"{OPENROUTER_ROUTE_PREFIX}{openrouter_claude_id(api_name)}"
    args: dict = {**_prefix_cache_args(route, cache_ttl), "max_tokens": OPENROUTER_MAX_OUTPUT_TOKENS}
    if timeout is not None:
        args["timeout"] = timeout
    if effort is not None:
        args["extra_body"] = {"reasoning": {"effort": effort}}
    return cls(model=route, tier=tier, failover=failover, **args)


def get_model_for_agent(
    slug: str, *, effort: Optional[str] = None, user_picked: bool = True, tier: str = "writing",
    cls: type[RetryingLiteLlm] = RetryingLiteLlm, failover: bool = True, same_twin: bool = False,
) -> RetryingLiteLlm:
    """The model of an agent built for ``slug`` (``_slug_model``), with its tier on a local
    subscription (``services/llm/local_ai``). There a subscription row's model answers on that
    subscription alone, and an API row a user picked or a request named stays on the API whatever
    the turn's engine; an API row the system chose follows the turn's engine. ``cls``, ``failover``
    and ``same_twin`` (`claude_model`): how the model is built."""
    config = _get_config(slug)
    if config["provider"] == local_ai.ROW_PROVIDER:
        own = effort or config.get("reasoning_effort")
        return cls(model=_build_litellm_model(local_ai.ROW_PROVIDER, config["api_name"]),
                   **({"reasoning_effort": own} if own else {}), failover=False, tier=tier, engine=config["api_name"], writer=local_ai.writer_of(slug))
    model = _slug_model(slug, config, effort=effort, user_picked=user_picked, cls=cls, failover=failover,
                        same_twin=same_twin)
    model._tier = tier
    if user_picked and local_ai.enabled():
        model._engine = local_ai.API
    return model


def default_model_slug() -> Optional[str]:
    """The chat's default among the loaded rows (`chat_default.default_chat_model_slug`)."""
    _ensure_configs()
    return default_chat_model_slug(list(_model_configs))


def chat_model_for(
    slug: Optional[str], picked: bool = False, cls: type[RetryingLiteLlm] = RetryingLiteLlm,
) -> RetryingLiteLlm:
    """The model of an agent that talks to the user (chat_agent, the Post assistant, studio_reply): the
    turn's own, the one its posts are written on, at its row's effort ("the picked model
    should run everything"). ``slug`` None: the default. One conversation, one model: every route is the same
    model, no backup row after them; ``picked`` as `get_model_for_agent`'s ``user_picked``."""
    return get_model_for_agent(slug or default_model_slug() or "", user_picked=picked and bool(slug), tier="chat",
                               cls=cls, failover=False, same_twin=True)


def _slug_model(
    slug: str, config: dict, *, effort: Optional[str], user_picked: bool, cls: type[RetryingLiteLlm],
    failover: bool, same_twin: bool,
) -> RetryingLiteLlm:
    """Get the model configuration for an agent based on slug.

    Always a `RetryingLiteLlm`, carrying the model's resolved reasoning effort, so
    a transient upstream failure (429/5xx, OpenRouter "at capacity") is retried
    before it fails the run.

    A slug is a catalogue row the user picked (the Studio chat picker, a post's
    writer model) or a failover backup. ``user_picked=False`` marks a row the system
    chose (a writer with no session or post model takes the first active row); a
    Claude row passes it to `claude_model`.

    Args:
        slug: Model family slug (e.g., "sonnet", "chatgpt", "gemini-pro")
        effort: A Claude row's effort instead of the row's own (one agent's
            choice); other providers ignore it.
        user_picked: False for a row no user chose (see above).
        cls, failover, same_twin: As `get_model_for_agent`'s.

    Returns:
        RetryingLiteLlm (a Claude row's from `claude_model`)
    """
    provider = config["provider"]
    if provider == CLAUDE_PROVIDER:
        return claude_model(
            config["api_name"], effort or _resolve_effort(slug, config),
            user_picked=user_picked, cls=cls, failover=failover, same_twin=same_twin,
        )
    effort = _resolve_effort(slug, config)

    litellm_model = _build_litellm_model(provider, config["api_name"])
    route_args = {**_openrouter_args(litellm_model), "failover": failover}
    if provider == GOOGLE_PROVIDER:
        route_args["direct"] = direct_gemini(effort or "low", config["api_name"])
    if effort is not None:
        return cls(
            model=litellm_model,
            extra_body={"reasoning": {"effort": effort}},
            **route_args,
        )

    if provider in _REASONING_ON_PROVIDERS:
        return cls(
            model=litellm_model,
            extra_body={"reasoning": {"enabled": True}},
            **route_args,
        )

    return cls(model=litellm_model, **route_args)


def failover_models(primary_model: str) -> list[LiteLlm]:
    """Return distinct enabled backups, excluding the model actually called
    (in either of its routes: a row's OpenRouter id is the same model).

    A Claude row is no backup while `direct_routes.claude_available` says it cannot serve."""
    _ensure_configs()

    slugs = list(FAILOVER_MODEL_SLUGS)
    random.shuffle(slugs)
    seen = {primary_model}
    backups = []
    claude_left: Optional[bool] = None
    for slug in slugs:
        config = _model_configs.get(slug)
        if not config:
            continue
        if config["provider"] == CLAUDE_PROVIDER:
            if claude_left is None:
                claude_left = direct_routes.claude_available()
            if not claude_left:
                continue
        ids = _route_ids(config["provider"], config["api_name"])
        if ids & seen:
            continue
        seen |= ids
        backups.append(get_model_for_agent(slug))
    return backups


# Last: fast_models.py (split out at its seam) imports the builders above.
from app.agents.fast_models import FAST_TIMEOUT_S, chat_agent_model, fast_model  # noqa: E402,F401
