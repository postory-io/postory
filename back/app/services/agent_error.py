"""User-safe mapping of agent provider errors."""

import logging

from app.services import ai_down

logger = logging.getLogger(__name__)


class AgentError(Exception):
    """Raised when the agent encounters an unrecoverable error during processing."""

    def __init__(self, message: str, user_message: str, code: str | None = None):
        super().__init__(message)
        self.user_message = user_message
        # The structured cause (`agent_run_rescue._FAILURE_LINES`): the closing
        # line of a failed chat turn is worded from it, never from the prose.
        self.code = code

    @classmethod
    def from_exception(cls, exc: Exception) -> "AgentError":
        """Create an AgentError with a user-friendly message based on the exception type.

        Every chat model runs through LiteLLM, so the classes worth branching on are
        litellm's. They are imported lazily: this module is imported eagerly from
        app/services/__init__ and litellm is slow.

        A refused key never reaches here while another route answers (`RetryingLiteLlm`
        steps on). When one does — every route failed — it is read from the provider's
        status, error type and code (`_is_spent_key`), so a 402 litellm reports as a
        500 connection error, or the 429 of a spent tier cap, is our account's
        problem, never a "temporarily unavailable" outage or "too many requests".
        """
        from app.services.llm.local_ai import subscription_error_in, source_error_in
        if source := source_error_in(exc):
            return cls(str(source), str(source), code=source.code)

        # A local subscription's refusal (logged out, its limit, the bridge down): its own line, as is.
        if (sub := subscription_error_in(exc)) is not None:
            logger.warning("[RUNNER] Local subscription %s: %s (%s)", sub.provider, sub.code, sub.detail)
            error = cls(str(sub), sub.user_message, code=f"subscription_{sub.code}")
            error.subscription_failure = {"provider": sub.provider, "code": sub.code,
                                          "resets_at": sub.resets_at}
            return error

        from app.services.llm.base import LLMNotConfiguredError
        if isinstance(exc, LLMNotConfiguredError):
            logger.error("[RUNNER] %s", exc)
            return cls(str(exc), " ".join(ai_down.chat()), "service_unavailable")

        try:
            from litellm import exceptions as lite
        except ImportError:
            lite = None

        if lite is not None:
            from app.agents.shared.provider_error import read_provider_error

            provider = read_provider_error(exc)
            status_code = getattr(exc, "status_code", None)

            # Our own provider account is out of money / not authorized. The
            # user can do nothing about it and we must SEE it: logger.error is
            # what reaches product analytics error tracking (a warning never does).
            if isinstance(
                exc,
                (
                    lite.BudgetExceededError,
                    lite.AuthenticationError,
                    lite.PermissionDeniedError,
                ),
            ) or status_code == 402 or _is_spent_key(exc, provider):
                logger.error(
                    "[RUNNER] Model provider account error: %s: %s",
                    type(exc).__name__, exc,
                    exc_info=True,
                )
                # Never the provider detail: the user sees one plain line.
                return cls(
                    str(exc),
                    " ".join(ai_down.chat()),
                    "service_unavailable",
                )

            if isinstance(exc, lite.RateLimitError):
                return cls(str(exc), "Too many requests. Please wait a moment and try again.", "rate_limited")

            # Both subclass BadRequestError, so they must be tested before it.
            if isinstance(exc, lite.ContextWindowExceededError):
                return cls(
                    str(exc),
                    "The conversation is too long for the AI to process. Please start a new session.",
                    "context_too_long",
                )

            if isinstance(exc, lite.ContentPolicyViolationError):
                return cls(
                    str(exc),
                    "Your message was blocked by the AI safety filter. Please rephrase and try again.",
                    "content_blocked",
                )

            if isinstance(
                exc,
                (
                    lite.ServiceUnavailableError,
                    lite.InternalServerError,
                    lite.BadGatewayError,
                    lite.APIConnectionError,
                    lite.Timeout,
                ),
            # A generic APIError carrying a 5xx (OpenRouter's in-body "Service
            # temporarily unavailable") is the same outage.
            ) or status_code in (500, 502, 503, 504, 529):
                return cls(
                    str(exc),
                    "The AI model is temporarily unavailable. Please try again in a moment.",
                    "model_unavailable",
                )

            if status_code is not None:
                return cls(
                    str(exc),
                    f"The AI service returned an error ({status_code}). Please try again.",
                )

        from app.services.sessions.errors import generic_turn_error
        return cls(str(exc), generic_turn_error())


#: OpenAI's error type of a 429 for an account with no money left (codes
#: ``insufficient_quota``, ``credit_balance_exhausted``, ...).
_QUOTA_ERROR_TYPES = frozenset({"insufficient_quota"})
#: ``error.details.error_code`` of Claude's 429 once the organisation's monthly spend cap is reached.
_SPEND_CAP_ERROR_CODE = "enforced_spend_limit_reached"


def _is_spent_key(exc: Exception, provider) -> bool:
    """A provider answer that means our key/account is spent, not an outage.

    A refusal of the account (401, 402, 403, a ``billing_error``, the spend cap's
    ``enforced_spend_limit_reached``) or a 429 that names why, never the ordinary
    rate limit: a 429 without a code stays "too many requests". Only the provider's
    structured error body counts: Claude's (``error.type`` and its code), or OpenAI's
    error object (``provider_error._chained_body``), whose 429 is spent only with type
    ``insufficient_quota`` — its plain rate limit (type ``requests`` / ``tokens``)
    stays "too many requests".
    """
    if provider.error_type is None:
        return False
    if provider.status == 429:
        if provider.error_type == "rate_limit_error":
            if not provider.error_code:
                return False
        elif provider.error_type not in _QUOTA_ERROR_TYPES:
            return False
    return (
        provider.status in (401, 402, 403, 429)
        or provider.error_type in ("billing_error", "rate_limit_error")
        or provider.error_code == _SPEND_CAP_ERROR_CODE
    )
