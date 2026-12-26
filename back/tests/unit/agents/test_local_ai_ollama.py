"""Ollama as a local provider: its registry rows, its address and key, reading a server's models,
the refusals a user meets, and its calls — against a fake server (httpx MockTransport), never a model."""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from app.api.routes import local_ai as routes
from app.schemas.local_ai import OllamaServerCheck, OllamaSettingsUpdate
from app.services.coded_http_error import CodedHTTPException
from app.services.llm import local_ai, local_ai_access
from app.services.llm.local_ai_access import permissions
from app.services.llm.local_ai_contracts import (
    BRIDGE_PROVIDERS, PROVIDER_OF, PROVIDERS, SERVER_CALL_BUDGET_S, call_budget, server_model_of,
)
from app.services.llm.local_ai_errors import LOGGED_OUT, MISSING_MODEL, NO_TOOLS, TIMEOUT, UNAVAILABLE, SubscriptionError
from local_ai import catalogue, ollama, runtime

BASE = "http://ollama.test:11434"
OWN = "https://ollama.example.com"
QWEN = "ollama-subscription-qwen3:14b"


def _prefs(models=("qwen3:14b",), base_url=BASE):
    return {"local_subscriptions": {"ollama": True}, "ollama": {"base_url": base_url, "models": list(models)}}


class FakeServer:
    """An Ollama server: ``/api/tags`` and ``/api/show`` from ``models`` ({name: capabilities or None}); every request
    is recorded with its Authorization header."""

    def __init__(self, models=None, status=200, redirect=False):
        self.models = {"qwen3:14b": ["completion", "tools"]} if models is None else models
        self.status = status
        self.redirect = redirect
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.redirect:
            return httpx.Response(307, headers={"location": "http://169.254.169.254/latest"})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "nope"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": n, "size": 9_300_000_000, "details": {"family": "qwen3", "parameter_size": "14.8B"}}
                for n in self.models]})
        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]
            caps = self.models.get(name)
            if caps is None:
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json={"capabilities": caps, "model_info": {"qwen3.context_length": 40960}})
        return httpx.Response(404)


@pytest.fixture
def server(monkeypatch):
    """Every client the adapter makes talks to one fake server."""
    fake = FakeServer()
    real_client, real_async = httpx.Client, httpx.AsyncClient

    class Client(real_client):
        def __init__(self, *args, **kwargs):
            assert kwargs.get("follow_redirects") is False
            super().__init__(*args, transport=httpx.MockTransport(fake), **kwargs)

    class AsyncClient(real_async):
        def __init__(self, *args, **kwargs):
            if "transport" not in kwargs:  # the adapter's own client; another library's stays its own
                assert kwargs.get("follow_redirects") is False
                kwargs["transport"] = httpx.MockTransport(fake)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(ollama.httpx, "Client", Client)
    monkeypatch.setattr(ollama.httpx, "AsyncClient", AsyncClient)
    ollama.forget_status()
    yield fake
    ollama.forget_status()


@pytest.fixture
def key(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ollama_url", OWN + "/")
    monkeypatch.setattr(settings, "ollama_api_key", "sk-secret")


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(local_ai_access, "ollama_available", lambda: True)


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #
def test_a_server_model_id_resolves_to_ollama_and_its_model():
    assert PROVIDER_OF.get(QWEN) == "ollama" and QWEN in PROVIDER_OF and PROVIDER_OF[QWEN] == "ollama"
    assert server_model_of(QWEN) == "qwen3:14b"
    assert server_model_of("ollama-subscription-hf.co/org/m:Q4_K_M") == "hf.co/org/m:Q4_K_M"
    assert server_model_of("ollama-subscription") is None and server_model_of("claude-subscription") is None
    assert PROVIDER_OF.get("sonnet") is None and "ollama" not in BRIDGE_PROVIDERS
    assert PROVIDERS["ollama"].transport == "ollama" and PROVIDERS["ollama"].source == "ollama_subscription"


def test_an_ollama_operation_gets_time_for_a_cold_load_and_others_keep_theirs():
    assert call_budget("ollama_subscription", 30) == SERVER_CALL_BUDGET_S > 30
    assert call_budget("claude_subscription", 30) == 30 and call_budget("api", 30) == 30 and call_budget(None, 30) == 30


# --------------------------------------------------------------------------- #
# The address and the key
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,clean", [
    ("", ollama.DEFAULT_BASE_URL),
    ("http://localhost:11434/", "http://localhost:11434"),
    ("http://10.0.0.5:11434/v1", "http://10.0.0.5:11434"),
    ("https://box.example.com/ollama/api/", "https://box.example.com/ollama"),
])
def test_an_address_is_stored_clean(raw, clean):
    assert ollama.clean_base_url(raw) == clean


