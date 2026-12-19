"""Gemini 4 Hydrogen on the direct Gemini API first, OpenRouter's Hydrogen its fallback:
the route chain, the 402 cooldown, the request copy the direct route sends, and what the
usage line, tracking and the turn record read off the new route.

ADK's ``Gemini.generate_content_async`` and ``LiteLlm.generate_content_async`` are replaced by scripted
async generators: nothing here reaches a model API."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import pytest
from google.adk.models.google_llm import Gemini
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.utils.content_utils import SKIP_THOUGHT_SIGNATURE_VALIDATOR
from google.genai import errors, types

import app.agents.retrying_llm as retrying_llm
from app.agents import gemini_direct, model_config
from app.agents.graph.agent_v2.model import AnsweringLlm, chat_model
from app.agents.shared.constants import CHAT_AGENT_MODEL
from app.config import settings

DIRECT = "gemini/gemini-4-hydrogen"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    gemini_direct._reset_spent()
    waited: list[float] = []

    async def _no_sleep(delay):
        waited.append(delay)

    monkeypatch.setattr(retrying_llm, "_sleep", _no_sleep)
    monkeypatch.setattr(settings, "gemini_api_key", "test-gemini-key")
    monkeypatch.setattr(settings, "gemini_base_url", None)
    yield waited
    gemini_direct._reset_spent()


def _answer(text="ok") -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def _script(monkeypatch, cls, *attempts) -> list[LlmRequest]:
    """``cls.generate_content_async`` as scripted attempts: each a list of items, an exception raised
    where it stands. Returns the requests each attempt got."""
    seen: list[LlmRequest] = []
    queue = list(attempts)

    async def _fake(self, llm_request, stream=False):
        seen.append(llm_request)
        for item in queue.pop(0):
            if isinstance(item, BaseException):
                raise item
            yield item

    monkeypatch.setattr(cls, "generate_content_async", _fake)
    return seen


def _client_error(code: int) -> errors.APIError:
    status = {402: "PAYMENT_REQUIRED", 400: "INVALID_ARGUMENT"}.get(code, "ERROR")
    body = {"error": {"code": code, "message": "Your prepayment credits are depleted.", "status": status}}
    return errors.ClientError(code, body) if code < 500 else errors.ServerError(code, body)


def _request() -> LlmRequest:
    return LlmRequest(
        model=CHAT_AGENT_MODEL,
        contents=[types.Content(role="user", parts=[types.Part(text="hi")])],
        config=types.GenerateContentConfig(system_instruction="be brief", labels={"a": "b"}),
    )


async def _collect(model, request=None) -> list[LlmResponse]:
    return [r async for r in model.generate_content_async(request or _request())]


def _meta(response) -> dict:
    return response.custom_metadata or {}


# --------------------------------------------------------------------------- #
# the model and its routes
# --------------------------------------------------------------------------- #
def test_no_key_is_openrouter_alone(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    model = model_config.chat_agent_model()
    assert model._direct is None
    assert [r.model for r in model.routes()] == [CHAT_AGENT_MODEL]


def test_a_key_puts_the_direct_route_first_at_the_effort_and_chat_model_keeps_it():
    model = model_config.chat_agent_model("low")
    assert model._direct is not None and model._direct.effort == "low"
    assert model._direct.llm.model == "gemini-4-hydrogen"
    assert model._additional_args["extra_body"] == {"reasoning": {"effort": "low"}}
    v2 = chat_model("medium")
    assert isinstance(v2, AnsweringLlm) and v2._direct is not None and v2._direct.effort == "medium"
    assert v2._additional_args["extra_body"] == {"reasoning": {"effort": "medium"}}
    assert v2._failover_enabled is False
    kwargs = model._direct.llm.client_kwargs
    assert kwargs["api_key"] == "test-gemini-key"
    assert kwargs["http_options"].timeout == gemini_direct.DIRECT_TIMEOUT_MS
    assert kwargs["http_options"].retry_options.attempts == 1


# --------------------------------------------------------------------------- #
# the chain
# --------------------------------------------------------------------------- #
async def test_the_direct_route_answers_and_openrouter_is_never_called(monkeypatch):
    direct = _script(monkeypatch, Gemini, [_answer()])
    openrouter = _script(monkeypatch, LiteLlm)
    request = _request()

    out = await _collect(model_config.chat_agent_model("low"), request)

    assert [r.content.parts[0].text for r in out] == ["ok"]
    assert _meta(out[0])["llm_route"] == DIRECT and "llm_fallback" not in _meta(out[0])
    assert _meta(out[0])["llm_latency_ms"] >= 0
    assert openrouter == []
    sent = direct[0]
    assert sent.model == "gemini-4-hydrogen"
    assert sent.config.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert sent.config.http_options is None or not sent.config.http_options.extra_body
    # The agent's own request is untouched: the fallback gets it as built.
    assert request.model == CHAT_AGENT_MODEL and request.config.thinking_config is None
    assert sent.contents is not request.contents and sent.config is not request.config


async def test_a_402_falls_back_then_skips_direct_for_the_cooldown_then_tries_again(monkeypatch, caplog):
    direct = _script(monkeypatch, Gemini, [_client_error(402)], [_answer("back")])
    openrouter = _script(monkeypatch, LiteLlm, [_answer("or-1")], [_answer("or-2")], [_answer("or-3")])
    model = model_config.chat_agent_model("low")

    with caplog.at_level(logging.WARNING):
        first = await _collect(model)
        second = await _collect(model)
        third = await _collect(model)

    assert _meta(first[0])["llm_route"] == CHAT_AGENT_MODEL and _meta(first[0])["llm_fallback"] == "402"
    assert _meta(second[0])["llm_fallback"] == "402-cooldown"
    assert _meta(third[0])["llm_fallback"] == "402-cooldown"
    assert len(direct) == 1 and len(openrouter) == 3
    marked = [r for r in caplog.records if "out of credits" in r.getMessage()]
    assert len(marked) == 1
    # The OpenRouter route gets the request as the agent built it (labels kept, no thinking config).
    assert openrouter[0].model == CHAT_AGENT_MODEL and openrouter[0].config.labels == {"a": "b"}

    gemini_direct._reset_spent()  # the cooldown is over
    fourth = await _collect(model)
    assert _meta(fourth[0])["llm_route"] == DIRECT and "llm_fallback" not in _meta(fourth[0])


async def test_the_cooldown_ends_by_the_clock(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(gemini_direct.time, "monotonic", lambda: clock[0])
    gemini_direct.mark_spent(_client_error(402))
    assert gemini_direct.spent()
    clock[0] += gemini_direct.SPENT_COOLDOWN_S + 1
    assert not gemini_direct.spent()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (_client_error(503), "503"),
        (_client_error(429), "429"),
        (_client_error(400), "400"),
        (httpx.ReadTimeout("slow"), "timeout"),
        (TimeoutError(), "timeout"),
        (RuntimeError("boom"), "RuntimeError"),
    ],
)
async def test_any_direct_error_falls_back_at_once_with_its_reason(monkeypatch, _fresh, error, reason):
    direct = _script(monkeypatch, Gemini, [error])
    openrouter = _script(monkeypatch, LiteLlm, [_answer("or")])

    out = await _collect(model_config.chat_agent_model("medium"))

    assert _meta(out[0])["llm_route"] == CHAT_AGENT_MODEL and _meta(out[0])["llm_fallback"] == reason
    assert len(direct) == 1 and len(openrouter) == 1
    assert _fresh == []  # no same-route wait on the direct route
    assert not gemini_direct.spent()


async def test_the_openrouter_route_keeps_its_one_retry_after_a_direct_failure(monkeypatch, _fresh):
    from litellm import exceptions as lite

    _script(monkeypatch, Gemini, [_client_error(503)])
    blip = lite.APIError(status_code=502, message="at capacity", llm_provider="openrouter", model=CHAT_AGENT_MODEL)
    openrouter = _script(monkeypatch, LiteLlm, [blip], [_answer("or")])

    out = await _collect(model_config.chat_agent_model())

    assert len(openrouter) == 2 and len(_fresh) == 1
    assert _meta(out[0])["llm_fallback"] == "503"


async def test_a_direct_answer_already_yielded_is_never_replayed(monkeypatch):
    _script(monkeypatch, Gemini, [_answer("part"), _client_error(503)])
    openrouter = _script(monkeypatch, LiteLlm)
    model = model_config.chat_agent_model()

    seen = []
    with pytest.raises(errors.ServerError):
        async for response in model.generate_content_async(_request()):
            seen.append(response)

    assert len(seen) == 1 and openrouter == []


async def test_a_request_for_another_model_skips_the_direct_route(monkeypatch):
    direct = _script(monkeypatch, Gemini)
    openrouter = _script(monkeypatch, LiteLlm, [_answer()])

    await _collect(model_config.chat_agent_model(), LlmRequest(model="openrouter/x-ai/grok-4"))

    assert direct == [] and len(openrouter) == 1


# --------------------------------------------------------------------------- #
# the request copy
# --------------------------------------------------------------------------- #
def test_an_unsigned_function_call_gets_the_skip_signature_on_the_copy_only():
    call = lambda name: types.Part(function_call=types.FunctionCall(name=name, args={}))  # noqa: E731
    unsigned = types.Content(role="model", parts=[types.Part(text="reading"), call("read_posts"), call("read_stats")])
    signed_first = call("apply_actions")
    signed_first.thought_signature = b"real-signature"
    signed = types.Content(role="model", parts=[signed_first, call("parallel_second")])
    request = LlmRequest(model=CHAT_AGENT_MODEL, contents=[
        types.Content(role="user", parts=[types.Part(text="how did my posts do?")]), unsigned, signed,
    ])

    sent = gemini_direct.DirectGemini("low", "k").request(request)

    first, second = sent.contents[1].parts[1], sent.contents[1].parts[2]
    assert first.thought_signature == SKIP_THOUGHT_SIGNATURE_VALIDATOR and second.thought_signature is None
    assert sent.contents[1].parts[0].thought_signature is None
    assert [p.thought_signature for p in sent.contents[2].parts] == [b"real-signature", None]
    assert sent.contents[0].parts[0].thought_signature is None  # a user turn is never signed
    assert request.contents[1].parts[1].thought_signature is None  # the agent's request is untouched


def test_the_direct_request_drops_openrouter_body_and_sets_the_thinking_level():
    request = _request()
    request.config.http_options = types.HttpOptions(extra_body={"session_id": "s", "reasoning": {"effort": "low"}})

    sent = gemini_direct.DirectGemini("medium", "k").request(request)

    assert sent.config.http_options.extra_body is None
    assert sent.config.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM
    assert request.config.http_options.extra_body == {"session_id": "s", "reasoning": {"effort": "low"}}


# --------------------------------------------------------------------------- #
# what reads the route
# --------------------------------------------------------------------------- #
def test_the_usage_line_names_the_fallback_and_the_latency(caplog):
    from app.agents.shared.llm_usage import log_model_usage

    response = LlmResponse(
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=12000, cached_content_token_count=8000, candidates_token_count=50,
            thoughts_token_count=30,
        ),
        custom_metadata={"llm_route": CHAT_AGENT_MODEL, "llm_fallback": "402", "llm_latency_ms": 1234.5},
    )
    direct = LlmResponse(
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10),
        custom_metadata={"llm_route": DIRECT, "llm_latency_ms": 900.0},
    )
    context = SimpleNamespace(agent_name="chat_agent", session=SimpleNamespace(id="s1"), invocation_id="i1")

    with caplog.at_level(logging.INFO, logger="app.agents.shared.llm_usage"):
        log_model_usage(context, response)
        log_model_usage(context, direct)

    lines = [r.getMessage() for r in caplog.records]
    assert "route=openrouter/google/gemini-4-hydrogen" in lines[0] and "fallback=402 latency_ms=1234.5" in lines[0]
    assert "cached=8000" in lines[0]
    assert f"route={DIRECT}" in lines[1] and "fallback=- latency_ms=900.0" in lines[1]


def test_the_turn_record_names_the_same_model_on_either_route():
    from app.services.agent_runner import v2_answered_model

    assert v2_answered_model(None, DIRECT, None) == "google/gemini-4-hydrogen"
    assert v2_answered_model(None, CHAT_AGENT_MODEL, None) == "google/gemini-4-hydrogen"


async def test_the_memory_summary_line_names_its_route(monkeypatch, caplog):
    from google.adk.events.event import Event

    from app.agents.graph.agent_v2.memory import compaction_config

    answer = _answer("Conversation language: English")
    answer.usage_metadata = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=900, cached_content_token_count=600, candidates_token_count=40)
    _script(monkeypatch, Gemini, [_client_error(503)])
    _script(monkeypatch, LiteLlm, [answer])
    events = [
        Event(author="user", invocation_id="i1", content=types.Content(role="user", parts=[types.Part(text="hi")])),
        Event(author="chat_agent", invocation_id="i1",
              content=types.Content(role="model", parts=[types.Part(text="hello")])),
    ]

    with caplog.at_level(logging.INFO, logger="app.agents.graph.agent_v2.memory"):
        event = await compaction_config(min_chars=0).summarizer.maybe_summarize_events(events=events)

    assert event is not None
    line = next(r.getMessage() for r in caplog.records if "agent=memory_summary" in r.getMessage())
    assert f"route={CHAT_AGENT_MODEL} fallback=503" in line and "cached=600" in line
