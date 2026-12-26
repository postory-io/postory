"""Optional execution boundary and live SDK compatibility, without model/network calls.

These contracts exercise inputs at the public seams. A new product tool needs no list here;
unsupported meaningful SDK input must identify the field and the adapter to update.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from google.adk.models.llm_request import LlmRequest
from google.adk.tools import FunctionTool
from google.genai import types

from app.edition import source_files, source_path
import app
from app.services.llm import local_ai
from app.services.llm.local_ai_access import permissions
from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS
from tests.factories.config_settings import LIVE_PRODUCTION
from tests.support.local_ai_bridge import done, turn_on

APP = Path(app.__file__).resolve().parent



@pytest.fixture()
def permitted_bridge(monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    with permissions({"local_subscriptions": dict.fromkeys(local_ai.PROVIDERS, True)}):
        yield bridge


@pytest.mark.parametrize("override_url", ["", "http://bridge.test"])
def test_bridge_url_without_user_opt_in_never_imports_adapter(override_url, monkeypatch, _no_unmocked_http):
    from app.config import settings

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    monkeypatch.setattr(settings, "local_ai_bridge_url", override_url)

    def forbidden_import():
        raise AssertionError("Disabled providers must not import optional adapter code")

    from app.services.llm import local_ai_loader
    monkeypatch.setattr(local_ai_loader, "_import_adapter", forbidden_import)
    with permissions({}):
        assert not local_ai.enabled() and local_ai.provider() is None
        assert local_ai.status() == {} and local_ai.virtual_rows() == []
        assert local_ai.sections() == [] and local_ai.model_configs() == {}
    assert bridge.requests == []




def test_opted_in_user_uses_local_bridge_default_without_an_environment_override(monkeypatch, _no_unmocked_http):
    from app.config import settings

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    monkeypatch.setattr(settings, "local_ai_bridge_url", "")
    _no_unmocked_http.post("http://ai-bridge:8765/status").mock(side_effect=bridge._handle)
    with permissions({"local_subscriptions": {"codex": True}}):
        assert local_ai.enabled()
        assert bridge.requests == [], "Enabling a source must not fetch status eagerly"
        assert local_ai.status()["codex"]["state"] == "ready"
    assert bridge.bodies("/status") == [{"providers": ["codex"]}]

async def test_public_execution_methods_cannot_bypass_disabled_opt_in(monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)

    def no_optional_import(*args):
        raise AssertionError("A disabled public execution method tried to load optional code")

    from app.services.llm import local_ai_loader
    monkeypatch.setattr(local_ai_loader, "_import_adapter", no_optional_import)
    monkeypatch.setattr(local_ai, "_module", no_optional_import)
    with permissions({}):
        with pytest.raises(local_ai.SourceValidationError):
            async for _ in local_ai.generate(_request(), "claude", "fast", False):
                pytest.fail("Disabled execution yielded a model response")
        with pytest.raises(local_ai.SourceValidationError):
            await local_ai.complete("claude", prompt="hello", purpose="reply_language")
        with pytest.raises(local_ai.SourceValidationError):
            await local_ai.search("claude", "hello")
        for provider in set(local_ai.SUBSCRIPTION_IMAGE_MODELS.values()):
            with pytest.raises(local_ai.SourceValidationError):
                local_ai.draw_image(provider, "hello", "1:1", [])
    assert bridge.requests == []

@pytest.mark.parametrize(("provider", "source"), [(key, f"{key}_subscription") for key in local_ai.SLUGS
                                                  if key in BRIDGE_PROVIDERS])
async def test_only_enabled_provider_is_listed_and_probed(provider, source, monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    with permissions({"local_subscriptions": {provider: True}}):
        rows = local_ai.virtual_rows()
        assert rows and {row["section"] for row in rows} == {provider}
        with local_ai.turn(), local_ai.source(source):
            assert await local_ai.engine_for_call() == provider
    status_requests = bridge.bodies("/status")
    assert status_requests and all(body.get("providers") == [provider] for body in status_requests), status_requests


async def test_disabled_provider_selection_is_refused_without_bridge_or_api(monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    with permissions({}):
        with pytest.raises(ValueError):
            local_ai.validate_source("claude_subscription")
        assert await local_ai.engine_for_call() is None
    assert bridge.requests == []




def test_readiness_cache_cannot_expose_another_users_provider(monkeypatch, _no_unmocked_http):
    from local_ai import catalogue

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    monkeypatch.setattr(catalogue, "STATUS_TTL_S", 60)
    with permissions({"local_subscriptions": {"claude": True}}):
        assert set(local_ai.status()) == {"claude"}
    with permissions({}):
        assert local_ai.status() == {} and local_ai.virtual_rows() == []
    with permissions({"local_subscriptions": {"codex": True}}):
        assert set(local_ai.status()) == {"codex"}
    assert bridge.bodies("/status") == [{"providers": ["claude"]}, {"providers": ["codex"]}]

async def test_cached_api_models_overlay_only_the_current_users_opted_in_provider(monkeypatch, _no_unmocked_http):
    from app.agents import model_config

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    api_configs = {"sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6",
                              "reasoning_effort": None}}
    # Model a worker whose shared base catalogue loaded before anyone opted in.
    monkeypatch.setattr(model_config, "_model_configs", api_configs.copy())
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    monkeypatch.setattr(model_config, "_configs_generation", None)
    monkeypatch.setattr(model_config.direct_routes, "keys", lambda: [])
    with permissions({}):
        assert model_config.get_model_for_agent("sonnet").engine in (None, "api")
    for provider, slug in local_ai.SLUGS.items():
        if provider not in BRIDGE_PROVIDERS:  # Ollama's rows are its server's models (test_local_ai_ollama)
            continue
        with permissions({"local_subscriptions": {provider: True}}):
            model = model_config.get_model_for_agent(slug)
            assert model.engine == provider
            assert model_config.model_configs_snapshot() == api_configs
        with permissions({}):
            with pytest.raises(local_ai.SourceValidationError):
                model_config.get_model_for_agent(slug)
            assert model_config.get_model_for_agent("sonnet").engine in (None, "api")
    assert bridge.requests == [], "Building a model must not probe readiness or populate per-user global cache"


def test_stored_disabled_choices_are_refused_before_execution(monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    with permissions({}):
        for slug in local_ai.PROVIDER_OF:  # every chat slug, picture and video model of the registry
            with pytest.raises(local_ai.SourceValidationError):
                local_ai.validate_model(slug)
        with local_ai.turn():
            with pytest.raises(local_ai.SourceValidationError):
                local_ai.rebind({"models": {"slug": "claude-subscription"}})
    assert bridge.requests == []

def _body(request):
    from local_ai.adk import request_body

    return request_body(request, provider="claude", tier="fast", stream=True, effort="low", timeout=120)


def _request():
    return LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text="shared prompt")])],
                      config=types.GenerateContentConfig(system_instruction="Shared system instruction."))


def test_only_the_optional_facade_imports_the_optional_package():
    bad = []
    for path in source_files():
        if path in {APP / "services/llm/local_ai.py", APP / "services/llm/local_ai_loader.py"}:
            continue
        source = path.read_text()
        if "local_ai" not in source:  # names it nowhere: nothing to parse
            continue
        for node in ast.walk(ast.parse(source, str(path))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                # Include literal dynamic imports; normal facade imports are allowed above.
                fn = node.func
                if (isinstance(fn, ast.Attribute) and fn.attr == "import_module") or (
                        isinstance(fn, ast.Name) and fn.id == "__import__"):
                    names = [node.args[0].value]
            for name in names:
                if isinstance(name, str) and name.split(".")[0] == "local_ai":
                    bad.append(f"{source_path(path)}:{node.lineno} imports {name}")
    assert not bad, "Optional package import outside facade and its loader; use app.services.llm.local_ai:\n" + "\n".join(bad)


async def test_active_bridge_is_not_consulted_by_unselected_or_api_child_calls(permitted_bridge):
    bridge = permitted_bridge
    assert await local_ai.engine_for_call() is None  # ordinary background helper, no request context
    with local_ai.turn():
        assert await local_ai.engine_for_call() is None  # an unselected new chat
        with local_ai.source("api"):
            child = asyncio.create_task(local_ai.engine_for_call())
            assert await child is None  # request children retain the action's explicit API choice
    assert bridge.requests == [], "Unselected/API execution must not probe readiness or call any bridge endpoint"


async def test_concurrent_sources_and_nested_api_overrides_restore_independently(permitted_bridge):
    bridge = permitted_bridge
    ready = asyncio.Event()
    entered = 0

    async def call(source, engine):
        nonlocal entered
        with local_ai.turn(), local_ai.source(source):
            entered += 1
            if entered == 3:
                ready.set()
            await ready.wait()
            assert await local_ai.engine_for_call() == engine
            with local_ai.source("api"):
                assert await asyncio.create_task(local_ai.engine_for_call()) is None
            assert await local_ai.engine_for_call() == engine
        assert await local_ai.engine_for_call() is None

    await asyncio.wait_for(asyncio.gather(call("api", None), call("claude_subscription", "claude"),
                                          call("codex_subscription", "codex")), timeout=10)
    assert not bridge.bodies("/generate")
    assert await local_ai.engine_for_call() is None


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_exception_and_cancellation_reset_source(failure, permitted_bridge):
    with local_ai.turn(), local_ai.source("claude_subscription"):
        assert await local_ai.engine_for_call() == "claude"
        with pytest.raises(failure):
            with local_ai.source("codex_subscription"):
                assert await local_ai.engine_for_call() == "codex"
                raise failure()
        assert await local_ai.engine_for_call() == "claude"
    assert await local_ai.engine_for_call() is None



async def test_cancelling_a_subscription_task_cannot_rebind_its_api_parent(permitted_bridge):
    entered = asyncio.Event()
    cleaned = []

    async def subscription_task():
        try:
            with local_ai.turn(), local_ai.source("codex_subscription"):
                assert await local_ai.engine_for_call() == "codex"
                entered.set()
                await asyncio.Future()
        finally:
            cleaned.append(await local_ai.engine_for_call())

    with local_ai.turn(), local_ai.source("api"):
        child = asyncio.create_task(subscription_task())
        try:
            await asyncio.wait_for(entered.wait(), timeout=10)
            assert await local_ai.engine_for_call() is None
        finally:
            child.cancel()
            with pytest.raises(asyncio.CancelledError):
                await child
        assert await local_ai.engine_for_call() is None
    assert cleaned == [None]

def test_new_product_tool_uses_its_live_sdk_declaration_without_registration():
    def future_product_action(text: str, enabled: bool, labels: list[str]) -> dict:
        """An ordinary tool introduced after the adapter was built."""
        raise AssertionError("Serializing a declaration must never execute a product tool")

    sdk_tool = FunctionTool(future_product_action)
    declaration = sdk_tool._get_declaration()
    request = _request()
    request.config.tools = [types.Tool(function_declarations=[declaration])]
    body = _body(request)
    [tool] = body["tools"]
    assert tool["name"] == sdk_tool.name == "future_product_action"
    assert tool["description"] == declaration.description
    properties = tool["input_schema"]["properties"]
    assert set(properties) == {"text", "enabled", "labels"}
    assert properties["text"]["type"] == "string" and properties["enabled"]["type"] == "boolean"
    assert properties["labels"]["type"] == "array" and properties["labels"]["items"]["type"] == "string"
    assert set(tool["input_schema"]["required"]) == {"text", "enabled", "labels"}


def test_sdk_history_tool_ids_arguments_images_and_schema_round_trip():
    from local_ai.adk import final_response

    args = {"text": "café", "nested": {"enabled": False, "count": 0}, "labels": ["a", "b"]}
    image = b"\x89PNG\r\n\x1a\ncontract"
    request = _request()
    request.contents.extend([
        types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(
            id="opaque-call-id", name="future_product_action", args=args))]),
        types.Content(role="user", parts=[
            types.Part(function_response=types.FunctionResponse(
                id="opaque-call-id", name="future_product_action", response={"ok": True, "result": args})),
            types.Part(inline_data=types.Blob(data=image, mime_type="image/png")),
        ]),
    ])
    schema = {"type": "object", "properties": {"kept": {"type": "boolean", "default": False}}}
    request.config.response_json_schema = schema
    body = _body(request)
    assert body["system"] == "Shared system instruction."
    assert body["messages"][0]["parts"] == [{"type": "text", "text": "shared prompt"}]
    assert body["messages"][1]["parts"] == [{
        "type": "tool_call", "id": "opaque-call-id", "name": "future_product_action", "args": args}]
    assert body["messages"][2]["parts"] == [
        {"type": "tool_result", "id": "opaque-call-id", "name": "future_product_action",
         "result": {"ok": True, "result": args}},
        {"type": "image", "mime_type": "image/png", "data": base64.b64encode(image).decode()},
    ]
    assert body["output_schema"] == schema
    response = final_response(done("", tool_calls=[{
        "id": "opaque-call-id", "name": "future_product_action", "args": args}]), "claude")
    [part] = response.content.parts
    assert part.function_call.id == "opaque-call-id" and part.function_call.args == args
    assert response.usage_metadata.prompt_token_count == 200
    assert response.usage_metadata.candidates_token_count == 12


@pytest.mark.parametrize("location", ["request", "config", "part"])
def test_new_meaningful_sdk_fields_fail_with_an_actionable_adapter_message(location):
    request = _request()
    target = {"request": request, "config": request.config, "part": request.contents[0].parts[0]}[location]
    # Model an SDK upgrade exposing a new meaningful field. Normal constructors would discard
    # an unknown field today, which could give a false green without testing the adapter at all.
    object.__setattr__(target, "__pydantic_extra__", {"future_execution_control": {"enabled": True}})
    with pytest.raises(ValueError) as exc:
        _body(request)
    message = str(exc.value)
    assert "future_execution_control" in message and "local_ai/adk.py" in message, message
    assert "update" in message.lower(), message


def test_unsupported_meaningful_sdk_part_never_disappears_silently():
    request = _request()
    request.contents[0].parts = [types.Part(inline_data=types.Blob(data=b"audio", mime_type="audio/wav"))]
    with pytest.raises(ValueError) as exc:
        _body(request)
    message = str(exc.value)
    assert "audio/wav" in message and "local_ai/adk.py" in message, message


def test_unset_new_sdk_fields_and_known_api_transport_knobs_do_not_block_subscription():
    request = _request()
    request.config.temperature = 0.2
    request.config.max_output_tokens = 400
    request.config.labels = {"trace": "contract"}
    for target in (request, request.config, request.contents[0].parts[0]):
        object.__setattr__(target, "__pydantic_extra__", {"future_unused_field": None})
    body = _body(request)
    assert body["system"] == "Shared system instruction."
    assert body["messages"][0]["parts"] == [{"type": "text", "text": "shared prompt"}]
