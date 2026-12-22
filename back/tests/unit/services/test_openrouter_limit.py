"""OpenRouter's key limit (`openrouter_limit`) and the cloud's dev-only stand-in: OpenAI
direct while the dev OpenRouter key is over its limit (`openrouter_standin`).

OpenRouter's refusal is read from its status and ``error.metadata.scope``;
the state is the provider row ``openrouter`` (here an in-memory double), and production
never takes the path whatever its env holds. The stand-in's tests (the ``dev`` fixture, or
``cloud_only``) run only where it exists.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from freezegun import freeze_time
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from litellm import exceptions as lite

import app.agents.retrying_llm as retrying_llm
from app.agents.retrying_llm import RetryingLiteLlm
from app import edition
from app.config import settings
from app.services import agent_tracking
from app.services.llm import openrouter_limit, openrouter_standin as standin, provider_state
from app.services.llm.openrouter import OpenRouterClient, OpenRouterError
from tests.support.fakes.llm import (
    OPENROUTER_BASE_URL,
    mock_openrouter_chat,
    no_backoff as _no_backoff,
    openrouter_response,
)

pytestmark = pytest.mark.unit

RESETS = "2026-12-01T00:00:00.000Z"
LIMIT_ERROR = {
    "message": "Key limit exceeded (monthly limit).",
    "code": 403,
    "metadata": {"limit_source": "openrouter_key_limit", "scope": "key_limit", "resets_at": RESETS},
}
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_CHAT = f"{OPENAI_BASE_URL}/chat/completions"
cloud_only = pytest.mark.skipif(not edition.CLOUD, reason="the OpenAI stand-in is the cloud's")


def _limit_exc() -> lite.APIError:
    """How litellm raises OpenRouter's key-limit refusal."""
    return lite.APIError(
        status_code=403,
        message="APIError: OpenrouterException - " + json.dumps({"error": LIMIT_ERROR}),
        llm_provider="openrouter",
        model="openrouter/x-ai/grok-4",
    )


class _State:
    """`provider_state` double: one row per provider, writes recorded."""

    def __init__(self):
        self.rows: dict[str, provider_state.ProviderState] = {}
        self.writes: list[dict] = []
        self.reads = 0

    def read(self, provider, *, fresh=False):
        self.reads += 1
        return self.rows.get(provider, provider_state.ProviderState(provider))

    def write(self, provider, *, empty, reason=None, next_check_at=None, check_result=None, check_by=None,
              since=None, **_):
        self.writes.append({
            "provider": provider, "empty": empty, "reason": reason, "next_check_at": next_check_at,
            "check_result": check_result, "check_by": check_by, "since": since,
        })
        old = self.rows.get(provider, provider_state.ProviderState(provider))
        now = datetime.now(timezone.utc)
        empty_since = (since or old.empty_since or now) if empty else None
        checked = check_result is not None
        self.rows[provider] = provider_state.ProviderState(
            provider, empty_since, (reason or old.reason) if empty else None,
            last_check_at=now if checked else old.last_check_at,
            last_check_result=check_result if checked else old.last_check_result,
            next_check_at=next_check_at,
            last_check_by=check_by if checked else old.last_check_by,
        )
        return self.rows[provider]


@pytest.fixture()
def state(monkeypatch) -> _State:
    fake = _State()
    monkeypatch.setattr(provider_state, "read", fake.read)
    monkeypatch.setattr(provider_state, "write", fake.write)
    return fake


@pytest.fixture()
def no_backoff(monkeypatch):
    return _no_backoff(monkeypatch)


@pytest.fixture()
def dev(monkeypatch):
    if not edition.CLOUD:
        pytest.skip("the OpenAI stand-in is the cloud's")
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")