@pytest.mark.parametrize("raw", ["ftp://x", "http://", "http://u:p@host:11434", "http://host?x=1", "http://host:abc"])
def test_an_unfit_address_is_refused_with_its_reason(raw):
    with pytest.raises(ValueError):
        ollama.clean_base_url(raw)


def test_the_key_goes_only_to_the_address_the_environment_names(key):
    assert ollama.api_key(OWN) == "sk-secret"
    assert ollama.api_key(BASE) is None and ollama.api_key(OWN + ":8443") is None and ollama.api_key(OWN + "/x") is None
    assert ollama.default_base_url() == OWN


def test_listing_another_address_sends_no_key_and_the_own_one_does(server, key):
    ollama.list_models(BASE)
    assert server.requests and all("authorization" not in r.headers for r in server.requests)
    server.requests.clear()
    ollama.list_models(OWN)
    assert server.requests and all(r.headers["authorization"] == "Bearer sk-secret" for r in server.requests)


def test_a_call_to_another_address_carries_no_key(key):
    route = ollama._route({"base_url": BASE, "models": ["qwen3:14b"]}, "qwen3:14b", "chat", None)
    assert route["api_key"] == "ollama" and route["client"].api_key == "ollama"
    asyncio.run(route["client"].close())


# --------------------------------------------------------------------------- #
# Reading a server's models
# --------------------------------------------------------------------------- #
def test_the_models_say_whether_they_call_tools(server):
    server.models = {"qwen3:14b": ["completion", "tools"], "gemma3:4b": ["completion", "vision"], "old:1b": None}
    models = {m["name"]: m for m in ollama.list_models(BASE)}
    assert models["qwen3:14b"]["tools"] is True and models["qwen3:14b"]["context_length"] == 40960
    assert models["gemma3:4b"]["tools"] is False and models["gemma3:4b"]["vision"] is True
    assert models["old:1b"]["tools"] is None  # the server does not say
    assert models["qwen3:14b"]["parameters"] == "14.8B" and models["qwen3:14b"]["size"] == 9_300_000_000


@pytest.mark.parametrize("status,state", [(401, LOGGED_OUT), (500, UNAVAILABLE)])
def test_a_refusing_server_reads_as_its_state(server, status, state):
    server.status = status
    assert ollama.status({"base_url": BASE, "models": ["qwen3:14b"]})["state"] == state


def test_a_server_that_is_down_reads_as_unavailable(monkeypatch):
    def down(request):
        raise httpx.ConnectError("refused", request=request)
    real = httpx.Client
    monkeypatch.setattr(ollama.httpx, "Client", lambda *a, **k: real(*a, transport=httpx.MockTransport(down), **k))
    ollama.forget_status()
    row = ollama.status({"base_url": BASE, "models": ["qwen3:14b"]})
    assert row["state"] == UNAVAILABLE and row["models"] == []
    with pytest.raises(SubscriptionError) as raised:
        ollama.list_models(BASE)
    assert raised.value.code == UNAVAILABLE


def test_a_redirect_is_never_followed(server):
    server.redirect = True
    with pytest.raises(SubscriptionError):
        ollama.list_models(BASE)
    assert len(server.requests) == 1


def test_status_is_cached_by_config_and_a_save_reads_afresh(server):
    config = {"base_url": BASE, "models": ["qwen3:14b"]}
    ollama.status(config)
    ollama.status(config)
    assert len(server.requests) == 1
    ollama.status({**config, "models": []})
    assert len(server.requests) == 2
    ollama.forget_status()
    ollama.status(config)
    assert len(server.requests) == 3


# --------------------------------------------------------------------------- #
# Which model a call runs
# --------------------------------------------------------------------------- #
def test_a_call_runs_the_first_turned_on_model_the_server_still_has(server):
    server.models = {"llama3.2:3b": ["completion", "tools"]}
    config = {"base_url": BASE, "models": ["qwen3:14b", "llama3.2:3b"]}
    assert ollama._model_for(config, None) == "llama3.2:3b"
    with pytest.raises(SubscriptionError) as raised:
        ollama._model_for(config, "qwen3:14b")
    assert (raised.value.code, raised.value.detail) == (MISSING_MODEL, "qwen3:14b")
    assert "isn't on your Ollama server" in raised.value.user_message


