"""RetryingLiteLlm — the bounded retry on the chat/graph model call.

Incident 2026-09-19 13:06Z: one OpenRouter/xAI "model is currently at capacity"
(a generic ``litellm.APIError``) failed a whole agent run because nothing retried
the model call. These tests pin the retry contract: transient errors are retried
with a wait, everything that cannot improve fails on the first attempt with the
original exception, and a stream that already yielded is never replayed.

`LiteLlm.generate_content_async` is replaced by a scripted async generator, and
the module's `_sleep` seam is patched, so nothing here touches the network or
actually waits.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from litellm import exceptions as lite

import app.agents.model_config as model_config
from app import edition
import app.agents.retrying_llm as retrying_llm
from app.agents.retrying_llm import RetryingLiteLlm, is_transient_llm_error
from tests.test_graph_model_config import extra_body, seed_model_configs

MODEL = "openrouter/x-ai/grok-4"


def _capacity_error() -> lite.APIError:
    """The shape of the 2026-09-19 failure: litellm maps an OpenRouter in-body
    error with an unmapped status (here 502) to a generic APIError."""
    return lite.APIError(
        status_code=502,
        message=(
            "APIError: OpenrouterException - The model is currently at capacity "
            "due to high demand. Please try again in a few minutes."
        ),
        llm_provider="openrouter",
        model=MODEL,
    )


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://openrouter.ai/api/v1"))


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Record every backoff instead of waiting it out."""
    waited: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        waited.append(delay)

    monkeypatch.setattr(retrying_llm, "_sleep", _fake_sleep)
    return waited


def script_upstream(monkeypatch, *attempts, observed=None) -> list[int]:
    """Replace the real LiteLlm call with scripted attempts.

    Each attempt is a list of items: a non-exception item is yielded, an exception
    is raised at that point. Returns the call log (one entry per attempt).
    """
    calls: list[int] = []
    queue = list(attempts)

    async def _fake(self, llm_request, stream=False):
        calls.append(len(calls) + 1)
        if observed is not None:
            observed.append((self.model, llm_request.model, extra_body(self)))
        for item in queue.pop(0):
            if isinstance(item, BaseException):
                raise item
            yield item

    monkeypatch.setattr(LiteLlm, "generate_content_async", _fake)
    return calls


async def _collect(model: RetryingLiteLlm, stream: bool = False, request=None) -> list:
    return [r async for r in model.generate_content_async(request or LlmRequest(), stream=stream)]


# --------------------------------------------------------------------------- #
# retried
# --------------------------------------------------------------------------- #
async def test_primary_success_never_loads_backups(monkeypatch, sleeps):
    monkeypatch.setattr(
        model_config, "failover_models",
        lambda _primary: pytest.fail("failover should not be loaded"),
    )
    answer = object()
    calls = script_upstream(monkeypatch, [answer])

    assert await _collect(RetryingLiteLlm(model=MODEL)) == [answer]
    assert calls == [1]
    assert sleeps == []


async def test_transient_api_error_is_retried_and_the_response_yielded_once(
    monkeypatch, sleeps, caplog
):
    ok = object()
    calls = script_upstream(monkeypatch, [_capacity_error()], [ok])

    with caplog.at_level("WARNING", logger="app.agents.retrying_llm"):
        out = await _collect(RetryingLiteLlm(model=MODEL))

    assert out == [ok]
    assert calls == [1, 2]
    assert len(sleeps) == 1 and 2.0 <= sleeps[0] <= 2.0 + retrying_llm.JITTER_SECONDS
    # A WARNING, never an ERROR: an absorbed blip must not open a product analytics issue.
    records = [r for r in caplog.records if r.name == "app.agents.retrying_llm"]
    assert [r.levelname for r in records] == ["WARNING"]
    assert MODEL in records[0].getMessage() and "APIError" in records[0].getMessage()


async def test_transient_error_without_enabled_backups_reraises_after_two(
    monkeypatch, sleeps
):
    seed_model_configs(monkeypatch, {})
    errors = [_capacity_error() for _ in range(2)]
    calls = script_upstream(monkeypatch, *[[e] for e in errors])

    with pytest.raises(lite.APIError) as excinfo:
        await _collect(RetryingLiteLlm(model=MODEL))

    # The last attempt's own exception object — AgentError.from_exception sees
    # exactly what it saw before this wrapper existed.
    assert excinfo.value is errors[-1]
    assert calls == [1, 2]
    assert len(sleeps) == 1
    assert 2.0 <= sleeps[0] <= 2.0 + retrying_llm.JITTER_SECONDS