@pytest.fixture()
def prod(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")  # a production env has one too
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-or-test")  # and its own OpenRouter key, not the developer's .env


def _limit_recorded(state: _State, *, checked_ago: timedelta | None = timedelta(minutes=5)) -> None:
    now = datetime.now(timezone.utc)
    state.rows[standin.PROVIDER] = provider_state.ProviderState(
        standin.PROVIDER, now - timedelta(days=1), openrouter_limit.REASON,
        last_check_at=None if checked_ago is None else now - checked_ago,
        next_check_at=now + timedelta(days=3),
    )


# ── the decision ──────────────────────────────────────────────────────────────
def test_key_limit_is_read_from_status_and_scope():
    assert openrouter_limit.is_key_limit(403, LIMIT_ERROR)
    # A moderation 403 (no key_limit scope) and a 402 on credits are not the key's limit.
    assert not openrouter_limit.is_key_limit(403, {"code": 403, "metadata": {"reasons": ["hate"]}})
    assert not openrouter_limit.is_key_limit(402, LIMIT_ERROR)
    assert not openrouter_limit.is_key_limit(403, None)


@cloud_only
def test_models_and_efforts_map_to_openai():
    assert standin.direct_model("openrouter/openai/gpt-6-luna") == "openai/gpt-6-luna"
    assert standin.direct_model("openai/gpt-5.6") == "openai/gpt-5.6"
    for other in ("openrouter/anthropic/claude-sonnet-5.6", "openrouter/google/gemini-3-pro", "x-ai/grok-4"):
        assert standin.direct_model(other) == "openai/gpt-6-luna"
    assert standin.direct_effort("minimal") == "low"
    assert standin.direct_effort("max") == "xhigh"
    assert standin.direct_effort("none") == "none"
    assert standin.direct_embedding_model("openrouter/openai/text-embedding-3-small") == (
        "openai/text-embedding-3-small"
    )


@freeze_time("2026-11-23T12:00:00Z")  # before RESETS
def test_refusal_is_written_once_until_the_reset(dev, state):
    assert standin.refused(403, LIMIT_ERROR)
    [write] = state.writes
    assert write["provider"] == "openrouter" and write["empty"] and write["reason"] == "403 key_limit"
    assert write["next_check_at"] == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert standin.active()


# ── the hourly re-check of the key (the limit raised before its reset) ────
KEY_URL = f"{settings.openrouter_base_url.rstrip('/')}/key"


def _key_answer(remaining) -> httpx.Response:
    return httpx.Response(200, json={"data": {"label": "sk-or-v1-x", "limit": 60, "limit_remaining": remaining}})


def test_recent_check_stays_direct_without_a_probe(dev, state, mock_http):
    _limit_recorded(state, checked_ago=timedelta(minutes=59))
    probe = mock_http.get(KEY_URL).mock(return_value=_key_answer(9.4))
    assert standin.active()
    assert probe.call_count == 0 and state.writes == []


@pytest.mark.parametrize("checked_ago", [timedelta(minutes=61), None])
@pytest.mark.parametrize("remaining", [9.43, None])  # None: the key has no limit
def test_stale_check_with_room_clears_the_state(dev, state, mock_http, monkeypatch, checked_ago, remaining):
    monkeypatch.setattr(settings, "openrouter_api_key", "or-dev-key")
    _limit_recorded(state, checked_ago=checked_ago)
    probe = mock_http.get(KEY_URL).mock(return_value=_key_answer(remaining))
    assert not standin.active()
    assert probe.call_count == 1
    assert probe.calls[0].request.headers["Authorization"] == "Bearer or-dev-key"
    [write] = state.writes
    assert write["empty"] is False and write["check_by"] == standin.CHECK_BY
    assert write["check_result"].startswith("limit_remaining ")
    row = state.rows["openrouter"]
    assert not row.empty and row.last_check_at is not None
    assert not standin.active() and probe.call_count == 1


def _assert_kept_and_stamped(state: _State, before, result_prefix: str) -> None:
    [write] = state.writes
    assert write["empty"] is True and write["next_check_at"] == before.next_check_at
    assert write["since"] == before.empty_since and write["check_result"].startswith(result_prefix)
    row = state.rows["openrouter"]
    assert row.empty and row.reason == openrouter_limit.REASON
    assert datetime.now(timezone.utc) - row.last_check_at < timedelta(seconds=5)


def test_stale_check_still_spent_stays_direct_and_stamps(dev, state, mock_http):
    _limit_recorded(state, checked_ago=timedelta(hours=2))
    before = state.rows["openrouter"]
    probe = mock_http.get(KEY_URL).mock(return_value=_key_answer(0))
    assert standin.active()
    _assert_kept_and_stamped(state, before, "limit_remaining 0")
    assert standin.active() and probe.call_count == 1  # stamped: no probe for the hour


@pytest.mark.parametrize("answer", [
    httpx.Response(500, json={"error": {"code": 500}}),
    httpx.Response(200, json={"error": {"code": 401}}),
    httpx.ConnectTimeout("slow"),
])
def test_failed_probe_stays_direct_and_stamps(dev, state, mock_http, answer):
    _limit_recorded(state, checked_ago=None)
    before = state.rows["openrouter"]
    route = mock_http.get(KEY_URL)
    probe = route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(return_value=answer)
    assert standin.active()
    _assert_kept_and_stamped(state, before, "probe failed")
    assert standin.active() and probe.call_count == 1


def test_refusal_stamps_the_check(dev, state, mock_http):
    probe = mock_http.get(KEY_URL).mock(return_value=_key_answer(0))
    assert standin.refused(403, LIMIT_ERROR)
    assert standin.active() and probe.call_count == 0


def test_past_reset_tries_openrouter_again(dev, state):
    state.rows["openrouter"] = provider_state.ProviderState(
        "openrouter", datetime.now(timezone.utc) - timedelta(days=30), "403 key_limit",
        next_check_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    assert not standin.active()


@cloud_only
def test_production_never_takes_the_path(prod, state):
    assert not standin.enabled()
    assert not standin.refused(403, LIMIT_ERROR)
    assert not standin.refused_exception(_limit_exc())
    _limit_recorded(state)  # even a row (copied data) changes nothing
    assert not standin.active()
    assert state.writes == [] and state.reads == 0


@cloud_only
def test_no_openai_key_no_path(monkeypatch, state):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert not standin.refused(403, LIMIT_ERROR)


# ── the litellm (ADK) transport ───────────────────────────────────────────────
def _script(monkeypatch, *attempts):
    seen: list[tuple[str, dict]] = []
    queue = list(attempts)

    async def _fake(self, llm_request, stream=False):
        seen.append((self.model, dict(self._additional_args)))
        for item in queue.pop(0):
            if isinstance(item, BaseException):
                raise item
            yield item

    monkeypatch.setattr(LiteLlm, "generate_content_async", _fake)
    return seen


async def _collect(model):
    return [r async for r in model.generate_content_async(LlmRequest())]


def _grok():
    return RetryingLiteLlm(
        model="openrouter/x-ai/grok-4", extra_body={"reasoning": {"effort": "minimal"}}, max_tokens=16000,
    )


async def test_dev_403_runs_the_call_on_openai_direct(dev, state, monkeypatch):
    ok = object()
    seen = _script(monkeypatch, [_limit_exc()], [ok])
    assert await _collect(_grok()) == [ok]
    assert [m for m, _ in seen] == ["openrouter/x-ai/grok-4", "openai/gpt-6-luna"]
    direct_args = seen[1][1]
    assert direct_args["reasoning_effort"] == "low" and "extra_body" not in direct_args
    assert direct_args["max_tokens"] == 16000
    assert [w["reason"] for w in state.writes] == ["403 key_limit"]


async def test_dev_recorded_limit_goes_straight_to_openai(dev, state, monkeypatch):
    _limit_recorded(state)
    ok = object()
    seen = _script(monkeypatch, [ok])
    model = RetryingLiteLlm(model="openrouter/openai/gpt-5.6", extra_body={"reasoning": {"effort": "none"}})
    [response] = await _collect(model)
    assert response is ok
    assert [m for m, _ in seen] == ["openai/gpt-5.6"]
    assert state.writes == []


async def test_prod_403_is_raised_as_before(prod, state, monkeypatch):
    seen = _script(monkeypatch, [_limit_exc()])
    with pytest.raises(lite.APIError):
        await _collect(_grok())
    assert [m for m, _ in seen] == ["openrouter/x-ai/grok-4"]
    assert state.writes == [] and state.reads == 0


def test_tracking_names_openai_direct():
    assert agent_tracking._provider("openai/gpt-6-luna") == "openai"
    assert agent_tracking._provider("openrouter/openai/gpt-6-luna") == "openrouter"
    assert agent_tracking._provider("anthropic/claude-sonnet-5-6") == "anthropic"


@cloud_only
def test_route_is_stamped_with_the_direct_model():
    route = standin._openai_direct_route(retrying_llm._Route(_grok(), "openrouter/x-ai/grok-4"))
    assert route.model == "openai/gpt-6-luna" and route.key_id is None


# ── the httpx OpenRouterClient transport ──────────────────────────────────────
def _client() -> OpenRouterClient:
    return OpenRouterClient(api_key="or-key", base_url=OPENROUTER_BASE_URL, model="google/gemma-4-31b-it")


def _openai_body(text: str) -> dict:
    return {
        "model": "gpt-6-luna",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }


async def test_client_dev_403_answers_from_openai(dev, state, mock_http, no_backoff):
    openrouter = mock_openrouter_chat(mock_http, httpx.Response(403, json={"error": LIMIT_ERROR}))
    openai = mock_http.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=_openai_body('{"lang": "en"}')))

    result = await _client().complete_result(
        "which language?", system="sys", schema={"type": "object"}, purpose="reply_language",
        model="openai/gpt-6-luna", effort="minimal",
    )

    assert openrouter.call_count == 1
    sent = json.loads(openai.calls[0].request.content)
    assert sent["model"] == "gpt-6-luna" and sent["reasoning_effort"] == "low"
    assert "max_tokens" not in sent and sent["max_completion_tokens"] == 1024
    assert "temperature" not in sent and "provider" not in sent
    assert openai.calls[0].request.headers["Authorization"] == "Bearer sk-test-openai"
    assert result.provider == "openai" and result.model == "openai/gpt-6-luna"
    assert result.content == {"lang": "en"}
    assert len(state.writes) == 1