def test_with_none_left_on_the_server_a_call_is_refused(server):
    server.models = {}
    with pytest.raises(SubscriptionError) as raised:
        ollama._model_for({"base_url": BASE, "models": ["qwen3:14b"]}, None)
    assert raised.value.code == MISSING_MODEL


def test_a_model_not_turned_on_is_refused_even_if_the_server_has_it(server):
    with pytest.raises(SubscriptionError):
        ollama._model_for({"base_url": BASE, "models": []}, "qwen3:14b")


def test_a_call_has_no_retry_and_the_tiers_deadline():
    route = ollama._route({"base_url": BASE, "models": ["qwen3:14b"]}, "qwen3:14b", "writing", None, timeout=30)
    assert route["max_retries"] == 0 and route["client"].max_retries == 0
    assert route["timeout"] == ollama.TIER_TIMEOUT_S["writing"]
    assert route["model"] == "openai/qwen3:14b" and route["api_base"] == f"{BASE}/v1"
    # No keep_alive: how long the model stays in the owner's memory is their server's setting, never ours.
    assert route["extra_body"] == {"reasoning_effort": "low"}
    asyncio.run(route["client"].close())


@pytest.mark.parametrize("make,code", [
    (lambda lite: lite.Timeout("slow", model="m", llm_provider="openai"), TIMEOUT),
    (lambda lite: TimeoutError(), TIMEOUT),
    (lambda lite: lite.AuthenticationError("no", llm_provider="openai", model="m"), LOGGED_OUT),
    (lambda lite: lite.NotFoundError("gone", llm_provider="openai", model="m"), MISSING_MODEL),
    (lambda lite: lite.BadRequestError("registry.ollama.ai/library/gemma3:4b does not support tools",
                                       model="m", llm_provider="openai"), NO_TOOLS),
    (lambda lite: lite.APIConnectionError("down", llm_provider="openai", model="m"), UNAVAILABLE),
])
def test_a_failed_call_is_its_typed_refusal(make, code):
    from litellm import exceptions as lite
    refused = ollama.error_of(make(lite), "qwen3:14b")
    assert refused.code == code and refused.provider == "ollama" and refused.user_message


def test_a_redirecting_server_gets_one_request_and_no_second(server):
    server.redirect = True
    server.models = {"qwen3:14b": ["completion", "tools"]}
    config = {"base_url": BASE, "models": ["qwen3:14b"]}
    ollama.forget_status()
    server.redirect = False
    ollama.status(config)  # the inventory, cached
    server.redirect = True
    server.requests.clear()
    with pytest.raises(SubscriptionError):
        asyncio.run(ollama.complete(config=config, model="qwen3:14b", prompt="hi", purpose="post_formatter",
                                    timeout=30))
    assert len(server.requests) == 1 and server.requests[0].url.path == "/v1/chat/completions"


def test_a_photo_for_a_model_that_cannot_see_is_refused_before_the_call(server):
    server.models = {"qwen3:14b": ["completion", "tools"]}
    config = {"base_url": BASE, "models": ["qwen3:14b"]}
    server.requests.clear()
    with pytest.raises(SubscriptionError) as refused:
        asyncio.run(ollama.complete(config=config, model="qwen3:14b", prompt="hi", purpose="post_formatter",
                                    image_urls=["https://cdn.example.com/a.png"], timeout=30))
    assert refused.value.code == "no_vision" and "qwen3:14b" in refused.value.user_message
    assert "/v1/chat/completions" not in [r.url.path for r in server.requests]


# --------------------------------------------------------------------------- #
# Menus and choices
# --------------------------------------------------------------------------- #
def test_menu_rows_read_no_server(on, monkeypatch):
    def no_http(*a, **k):
        raise AssertionError("a request path read the server")
    monkeypatch.setattr(ollama.httpx, "Client", no_http)
    with permissions(_prefs(("qwen3:14b", "hf.co/org/m:Q4_K_M"))):
        slugs = [r["slug"] for r in catalogue.virtual_rows()]
        assert slugs == [QWEN, "ollama-subscription-hf.co/org/m:Q4_K_M"]
        assert catalogue.model_configs()[QWEN]["name"] == "qwen3:14b (Ollama)"
        assert catalogue.writer_of(QWEN) == "qwen3:14b"


def test_a_model_gone_from_the_server_is_off_on_its_row(on, server):
    server.models = {"qwen3:14b": ["completion", "tools"]}
    with permissions(_prefs(("qwen3:14b", "llama3.2:3b"))):
        assert catalogue.gone_rows() == {"ollama-subscription-llama3.2:3b"}


