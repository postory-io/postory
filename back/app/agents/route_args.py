"""What a LiteLLM chat route carries besides its model: the route prefixes, the prompt-cache
marks and OpenRouter's output cap. Split out of ``model_config`` (which re-exports every name
here) so the catalogue and its models stay one file under the size cap; no behaviour of its own.
"""

from typing import Optional

from google.adk.models.lite_llm import LiteLlm

ANTHROPIC_ROUTE_PREFIX = "anthropic/"
OPENROUTER_ROUTE_PREFIX = "openrouter/"

# Claude caches a prompt prefix only where the request marks
# it: one mark at the end of the system prompt, which holds the fixed rules alone (a
# per-turn block goes in a user message: shared/turn_instruction.py). OpenAI and xAI cache
# on their own and get no mark. Gemini 4 caches implicitly only — Google takes no explicit
# cache for it — and OpenRouter reads only a request's last breakpoint for Gemini, so its
# marks are harmless and stay (with_last_message_cache adds the one it reads); what keeps
# its cache warm is OpenRouter's sticky routing by session_id (retrying_llm,
# first calls cached 0/5 without it, 4/10 with it).
# Below the provider's minimum (Claude ~1k tokens, OpenAI 1,024) the mark is a no-op.
_PREFIX_CACHE_PROVIDERS = ("anthropic/", "google/")
_SYSTEM_PROMPT_CACHE_POINT = {"location": "message", "role": "system"}
#: The planners' prompts are the same for every user all day; their cache TTL is Anthropic's
#: default 5 minutes. The post_planner's real gaps between calls (as many under 5 minutes as
#: over an hour) make the 1-hour write (2x input) cost more than 5-minute writes (1.25x) and no
#: less than no cache.
FAST_CACHE_TTL: Optional[str] = None


def _prefix_cache_args(litellm_model: str, ttl: Optional[str] = None) -> dict:
    # Claude caches only where the request marks it, by its native id as on OpenRouter
    # (`anthropic/claude-…` as well as `openrouter/anthropic/claude-…`).
    if litellm_model.startswith(ANTHROPIC_ROUTE_PREFIX) or any(
        f"{OPENROUTER_ROUTE_PREFIX}{p}" in litellm_model for p in _PREFIX_CACHE_PROVIDERS
    ):
        point = dict(_SYSTEM_PROMPT_CACHE_POINT)
        if ttl:
            point["control"] = {"type": "ephemeral", "ttl": ttl}
        return {"cache_control_injection_points": [point]}
    return {}


def with_last_message_cache(model: LiteLlm) -> LiteLlm:
    """``model`` with a second cache mark on its request's last message, on each route that
    caches by mark: a tool round's follow-up call then reads the prompt so far from the
    cache instead of paying for it again (the consultant's rounds)."""
    point = {"location": "message", "index": -1}
    for args in (getattr(model, "_additional_args", None),
                 (getattr(model, "_openrouter_twin", None) or (None, None))[1]):
        points = args.get("cache_control_injection_points") if isinstance(args, dict) else None
        if points and point not in points:
            args["cache_control_injection_points"] = [*points, point]
    return model


# The output cap every OpenRouter chat route sends. With no ``max_tokens`` OpenRouter
# reserves the model's whole output window (65,536 on Claude Sonnet 5.5, ~$0.98) per
# call and answers 402 "requested up to 65536 tokens, but can only afford N" once the
# account holds less (a Studio writer failed 5x near the key limit). This is
# the one number; reasoning counts inside it, and no chat answer comes near it.
OPENROUTER_MAX_OUTPUT_TOKENS = 16000


def _openrouter_args(litellm_model: str) -> dict:
    """What every OpenRouter chat route carries: its prefix-cache mark and the cap."""
    return {**_prefix_cache_args(litellm_model), "max_tokens": OPENROUTER_MAX_OUTPUT_TOKENS}