async def test_client_dev_recorded_limit_skips_openrouter(dev, state, mock_http, no_backoff):
    _limit_recorded(state)
    openrouter = mock_openrouter_chat(mock_http, openrouter_response("never"))
    mock_http.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=_openai_body("ok")))

    result = await _client().complete_result("hi", purpose="link_summary", model="google/gemini-3-flash")

    assert openrouter.call_count == 0
    assert result.text == "ok" and result.model == "openai/gpt-6-luna"


async def test_client_prod_403_raises_as_before(prod, state, mock_http, no_backoff):
    mock_openrouter_chat(mock_http, httpx.Response(403, json={"error": LIMIT_ERROR}))
    openai = mock_http.post(OPENAI_CHAT).mock(return_value=httpx.Response(200, json=_openai_body("ok")))

    with pytest.raises(OpenRouterError) as err:
        await _client().complete_result("hi", purpose="link_summary")

    assert err.value.status == 403
    assert not openai.called
    assert state.writes == [] and state.reads == 0


# ── embeddings over plain HTTP (no litellm in the API process) ──────
EMBED_MODEL = "openrouter/openai/text-embedding-3-small"
OPENROUTER_EMBED = f"{settings.openrouter_base_url.rstrip('/')}/embeddings"
OPENAI_EMBED = f"{OPENAI_BASE_URL}/embeddings"