def test_a_stale_or_bare_choice_is_refused_never_the_default(on):
    with permissions(_prefs(("qwen3:14b",))):
        assert local_ai.validate_model(QWEN) == "ollama"
        for slug in ("ollama-subscription-llama3.2:3b", "ollama-subscription"):
            with pytest.raises(local_ai.SourceValidationError):
                local_ai.validate_model(slug)
    with permissions(_prefs(())):  # turned off after the turn was queued
        with pytest.raises(local_ai.SourceValidationError):
            local_ai.validate_model(QWEN)
    with permissions({"ollama": _prefs()["ollama"]}):  # Ollama itself switched off
        with pytest.raises(local_ai.SourceValidationError):
            local_ai.validate_model(QWEN)


def test_a_stale_choice_never_falls_back_to_an_api_model(on, monkeypatch):
    from app.agents import model_config
    monkeypatch.setattr(model_config, "_ensure_configs", lambda: None)
    monkeypatch.setattr(model_config, "_model_configs", {"claude-sonnet-5.6": {"provider": "anthropic"}})
    with permissions(_prefs(("qwen3:14b",))):
        assert model_config._get_config(QWEN)["api_name"] == "ollama"
        with pytest.raises(local_ai.SourceValidationError):
            model_config._get_config("ollama-subscription-llama3.2:3b")


@pytest.mark.parametrize("model", ["qwen3:14b", "hf.co/org/m:Q4_K_M", "llama3.2", "a.b-c:d/e"])
def test_any_model_name_makes_a_writer_node(model):
    from google.adk.agents import Agent

    from app.agents.graph.pipeline.writers import _writer_name, slug_from_writer_name
    slug = f"ollama-subscription-{model}"
    name = _writer_name(slug)
    Agent(name=name, model="gemini-2.5-flash", instruction="x")  # ADK takes it
    assert slug_from_writer_name(name) == slug
    assert _writer_name("ollama-subscription-a.b-c:d/e") != _writer_name("ollama-subscription-a.b-c:d_e")


# --------------------------------------------------------------------------- #
# The turn engine
# --------------------------------------------------------------------------- #
def test_an_ollama_turn_never_reaches_the_bridge(on, monkeypatch):
    seen = {}

    async def fake_generate(llm_request, **kwargs):
        seen.update(kwargs)
        yield SimpleNamespace(partial=False, model_version="qwen3:14b", usage_metadata=None)

    def no_bridge(*a, **k):
        raise AssertionError("the bridge was called")

    monkeypatch.setattr(ollama, "generate", fake_generate)
    monkeypatch.setattr("local_ai.adk.generate", no_bridge)
    monkeypatch.setattr(runtime, "persist_usage", lambda: asyncio.sleep(0))

    async def run():
        return [r async for r in runtime.generate(SimpleNamespace(), "ollama", "writing", False, writer="qwen3:14b")]

    with permissions(_prefs()):
        assert len(asyncio.run(run())) == 1
    assert seen["model"] == "qwen3:14b" and seen["config"]["base_url"] == BASE and seen["tier"] == "writing"


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _owner(prefs=None, admin=True):
    return SimpleNamespace(agent_preferences=prefs or {}, is_admin=admin)


@pytest.fixture
def module(on, server, monkeypatch):
    saved = {}

    def update(db, user, preferences):
        saved.update(preferences)
        user.agent_preferences = {**user.agent_preferences, **preferences}
        return user.agent_preferences

    monkeypatch.setattr("app.services.creator_settings.update_agent_preferences", update)
    return SimpleNamespace(m=routes._ollama_owner(_owner()), saved=saved)


def test_settings_are_for_the_owner_and_hidden_where_ollama_is_off(monkeypatch):
    monkeypatch.setattr(routes, "may_opt_in", lambda user: bool(user.is_admin))  # the open edition's rule
    monkeypatch.setattr(local_ai_access, "ollama_available", lambda: False)
    with pytest.raises(Exception) as raised:
        routes._ollama_owner(_owner())
    assert raised.value.status_code == 404
    monkeypatch.setattr(local_ai_access, "ollama_available", lambda: True)
    with pytest.raises(CodedHTTPException) as raised:
        routes._ollama_owner(_owner(admin=False))
    assert raised.value.status_code == 403


