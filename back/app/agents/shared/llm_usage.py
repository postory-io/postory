"""One log line per model call with its tokens, so a turn's cost and its prompt-cache
hits are readable from the worker log (`[LLM_USAGE]`)."""

import logging

logger = logging.getLogger(__name__)


def cache_write_tokens(response) -> int:
    """Prompt tokens a call wrote to the provider's cache (Anthropic's cache_creation_input_tokens),
    as ADK's LiteLlm keeps them on the response; 0 when the provider reports none."""
    count = getattr(response, "cache_creation_token_count", None)
    if count is None:
        count = getattr(getattr(response, "usage_metadata", None), "cache_creation_input_tokens", None)
    return int(count or 0)


def log_model_usage(callback_context, llm_response) -> None:
    """``after_model_callback`` for any agent: prompt, cached, completion and
    reasoning tokens of the call. Returns None, so the response is untouched."""
    usage = getattr(llm_response, "usage_metadata", None)
    if usage is None:
        return None
    # Which route answered (a direct API or OpenRouter), with which key of a keyed
    # route, why the direct Gemini route did not answer, and the call's own
    # duration — stamped by `RetryingLiteLlm` on every response it yields.
    meta = getattr(llm_response, "custom_metadata", None) or {}
    logger.info(
        "[LLM_USAGE] agent=%s model=%s route=%s key=%s fallback=%s latency_ms=%s session=%s invocation=%s "
        "prompt=%s cached=%s cache_write=%s completion=%s reasoning=%s",
        getattr(callback_context, "agent_name", None),
        getattr(llm_response, "model_version", None),
        meta.get("llm_route"),
        meta.get("llm_key"),
        meta.get("llm_fallback") or "-",
        meta.get("llm_latency_ms"),
        getattr(getattr(callback_context, "session", None), "id", None),
        getattr(callback_context, "invocation_id", None),
        usage.prompt_token_count or 0,
        usage.cached_content_token_count or 0,
        cache_write_tokens(llm_response),
        usage.candidates_token_count or 0,
        usage.thoughts_token_count or 0,
    )
    return None