def _vectors(*first: float) -> dict:
    """An embeddings answer, its items out of order (an answer is ordered by ``index``)."""
    items = [{"object": "embedding", "index": n, "embedding": [v, 0.0]} for n, v in enumerate(first)]
    return {"object": "list", "data": list(reversed(items)), "model": "openai/text-embedding-3-small",
            "usage": {"prompt_tokens": 4, "total_tokens": 4}}


@pytest.fixture()
def embed_no_backoff(monkeypatch):
    waits: list[int] = []

    async def record(attempt):
        waits.append(attempt)

    monkeypatch.setattr(openrouter_limit, "_embed_backoff", record)
    return waits


async def _embed(**kw):
    return await openrouter_limit.aembedding(
        model=kw.get("model", EMBED_MODEL), input=["a", "b"], api_key="or-key", timeout=30.0)


async def test_embedding_posts_to_openrouter_in_input_order(prod, state, mock_http):
    route = mock_http.post(OPENROUTER_EMBED).mock(return_value=httpx.Response(200, json=_vectors(1.0, 2.0)))

    answer = await _embed()

    sent = json.loads(route.calls[0].request.content)
    assert sent == {"model": "openai/text-embedding-3-small", "input": ["a", "b"], "encoding_format": "float"}
    assert route.calls[0].request.headers["Authorization"] == "Bearer or-key"
    assert [item["embedding"][0] for item in answer.data] == [1.0, 2.0]
    assert answer.usage["total_tokens"] == 4 and state.reads == 0


async def test_embedding_retries_a_5xx_and_a_network_error(prod, state, mock_http, embed_no_backoff):
    route = mock_http.post(OPENROUTER_EMBED).mock(side_effect=[
        httpx.Response(502, json={"error": {"code": 502, "message": "upstream"}}),
        httpx.ConnectError("reset"),
        httpx.Response(200, json=_vectors(1.0, 2.0)),
    ])

    answer = await _embed()

    assert route.call_count == 3 and embed_no_backoff == [1, 2]
    assert len(answer.data) == 2


