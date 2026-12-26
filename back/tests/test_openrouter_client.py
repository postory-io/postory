"""Tests for the OpenRouter LLM client.

These drive the *real* client over a respx transport (conftest's autouse
``mock_http`` router) rather than patching ``httpx.AsyncClient.post``, so header
construction, status handling, the retry schedule and the sent payload are all
exercised. ``no_backoff`` swaps the real ``asyncio.sleep`` backoff for a recorder,
so the retry schedule is asserted instead of slept through.
"""

import httpx
import pytest

from app.config import settings
from app.services.llm.openrouter import OpenRouterClient, OpenRouterError
from tests.support.fakes.llm import (
    DEFAULT_MODEL,
    OPENROUTER_BASE_URL,
    mock_openrouter_chat,
    no_backoff,
    openrouter_error_response,
    openrouter_response,
    openrouter_sent_payloads,
)

pytestmark = pytest.mark.unit

API_KEY = "test-key"


def build_client(**kwargs) -> OpenRouterClient:
    """The client under test, pointed at the URL ``mock_openrouter_chat`` routes."""
    return OpenRouterClient(
        api_key=API_KEY,
        base_url=OPENROUTER_BASE_URL,
        model=DEFAULT_MODEL,
        **kwargs,
    )


async def test_complete_returns_parsed_content_for_schemad_call(mock_http):
    client = build_client()
    route = mock_openrouter_chat(
        mock_http,
        openrouter_response({"niche": "Founder", "account_type": "personal"}),
    )

    out = await client.complete(
        prompt="classify this",
        system="You are a classifier.",
        schema={"type": "object"},
        purpose="classifier_test",
    )

    assert out == {"niche": "Founder", "account_type": "personal"}
    assert route.call_count == 1

    payload = openrouter_sent_payloads(route)[0]
    assert payload["model"] == DEFAULT_MODEL
    assert payload["response_format"]["json_schema"]["name"] == "classifier_test"
    assert payload["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert payload["messages"][0] == {"role": "system", "content": "You are a classifier."}
    assert payload["messages"][-1] == {"role": "user", "content": "classify this"}


async def test_complete_sends_auth_and_attribution_headers(mock_http):
    client = build_client()
    route = mock_openrouter_chat(mock_http, openrouter_response({"ok": True}))

    await client.complete(prompt="x", purpose="headers_test")

    headers = route.calls.last.request.headers
    assert headers["Authorization"] == f"Bearer {API_KEY}"
    assert headers["HTTP-Referer"] == settings.public_origin()
    assert headers["X-Title"] == "Postory Analyzer"


async def test_complete_retries_on_5xx_then_succeeds(mock_http, monkeypatch):
    attempts = no_backoff(monkeypatch)
    client = build_client(max_retries=2)
    route = mock_openrouter_chat(
        mock_http,
        openrouter_error_response(503),
        openrouter_response({"niche": "Founder"}),
    )

    out = await client.complete(prompt="x", purpose="retry_test")

    assert out == {"niche": "Founder"}
    assert route.call_count == 2
    assert attempts == [0]


async def test_complete_retries_on_429_then_succeeds(mock_http, monkeypatch):
    attempts = no_backoff(monkeypatch)
    client = build_client(max_retries=2)
    route = mock_openrouter_chat(
        mock_http,
        openrouter_error_response(429, message="rate limited"),
        openrouter_response({"niche": "Founder"}),
    )

    out = await client.complete(prompt="x", purpose="rate_limit_test")

    assert out == {"niche": "Founder"}
    assert route.call_count == 2
    assert attempts == [0]


async def test_complete_raises_after_exhausting_retries(mock_http, monkeypatch):
    attempts = no_backoff(monkeypatch)
    client = build_client(max_retries=2)
    route = mock_openrouter_chat(
        mock_http,
        openrouter_error_response(503),
        openrouter_error_response(503),
        openrouter_error_response(503),
    )

    with pytest.raises(OpenRouterError) as exc:
        await client.complete(prompt="x", purpose="fail_test")

    assert "503" in str(exc.value)
    assert route.call_count == 3
    assert attempts == [0, 1, 2]


def _failed_200(code=None, **choice) -> httpx.Response:
    """OpenRouter's 200 whose body holds the provider's failure: for the whole call, or for its one choice."""
    error = {"message": "The model is at capacity", **({} if code is None else {"code": code})}
    return httpx.Response(200, json={"choices": [{**choice, "error": error}]} if choice else {"error": error})


@pytest.mark.parametrize("failed", [
    _failed_200(503), _failed_200("429"), _failed_200(), _failed_200("overloaded"),
    _failed_200(502, finish_reason="error", message={"content": "Half an ans"}),
    httpx.Response(200, text="<html>upstream</html>"), httpx.Response(200, json={"choices": []}),
    httpx.Response(200, json=[]),
], ids=["503", "429 as text", "no code", "a word for a code", "in the choice", "not JSON", "no choice", "a list"])
async def test_a_failure_inside_a_200_is_tried_again(mock_http, monkeypatch, failed):
    attempts, counted = no_backoff(monkeypatch), []
    monkeypatch.setattr("app.services.llm.openrouter.track_llm_call", lambda **kw: counted.append(kw))
    route = mock_openrouter_chat(mock_http, failed, openrouter_response({"niche": "Founder"}))

    out = await build_client(max_retries=2).complete(prompt="x", purpose="in_body_test")

    assert out == {"niche": "Founder"}
    assert (route.call_count, attempts, len(counted)) == (2, [0], 1)  # a failed try is no served call


async def test_a_failure_inside_every_200_is_an_openrouter_error(mock_http, monkeypatch):
    attempts = no_backoff(monkeypatch)
    route = mock_openrouter_chat(mock_http, _failed_200(503), repeat_last=True)

    with pytest.raises(OpenRouterError) as exc:
        await build_client(max_retries=2).complete(prompt="x", purpose="in_body_test")

    assert "at capacity" in str(exc.value)
    assert (route.call_count, attempts) == (3, [0, 1, 2])


async def test_a_refusal_inside_a_200_is_final(mock_http, monkeypatch):
    attempts = no_backoff(monkeypatch)
    route = mock_openrouter_chat(mock_http, _failed_200(402))

    with pytest.raises(OpenRouterError) as exc:
        await build_client(max_retries=2).complete(prompt="x", purpose="in_body_test")

    assert (exc.value.status, route.call_count, attempts) == (402, 1, [])


async def test_an_empty_answer_with_no_error_is_not_paid_for_again(mock_http, monkeypatch):
    """A token cap or a refusal answers the same way each time."""
    no_backoff(monkeypatch)
    route = mock_openrouter_chat(mock_http, httpx.Response(200, json={
        "choices": [{"message": {"content": None}, "finish_reason": "length"}], "usage": None}))

    with pytest.raises(OpenRouterError):
        await build_client(max_retries=2).complete(prompt="x", purpose="in_body_test")

    assert route.call_count == 1


async def test_complete_returns_non_dict_payload_when_schemad_retries_exhaust(
    mock_http, monkeypatch
):
    """A schema'd call that only ever gets prose returns the raw string, not an error.

    Callers apply their own ``isinstance(..., dict)`` fallback and would crash on a
    raised ``OpenRouterError``.
    """
    attempts = no_backoff(monkeypatch)
    client = build_client(max_retries=2)
    route = mock_openrouter_chat(
        mock_http,
        openrouter_response("I'm afraid I can't do that"),
        openrouter_response("I'm afraid I can't do that"),
        openrouter_response("still not JSON"),
    )

    out = await client.complete(
        prompt="classify this",
        schema={"type": "object"},
        purpose="non_dict_test",
    )

    assert out == "still not JSON"
    assert route.call_count == 3
    assert attempts == [0, 1, 2]


async def test_complete_vision_includes_image_url_in_payload(mock_http):
    client = build_client()
    route = mock_openrouter_chat(mock_http, openrouter_response({}))

    await client.complete(
        prompt="describe",
        image_url="https://img.test/a.jpg",
        purpose="vision_test",
    )

    user_msg = openrouter_sent_payloads(route)[0]["messages"][-1]
    assert user_msg["content"] == [
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": {"url": "https://img.test/a.jpg"}},
    ]


async def test_cache_system_marks_the_system_prompt_as_a_cache_breakpoint(mock_http):
    """Gemini behind OpenRouter caches a prefix only where the request marks it:
    the Recovery Plan's ~5.5k-token system prompt read 0 cached tokens on every
    scan until it carried this mark."""
    client = build_client()
    route = mock_openrouter_chat(mock_http, openrouter_response({"ok": True}))

    await client.complete(prompt="p", system="S", purpose="t", cache_system=True)

    assert openrouter_sent_payloads(route)[0]["messages"][0] == {
        "role": "system",
        "content": [{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}],
    }