def test_saving_keeps_an_address_and_models_and_never_a_key(module, key):
    user = _owner()
    out = routes.save_ollama(OllamaSettingsUpdate(base_url=BASE + "/v1", models=["qwen3:14b"]), user, None, module.m)
    assert module.saved == {"ollama": {"base_url": BASE, "models": ["qwen3:14b"]}}
    assert out.base_url == BASE and out.models == ["qwen3:14b"] and out.state == "ready" and out.has_key is False


@pytest.mark.parametrize("models,code", [
    ({"gemma3:4b": ["completion", "vision"]}, "ollama_model_no_tools"),
    ({}, "ollama_model_missing"),
    ({"x" * 90: ["completion", "tools"]}, "ollama_model_name_too_long"),
])
def test_a_model_that_cannot_run_the_agent_is_refused_by_name(module, server, models, code):
    server.models = models
    name = next(iter(models), "qwen3:14b")
    with pytest.raises(CodedHTTPException) as raised:
        routes.save_ollama(OllamaSettingsUpdate(base_url=BASE, models=[name]), _owner(), None, module.m)
    assert raised.value.status_code == 422 and raised.value.body()["code"] == code
    assert raised.value.body()["model"] == name and module.saved == {}


def test_checking_a_server_lists_its_models_or_says_why_not(module, server):
    listed = routes.check_ollama(OllamaServerCheck(base_url=BASE), _owner(), module.m)
    assert [m.name for m in listed.models] == ["qwen3:14b"] and listed.models[0].fits
    server.status = 401
    with pytest.raises(CodedHTTPException) as raised:
        routes.check_ollama(OllamaServerCheck(base_url=BASE), _owner(), module.m)
    assert raised.value.body()["code"] == "ollama_key_refused"
    with pytest.raises(CodedHTTPException) as raised:
        routes.check_ollama(OllamaServerCheck(base_url="file:///etc/passwd"), _owner(), module.m)
    assert raised.value.body()["code"] == "ollama_bad_address"


def test_a_gone_model_is_named_in_settings(module, server):
    server.models = {"qwen3:14b": ["completion", "tools"]}
    out = routes._settings(module.m, {"base_url": BASE, "models": ["qwen3:14b", "llama3.2:3b"]})
    assert out.missing == ["llama3.2:3b"]


# --------------------------------------------------------------------------- #
# A refusal before a turn is queued
# --------------------------------------------------------------------------- #
def test_a_refusal_met_before_a_turn_is_a_coded_503_not_a_500():
    from app.main import subscription_refusal_handler
    response = asyncio.run(subscription_refusal_handler(None, SubscriptionError("ollama", UNAVAILABLE)))
    body = json.loads(response.body)
    assert response.status_code == 503 and body["code"] == "local_subscription_refused"
    assert body["provider"] == "ollama" and "Ollama" in body["detail"]


def test_an_mcp_refusal_says_its_line():
    from app.mcp.errors import _error_body
    try:
        try:
            raise SubscriptionError("ollama", MISSING_MODEL, detail="qwen3:14b")
        except SubscriptionError as exc:
            raise RuntimeError("tool failed") from exc
    except RuntimeError as wrapped:
        body = _error_body(wrapped)
    assert body["code"] == "local_subscription_refused" and "qwen3:14b" in body["message"]


def test_an_unreachable_server_does_not_hold_the_event_loop(on, monkeypatch):
    """A model check on a cold cache reads the server off the loop: another request's work goes on meanwhile."""
    asked, loop_went_on, seen = threading.Event(), threading.Event(), []

    def slow(*a, **k):
        asked.set()
        seen.append(loop_went_on.wait(2))  # set only by the loop: never, when this call holds it
        return {"state": "ready", "models": []}
    monkeypatch.setattr(ollama, "status", slow)

    async def run():
        async def other_request():
            while not asked.is_set():
                await asyncio.sleep(0)
            loop_went_on.set()

        task = asyncio.create_task(other_request())
        with pytest.raises(SubscriptionError):
            async for _ in ollama.generate(SimpleNamespace(), config={"base_url": BASE, "models": ["qwen3:14b"]},
                                           model="qwen3:14b", tier="chat", stream=False):
                pass
        task.cancel()

    asyncio.run(run())
    assert seen and all(seen)


def test_a_turn_answered_by_the_server_keeps_the_chats_ollama_model(monkeypatch):
    from app.agents import model_config
    from app.services.agent_turn_model import answered_slug
    monkeypatch.setattr(model_config, "model_configs_snapshot", lambda: {})
    assert answered_slug("local_ai/ollama", QWEN) == QWEN
    assert answered_slug("local_ai/claude", QWEN) is None