@pytest.mark.parametrize("response", [
    httpx.Response(400, json={"error": {"code": 400, "message": "bad model"}}),
    httpx.Response(503, json={"error": {"code": 503, "message": "down"}}),
    httpx.Response(200, json={"error": {"code": 502, "message": "provider failed"}}),
])
async def test_embedding_failure_raises_llm_error(prod, state, mock_http, embed_no_backoff, response):
    from app.services.llm.base import LLMError

    mock_http.post(OPENROUTER_EMBED).mock(return_value=response)

    with pytest.raises(LLMError) as err:
        await _embed()

    assert err.value.status == response.json()["error"]["code"]


async def test_embedding_network_error_past_the_retries_raises(prod, state, mock_http, embed_no_backoff):
    from app.services.llm.base import LLMError

    route = mock_http.post(OPENROUTER_EMBED).mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(LLMError, match="ReadTimeout"):
        await _embed()
    assert route.call_count == openrouter_limit.EMBED_RETRIES + 1


async def test_embedding_dev_403_is_recorded_and_embedded_on_openai(dev, state, mock_http):
    mock_http.post(OPENROUTER_EMBED).mock(return_value=httpx.Response(403, json={"error": LIMIT_ERROR}))
    openai = mock_http.post(OPENAI_EMBED).mock(return_value=httpx.Response(200, json=_vectors(3.0, 4.0)))

    answer = await _embed()

    assert json.loads(openai.calls[0].request.content)["model"] == "text-embedding-3-small"
    assert openai.calls[0].request.headers["Authorization"] == "Bearer sk-test-openai"
    assert [item["embedding"][0] for item in answer.data] == [3.0, 4.0]
    assert len(state.writes) == 1 and state.writes[0]["reason"] == openrouter_limit.REASON


async def test_embedding_dev_recorded_limit_skips_openrouter(dev, state, mock_http):
    _limit_recorded(state)
    openrouter = mock_http.post(OPENROUTER_EMBED).mock(return_value=httpx.Response(200, json=_vectors(1.0, 2.0)))
    mock_http.post(OPENAI_EMBED).mock(return_value=httpx.Response(200, json=_vectors(5.0, 6.0)))

    answer = await _embed()

    assert openrouter.call_count == 0 and answer.data[0]["embedding"][0] == 5.0


async def test_embedding_prod_403_raises_and_never_reaches_openai(prod, state, mock_http):
    from app.services.llm.base import LLMError

    mock_http.post(OPENROUTER_EMBED).mock(return_value=httpx.Response(403, json={"error": LIMIT_ERROR}))
    openai = mock_http.post(OPENAI_EMBED).mock(return_value=httpx.Response(200, json=_vectors(1.0, 2.0)))

    with pytest.raises(LLMError) as err:
        await _embed()

    assert err.value.status == 403 and not openai.called and state.writes == []


# ── AI images ───────────────────────────────────────────────────

def _image_setup(monkeypatch):
    from app.services.images import generate

    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(settings, "images_stub_provider", False)
    return generate


def _png() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 80), (10, 200, 10)).save(buf, "PNG")
    return buf.getvalue()