async def test_grok_502_fails_over_with_backup_reasoning_and_request_model(
    monkeypatch, sleeps
):
    seed_model_configs(monkeypatch, {
        "sonnet": ("anthropic", "claude-sonnet-5.6"),
        "gemini-hydrogen": ("google", "gemini-4-hydrogen", "medium"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: slugs.reverse())
    observed = []
    answer = object()
    calls = script_upstream(
        monkeypatch, [_capacity_error()], [_capacity_error()], [answer],
        observed=observed,
    )

    out = await _collect(RetryingLiteLlm(model=MODEL))

    assert out == [answer]
    assert calls == [1, 2, 3]
    assert len(sleeps) == 1
    assert observed[-1] == (
        "openrouter/google/gemini-4-hydrogen",
        "openrouter/google/gemini-4-hydrogen",
        {"reasoning": {"effort": "medium"}},
    )


@pytest.mark.skipif(edition.CLOUD, reason="the cloud's Claude backup needs a key left: test_llm_retry_cloud")
async def test_all_backups_fail_once_each_in_randomized_distinct_order(
    monkeypatch, sleeps
):
    seed_model_configs(monkeypatch, {
        "sonnet": ("anthropic", "claude-sonnet-5.6"),
        "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
        "terra": ("openai", "gpt-6.1-terra", "medium"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: slugs.reverse())
    errors = [_capacity_error() for _ in range(5)]
    observed = []
    calls = script_upstream(monkeypatch, *[[e] for e in errors], observed=observed)

    with pytest.raises(lite.APIError) as excinfo:
        await _collect(RetryingLiteLlm(model=MODEL))

    assert excinfo.value is errors[-1]
    assert calls == [1, 2, 3, 4, 5]
    assert len(sleeps) == 1
    assert [item[0] for item in observed[2:]] == [
        "openrouter/openai/gpt-6.1-terra",
        "openrouter/google/gemini-4-hydrogen",
        "openrouter/anthropic/claude-sonnet-5.6",
    ]


async def test_backup_uses_actual_primary_request_model_for_exclusion(monkeypatch, sleeps):
    seed_model_configs(monkeypatch, {
        "sonnet": ("anthropic", "claude-sonnet-5.6"),
        "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: None)
    observed = []
    calls = script_upstream(
        monkeypatch, [_capacity_error()], [_capacity_error()], [object()],
        observed=observed,
    )
    request = LlmRequest(model="openrouter/anthropic/claude-sonnet-5.6")

    await _collect(RetryingLiteLlm(model=MODEL), request=request)

    assert calls == [1, 2, 3]
    assert observed[-1][0] == "openrouter/google/gemini-4-hydrogen"
    assert request.model == "openrouter/anthropic/claude-sonnet-5.6"


async def test_backup_error_after_partial_yield_does_not_replay(monkeypatch, sleeps):
    seed_model_configs(monkeypatch, {
        "sonnet": ("anthropic", "claude-sonnet-5.6"),
        "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: None)
    first = object()
    error = _capacity_error()
    calls = script_upstream(
        monkeypatch, [_capacity_error()], [_capacity_error()], [first, error],
    )
    received = []

    with pytest.raises(lite.APIError) as excinfo:
        async for item in RetryingLiteLlm(model=MODEL).generate_content_async(
            LlmRequest(), stream=True
        ):
            received.append(item)

    assert excinfo.value is error
    assert received == [first]
    assert calls == [1, 2, 3]
    assert len(sleeps) == 1


@pytest.mark.parametrize(
    "exc",
    [
        lite.RateLimitError(message="429", llm_provider="openrouter", model=MODEL),
        lite.ServiceUnavailableError(message="503", llm_provider="openrouter", model=MODEL),
        lite.InternalServerError(message="500", llm_provider="openrouter", model=MODEL),
        lite.APIConnectionError(message="reset", llm_provider="openrouter", model=MODEL),
        lite.Timeout(message="timed out", model=MODEL, llm_provider="openrouter"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_transient_classes_are_classified_as_transient(exc):
    assert is_transient_llm_error(exc) is True


def test_unknown_exception_with_a_transient_status_is_transient():
    exc = RuntimeError("upstream")
    exc.status_code = 529
    assert is_transient_llm_error(exc) is True


# --------------------------------------------------------------------------- #
# not retried
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "exc",
    [
        lite.BadRequestError(message="bad", model=MODEL, llm_provider="openrouter"),
        lite.AuthenticationError(message="no key", llm_provider="openrouter", model=MODEL),
        lite.ContextWindowExceededError(message="too long", model=MODEL, llm_provider="openrouter"),
        lite.PermissionDeniedError(
            message="flagged", llm_provider="openrouter", model=MODEL, response=_response(403)
        ),
        lite.NotFoundError(message="no model", model=MODEL, llm_provider="openrouter"),
        lite.BudgetExceededError(current_cost=2.0, max_budget=1.0),
        # OpenRouter out of credit arrives as a generic APIError with 402: the
        # generic class is retryable, so the status check must win.
        lite.APIError(status_code=402, message="credits", llm_provider="openrouter", model=MODEL),
        ValueError("not an upstream error"),
    ],
    ids=lambda e: f"{type(e).__name__}-{getattr(e, 'status_code', '')}",
)
async def test_non_retryable_error_fails_on_the_first_attempt(monkeypatch, sleeps, exc):
    calls = script_upstream(monkeypatch, [exc], [object()])

    with pytest.raises(type(exc)) as excinfo:
        await _collect(RetryingLiteLlm(model=MODEL))

    assert excinfo.value is exc
    assert calls == [1]
    assert sleeps == []


async def test_error_after_a_partial_yield_is_not_retried(monkeypatch, sleeps):
    """A stream that already handed out a chunk must not be replayed — the
    caller would receive the start of the answer twice."""
    first = object()
    err = _capacity_error()
    calls = script_upstream(monkeypatch, [first, err], [object()])

    received: list = []
    with pytest.raises(lite.APIError) as excinfo:
        async for r in RetryingLiteLlm(model=MODEL).generate_content_async(LlmRequest(), stream=True):
            received.append(r)

    assert excinfo.value is err
    assert received == [first]
    assert calls == [1]
    assert sleeps == []


async def test_cancellation_passes_straight_through(monkeypatch, sleeps):
    calls = script_upstream(monkeypatch, [asyncio.CancelledError()], [object()])

    with pytest.raises(asyncio.CancelledError):
        await _collect(RetryingLiteLlm(model=MODEL))

    assert calls == [1]
    assert sleeps == []


# --------------------------------------------------------------------------- #
# wiring — every model_config constructor returns the retrying class
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "row,expected_body",
    [
        (("x-ai", "grok-4"), {"reasoning": {"effort": "minimal"}}),  # effort branch
        (("anthropic", "claude-sonnet-5"), None),  # plain branch
    ],
)
def test_get_model_for_agent_returns_retrying_model(monkeypatch, row, expected_body):
    seed_model_configs(monkeypatch, {"m": row})

    model = model_config.get_model_for_agent("m")

    assert type(model) is RetryingLiteLlm
    assert extra_body(model) == expected_body


def test_get_model_for_agent_reasoning_on_branch_returns_retrying_model(monkeypatch):
    seed_model_configs(monkeypatch, {"m": ("thinker", "t-1")})
    monkeypatch.setattr(model_config, "_REASONING_ON_PROVIDERS", {"thinker"})

    model = model_config.get_model_for_agent("m")

    assert type(model) is RetryingLiteLlm
    assert extra_body(model) == {"reasoning": {"enabled": True}}


def test_fast_model_returns_retrying_model():
    model = model_config.fast_model()

    assert type(model) is RetryingLiteLlm
    # On a key route the effort is Anthropic's own field; through OpenRouter, its reasoning body.
    assert extra_body(model) == (None if edition.CLOUD else {"reasoning": {"effort": "low"}})


# --------------------------------------------------------------------------- #
# What a request hands litellm (the cloud's key routes: test_llm_retry_cloud)
# --------------------------------------------------------------------------- #
def _schema_request(model: str) -> LlmRequest:
    from typing import Optional

    from google.genai import types
    from pydantic import BaseModel

    class Plan(BaseModel):
        brief: str
        user_char_limit: Optional[int] = None

    return LlmRequest(
        model=model,
        contents=[types.Content(role="user", parts=[types.Part(text="plan it")])],
        config=types.GenerateContentConfig(response_schema=Plan),
    )


def _capture_completion(monkeypatch) -> list[dict]:
    """What ADK hands litellm, after it merges the model's own args over its own."""
    from google.adk.models import lite_llm as adk_lite
    from litellm import ModelResponse

    calls: list[dict] = []

    async def _fake(self, model, messages, tools, **kwargs):
        calls.append({"model": model, "tools": tools, **kwargs})
        return ModelResponse(choices=[{"message": {"role": "assistant", "content": '{"brief": "b", "user_char_limit": null}'}}])

    monkeypatch.setattr(adk_lite.LiteLLMClient, "acompletion", _fake)
    return calls


async def test_a_non_claude_fast_model_caps_its_output(monkeypatch):
    calls = _capture_completion(monkeypatch)
    model = model_config.fast_model("openrouter/google/gemini-3.5-flash-lite")
    request = _schema_request(model.model)
    request.config.response_schema = None

    [r async for r in model.generate_content_async(request)]

    assert calls[0]["max_tokens"] == 16000