def _images_client(seen: list, *, openrouter: httpx.Response, openai: httpx.Response | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.openai.com":
            assert openai is not None, "no OpenAI call expected"
            return openai
        return openrouter

    return httpx.Client(transport=httpx.MockTransport(handler))


def _openai_image() -> httpx.Response:
    import base64

    return httpx.Response(200, json={
        "data": [{"b64_json": base64.b64encode(_png()).decode()}],
        "usage": {"input_tokens": 15, "input_tokens_details": {"image_tokens": 0, "text_tokens": 15},
                  "output_tokens": 1551, "output_tokens_details": {"image_tokens": 1551, "text_tokens": 0}},
    })


def _image_model(model_id="google/gemini-nano-banana-3"):
    from app.services.images.models import IMAGE_MODELS

    return IMAGE_MODELS[model_id]


LIMIT_403 = httpx.Response(403, json={"error": LIMIT_ERROR})
NOT_CALLED = httpx.Response(500, json={"error": {"code": 500}})


def test_image_dev_recorded_limit_draws_on_openai_direct(dev, state, monkeypatch):
    generate = _image_setup(monkeypatch)
    _limit_recorded(state)
    seen: list = []
    got = generate.call_provider(
        "a lime", _image_model("x-ai/grok-imagine-image-2.0"), "4:5",
        client=_images_client(seen, openrouter=NOT_CALLED, openai=_openai_image()),
    )
    (request,) = seen  # OpenRouter never called
    assert str(request.url) == f"{OPENAI_BASE_URL}/images/generations"
    body = json.loads(request.content)
    assert body["model"] == standin.OPENAI_IMAGE_MODEL and body["size"] == "912x1152"
    assert request.headers["authorization"] == "Bearer sk-test-openai"
    assert got.data == _png() and got.provider == "openai" and got.model == standin.OPENAI_IMAGE_MODEL
    assert got.cost_usd == Decimal("0.000075") + Decimal("0.04653")


def test_image_dev_403_key_limit_is_recorded_and_drawn_on_openai(dev, state, monkeypatch):
    generate = _image_setup(monkeypatch)
    seen: list = []
    photo = generate.data_uri(generate.reference_jpeg(_png()))
    got = generate.call_provider(
        "make it blue", _image_model(), "16:9", images=[photo, photo], resolution="2K",
        client=_images_client(seen, openrouter=LIMIT_403, openai=_openai_image()),
    )
    assert [r.url.host for r in seen] == ["openrouter.ai", "api.openai.com"]
    edit = seen[1]
    assert str(edit.url) == f"{OPENAI_BASE_URL}/images/edits"
    assert edit.content.count(b'name="image[]"') == 2 and b"2736x1536" in edit.content
    _limit_written = state.writes[-1]
    assert _limit_written["reason"] == openrouter_limit.REASON and _limit_written["empty"] is True
    assert got.provider == "openai"


def test_image_prod_key_limit_is_provider_unavailable_never_openai(prod, state, monkeypatch, caplog):
    generate = _image_setup(monkeypatch)
    seen: list = []
    with caplog.at_level("ERROR"), pytest.raises(generate.ImageFailure) as exc:
        generate.call_provider("x", _image_model(), "1:1", client=_images_client(seen, openrouter=LIMIT_403))
    assert exc.value.code == generate.PROVIDER_UNAVAILABLE  # No Try again
    assert [r.url.host for r in seen] == ["openrouter.ai"] and state.writes == [] and state.reads == 0
    (record,) = [r for r in caplog.records if getattr(r, "failure_kind", None) == "ai_image_provider"]
    assert record.key_limit is True


def test_image_moderation_403_is_still_refused(dev, state, monkeypatch):
    generate = _image_setup(monkeypatch)
    flagged = httpx.Response(403, json={"error": {"code": 403, "message": "flagged",
                                                  "metadata": {"reasons": ["violence"]}}})
    seen: list = []
    with pytest.raises(generate.ImageFailure) as exc:
        generate.call_provider("x", _image_model(), "1:1", client=_images_client(seen, openrouter=flagged))
    assert exc.value.code == "refused_by_provider" and state.writes == [] and len(seen) == 1


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx.Response(400, json={"error": {"code": "moderation_blocked", "type": "image_generation_user_error"}}),
         "refused_by_provider"),
        (httpx.Response(400, json={"error": {"code": "invalid_value", "param": "size"}}), "provider_error"),
        (httpx.Response(500, json={"error": {"code": None}}), "provider_error"),
        (httpx.Response(200, json={"data": []}), "no_image"),
    ],
)
def test_image_openai_failures(dev, state, monkeypatch, response, code):
    generate = _image_setup(monkeypatch)
    _limit_recorded(state)
    with pytest.raises(generate.ImageFailure) as exc:
        generate.call_provider("x", _image_model(), "1:1", client=_images_client([], openrouter=NOT_CALLED, openai=response))
    assert exc.value.code == code


def test_image_openai_timeout(dev, state, monkeypatch):
    generate = _image_setup(monkeypatch)
    _limit_recorded(state)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(generate.ImageFailure) as exc:
        generate.call_provider("x", _image_model(), "1:1", client=httpx.Client(transport=httpx.MockTransport(slow)))
    assert exc.value.code == "timeout"


@cloud_only
@pytest.mark.parametrize(
    ("aspect", "side", "size"),
    [("1:1", 1024, "1024x1024"), ("4:5", 1024, "912x1152"), ("16:9", 1024, "1360x768"),
     ("1:1", 2048, "2048x2048"), ("16:9", 4096, "3840x2160"), ("1:1", 4096, "2880x2880"),
     ("9:16", 2048, "1536x2736"), ("4:5", 3840, "2576x3216")],
)
def test_image_openai_size_keeps_the_tier_area_within_openai_rules(aspect, side, size):
    from app.services.images import generate

    assert standin.openai_size(aspect, side) == size
    w, h = (int(x) for x in size.split("x"))
    assert w % 16 == 0 and h % 16 == 0 and max(w, h) <= 3840 and w * h <= standin.OPENAI_MAX_AREA
