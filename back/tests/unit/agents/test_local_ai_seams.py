"""The seams that put the text side on a local Claude or Codex subscription
(``services/llm/local_ai``, ``back/local_ai``), against a fake bridge — no model is called.

Each agent's tier is the table in ``local_ai/README.md`` ("Which model does what"):
writing for post text, chat for answers and fact checks, fast for routers, planners and helpers.
"""

from __future__ import annotations

import httpx
import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.agents.retrying_llm import RetryingLiteLlm
from app.services.llm import local_ai
from tests.support.local_ai_bridge import done, turn_on

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")


@pytest.fixture()
def bridge(monkeypatch, _no_unmocked_http):
    fake = turn_on(monkeypatch, _no_unmocked_http)
    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "claude-subscription"}})
        yield fake


def _no_api(monkeypatch):
    """Any step onto an API route fails the test."""
    def refuse(self, *a, **k):
        raise AssertionError("an API route was tried on a local subscription")

    monkeypatch.setattr(RetryingLiteLlm, "routes", refuse)


def _request() -> LlmRequest:
    tool = types.Tool(function_declarations=[types.FunctionDeclaration(
        name="create_post", description="Make a post",
        parameters=types.Schema(type="OBJECT", properties={"text": types.Schema(type="STRING")}),
    )])
    return LlmRequest(
        contents=[
            types.Content(role="user", parts=[
                types.Part(text="Write about Postory"),
                types.Part(inline_data=types.Blob(mime_type="image/png", data=b"\x89PNG")),
            ]),
            types.Content(role="model", parts=[
                types.Part(text="private notes", thought=True),
                types.Part(function_call=types.FunctionCall(id="c1", name="create_post", args={"text": "x"})),
            ]),
            types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
                id="c1", name="create_post", response={"ok": True}))]),
        ],
        config=types.GenerateContentConfig(system_instruction="You are Postory.", tools=[tool],
                                           response_json_schema={"type": "object"}),
    )


async def _collect(model, request, stream=False):
    return [r async for r in model.generate_content_async(request, stream)]


# --------------------------------------------------------------------------- #
# The ADK seam: LlmRequest -> /generate -> LlmResponse
# --------------------------------------------------------------------------- #
async def test_an_adk_call_goes_to_the_bridge_whole_and_comes_back_as_adk_responses(bridge, monkeypatch):
    _no_api(monkeypatch)
    bridge.lines = [{"type": "text_delta", "text": "Hel"}, {"type": "text_delta", "text": "lo"},
                    done("Hello", tool_calls=[{"id": "c2", "name": "create_post", "args": {"text": "y"}}])]
    model = RetryingLiteLlm(model="openrouter/google/gemini-helium", tier="writing",
                            extra_body={"reasoning": {"effort": "max"}})

    responses = await _collect(model, _request(), stream=True)

    body = bridge.bodies("/generate")[0]
    assert (body["provider"], body["tier"], body["stream"], body["effort"], body["timeout"]) == (
        "claude", "writing", True, "high", 240)
    assert body["system"] == "You are Postory."
    assert [m["role"] for m in body["messages"]] == ["user", "model", "user"]
    assert [p["type"] for p in body["messages"][0]["parts"]] == ["text", "image"]
    assert body["messages"][1]["parts"] == [{"type": "tool_call", "id": "c1", "name": "create_post", "args": {"text": "x"}}]
    assert body["messages"][2]["parts"][0]["type"] == "tool_result"
    assert body["tools"][0]["name"] == "create_post" and body["output_schema"] == {"type": "object"}

    assert [r.partial for r in responses] == [True, True, False]
    final = responses[-1]
    assert final.content.parts[0].text == "Hello"
    assert final.content.parts[1].function_call.name == "create_post"
    # Memory compaction reads the prompt tokens without the CLI's own overhead.
    assert final.usage_metadata.prompt_token_count == 200
    assert final.custom_metadata["llm_route"] == "local_ai/claude"


async def test_a_pydantic_output_schema_reaches_the_bridge_as_json_schema(bridge, monkeypatch):
    from pydantic import BaseModel

    class Plan(BaseModel):
        title: str

    _no_api(monkeypatch)
    request = LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text="plan")])],
                         config=types.GenerateContentConfig(response_schema=Plan))
    await _collect(RetryingLiteLlm(model="openrouter/x", tier="fast"), request)
    schema = bridge.bodies("/generate")[0]["output_schema"]
    assert schema["properties"]["title"]["type"] == "string"


# --------------------------------------------------------------------------- #
# The single-call seam: LLMClient.complete_result
# --------------------------------------------------------------------------- #
async def test_a_single_call_goes_to_the_bridge_with_its_purposes_tier_and_a_raised_deadline(bridge, monkeypatch):
    from app.services.llm.client import LLMClient

    tracked = []
    monkeypatch.setattr("app.services.llm.openrouter.track_llm_call", lambda **kw: tracked.append(kw))
    bridge.lines = [done("", structured={"keep": True})]

    result = await LLMClient().complete_result("Is it kept?", system="Check.", schema={"type": "object"},
                                               purpose="edit_keep_check", timeout=8)

    body = bridge.bodies("/generate")[0]
    assert (body["tier"], body["timeout"], body["stream"]) == ("fast", 90, False)
    assert body["messages"] == [{"role": "user", "parts": [{"type": "text", "text": "Is it kept?"}]}]
    assert result.content == {"keep": True} and result.provider == "local_ai" and result.cost_usd is None
    assert result.prompt_tokens == 200 and tracked[0]["provider"] == "local_ai"


# --------------------------------------------------------------------------- #
# Each agent's tier (the plan's table)
# --------------------------------------------------------------------------- #
def test_each_agent_is_built_on_its_tier():
    from app.agents.graph import intent_router
    from app.agents.graph.consultant import create_consultant_agent
    from app.agents.graph.studio_reply import create_studio_reply_agent
    from app.agents.graph.agent_v2.memory import compaction_config
    from app.agents.graph.agent_v2.model import chat_model
    from app.agents.graph.pipeline import edit_plan_resolution, image_planner, manage, planner, schedule, thread_edits
    from app.agents.model_config import fast_model

    assert intent_router.ROUTER_MODEL.tier == "fast"
    assert thread_edits.THREAD_PLANNER_MODEL.tier == "writing"
    for fast in (planner.PLANNER_MODEL, edit_plan_resolution.EDIT_PLANNER_MODEL, schedule.SCHEDULE_PLANNER_MODEL,
                 image_planner.IMAGE_PLANNER_MODEL, manage.MANAGE_PLANNER_MODEL, fast_model(),
                 compaction_config().summarizer._llm):
        assert fast.tier == "fast"
    for chat in (create_consultant_agent().model, create_studio_reply_agent().model, chat_model()):
        assert chat.tier == "chat"


def test_a_writer_built_for_a_slug_is_on_the_writing_tier(configs):
    from app.agents.model_config import get_model_for_agent

    assert get_model_for_agent("sonnet").tier == "writing"
    assert get_model_for_agent("claude-subscription").tier == "writing"


# --------------------------------------------------------------------------- #
# The engine of a call: an explicit model beats the default; the turn rebinds
# --------------------------------------------------------------------------- #
@pytest.fixture()
def configs(bridge, monkeypatch):
    from app.agents import model_config

    rows = {"sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": None},
            **local_ai.model_configs()}
    monkeypatch.setattr(model_config, "_model_configs", rows)
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    return rows


async def test_an_api_model_a_user_named_stays_on_the_api_and_a_subscription_model_on_its_own(configs):
    from app.agents.model_config import get_model_for_agent

    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "codex-subscription"}})
        assert await local_ai.engine_for_call(get_model_for_agent("sonnet")._engine) is None  # the API
        assert await local_ai.engine_for_call(get_model_for_agent("sonnet", user_picked=False)._engine) == "codex"
        assert await local_ai.engine_for_call(get_model_for_agent("claude-subscription")._engine) == "claude"


async def test_the_turns_engine_follows_its_effective_model_and_no_model_takes_the_default(bridge, monkeypatch):
    from app.agents.action_settings import clear_action_settings, set_action_settings
    state = {"models": {"slug": "codex-subscription"}}
    with local_ai.turn():
        assert await local_ai.engine_for_call() == "claude"  # nothing bound yet: the first ready one
        local_ai.rebind(state)
        assert await local_ai.engine_for_call() == "codex"
        set_action_settings(state, model="sonnet")  # this action's words name an API model
        assert await local_ai.engine_for_call() is None
        clear_action_settings(state)
        assert await local_ai.engine_for_call() == "codex"
    with local_ai.source("api"):
        assert await local_ai.engine_for_call() is None


# --------------------------------------------------------------------------- #
# Errors: the subscription's own line, no retry, no API after it
# --------------------------------------------------------------------------- #
async def test_a_refusal_raises_its_line_once_and_every_later_call_of_the_turn_fails_at_once(bridge, monkeypatch):
    _no_api(monkeypatch)
    bridge.states["claude"] = "logged_out"
    bridge.lines = [{"type": "error", "code": "logged_out", "message": "not logged in"}]
    model = RetryingLiteLlm(model="openrouter/x", tier="chat")

    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "claude-subscription"}})  # unbound, a logged-out one is skipped
        with pytest.raises(local_ai.SubscriptionError) as first:
            await _collect(model, _request())
        with pytest.raises(local_ai.SubscriptionError) as again:
            await _collect(model, _request())
        with pytest.raises(local_ai.SubscriptionError):
            local_ai.raise_if_failed()  # a step that swallowed it still fails the turn

    assert again.value is first.value and len(bridge.bodies("/generate")) == 0
    assert first.value.code == "logged_out"
    assert first.value.user_message == (
        "Your Claude subscription isn't logged in. Connect your account under Settings → General or in the model menu, then send again.")


@pytest.mark.parametrize(("lines", "status", "code"), [
    ([{"type": "error", "code": "limited", "message": "x", "resets_at": "2099-01-01T10:00:00Z"}], 200, "limited"),
    ([{"type": "text_delta", "text": "cut"}], 200, "failed"),  # the stream ended before its last line
    ([], 503, "unavailable"),
    ([], 400, "bad_request"),
])
async def test_each_bridge_failure_is_a_subscription_error(bridge, lines, status, code):
    bridge.lines, bridge.generate_status = lines, status
    with pytest.raises(local_ai.SubscriptionError) as exc:
        await _collect(RetryingLiteLlm(model="openrouter/x", tier="chat"), _request())
    assert exc.value.code == code


def test_the_chat_and_the_rescue_line_carry_the_subscriptions_own_words():
    from app.services.agent_error import AgentError
    from app.services.agent_run_rescue import format_rescue_message

    sub = local_ai.SubscriptionError("codex", "unavailable")
    try:
        try:
            raise sub
        except local_ai.SubscriptionError as inner:
            raise RuntimeError("a tool wrapped it") from inner
    except RuntimeError as wrapped:
        error = AgentError.from_exception(wrapped)
    assert error.code == "subscription_unavailable"
    assert error.user_message == (
        "The local AI service isn't running. Start it with `docker compose -f local_ai/compose.yml up -d`, "
        "then send again.")
    line = format_rescue_message("failed", {}, "en", error.code, failure_line=error.user_message)
    assert line.startswith(error.user_message) and "try again" not in line.split(error.user_message)[1].lower()


# --------------------------------------------------------------------------- #
# Web search and page reads without Exa
# --------------------------------------------------------------------------- #
async def test_web_search_runs_on_the_subscription_with_no_exa(bridge, monkeypatch):
    from app.agents.tools import web_search
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-key")
    monkeypatch.setattr(web_search, "_exa_search", lambda *a: (_ for _ in ()).throw(AssertionError("Exa was called")))

    out = await web_search.web_search_impl("what is postory")

    assert out["success"] and out["content"].startswith("Postory is")
    assert out["sources"] == ["https://a.example/x"]  # YouTube's pages are never read
    assert out["source_items"] == [{"url": "https://a.example/x", "title": "A"}]
    assert bridge.bodies("/search") == [{"provider": "claude", "query": "what is postory", "timeout": 180}]


async def test_a_search_refusal_raises_and_a_page_read_skips_exa(bridge, monkeypatch):
    from app.agents.tools import web_search
    from app.agents.tools.link_tools import page_reader
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-key")
    assert await page_reader.read_with_exa("https://a.example/x") is None  # no Exa request (the router would refuse it)
    bridge.search_answer = {"error": {"code": "limited", "message": "spent"}}
    with pytest.raises(local_ai.SubscriptionError) as exc:
        await web_search.web_search_impl("q")
    assert exc.value.code == "limited"


@pytest.mark.parametrize("slug", ["grok-subscription", "gemini-subscription"])
async def test_a_subscription_without_search_says_so_and_never_falls_back_to_a_paid_search(
    bridge, monkeypatch, slug,
):
    """Grok and Gemini have no ``search`` capability: the tool answers that search is unavailable on that
    subscription (the turn goes on without web results), with no bridge ``/search``, no Exa and no charge."""
    from app.agents.tools import web_search
    from app.config import settings
    from app.services.llm.local_ai_contracts import PROVIDER_OF, PROVIDERS

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-key")
    monkeypatch.setattr(web_search, "_exa_search", lambda *a: (_ for _ in ()).throw(AssertionError("Exa was called")))
    name = PROVIDERS[PROVIDER_OF[slug]].name
    with local_ai.turn():
        local_ai.rebind({"models": {"slug": slug}})
        out = await web_search.web_search_impl("what is postory")
        charged = await web_search.charged_web_search({}, "what is postory")

    for result in (out, charged):
        assert result["success"] is False and result["code"] == "search_unavailable"
        assert f"isn't available on your {name} subscription" in result["error"]
    assert bridge.bodies("/search") == []


def test_an_answer_with_no_usage_carries_none_so_nothing_is_folded_or_counted_on_a_zero():
    """Codex reports usage only at its turn's end: a tool call's done line carries zeros."""
    from local_ai.adk import final_response

    zero = final_response(done("", tool_calls=[{"id": "c", "name": "t", "args": {}}], input_tokens=0,
                               overhead_tokens=0, output_tokens=0), "codex")
    assert zero.usage_metadata is None and zero.content.parts[0].function_call.name == "t"
    assert final_response(done("hi"), "claude").usage_metadata.prompt_token_count == 200


def test_the_subscription_rows_fit_one_menu_line():
    # 49 took two lines in the pill; the row's line is 11 px, truncated, in a 360 px menu: 43 fits.
    assert all(len(row.description) <= 43 for row in __import__("local_ai.catalogue", fromlist=["ROWS"]).ROWS)


# --------------------------------------------------------------------------- #
# Rows per subscription: a row's model runs the chat and its writing, the subscription's fast tier assists
# --------------------------------------------------------------------------- #
def test_each_subscription_lists_its_rows_named_without_the_header_and_labelled_outside_it(bridge):
    rows = local_ai.virtual_rows()
    assert [(r["slug"], r["menu_name"], r["section"]) for r in rows] == [
        ("claude-subscription", "Claude Opus 5.6", "claude"),
        ("claude-subscription-sonnet", "Claude Sonnet 5.6", "claude"),
        ("codex-subscription", "ChatGPT 6.2 Sol", "codex"),
        ("codex-subscription-astra", "ChatGPT 6.3 Astra", "codex"),
        ("grok-subscription", "Grok 4.7", "grok"),
        ("gemini-subscription", "Gemini Helium", "gemini"),
        ("gemini-subscription-neon", "Gemini 4 Neon", "gemini"),
        ("gemini-subscription-carbon", "Gemini 4 Carbon", "gemini"),
    ]
    # Outside its section (a post's mark, History, MCP's catalogue) the row's name says the subscription.
    assert [r["name"] for r in rows] == [f"{r['menu_name']} (subscription)" for r in rows]
    assert [r["description"] for r in rows] == [
        "Opus chats and writes, Haiku assists", "Sonnet chats and writes, Haiku assists",
        "Sol chats and writes, Luna assists", "Astra chats and writes, Luna assists",
        "Grok 4.7 chats and writes, Fast assists", "Helium chats and writes, Helium Low assists",
        "Neon chats and writes, Helium assists", "Carbon chats and writes, Helium assists"]
    assert local_ai.model_configs()["codex-subscription-astra"]["name"] == "ChatGPT 6.3 Astra (subscription)"
    assert local_ai.name_of("claude-subscription-sonnet") == "Claude Sonnet 5.6 (subscription)"
    assert local_ai.name_of("gemini-subscription") == "Gemini Helium (subscription)"
    assert local_ai.writer_of("grok-subscription") is None
    assert local_ai.writer_of("gemini-subscription-carbon") == "carbon"
    assert local_ai.SLUGS == {"claude": "claude-subscription", "codex": "codex-subscription",
                              "grok": "grok-subscription", "gemini": "gemini-subscription",
                              "ollama": "ollama-subscription"}


async def test_a_rows_model_runs_its_chat_and_its_writing_and_never_the_helpers(configs, bridge, monkeypatch):
    from app.agents.model_config import get_model_for_agent
    from app.services.llm.client import LLMClient

    _no_api(monkeypatch)
    request = LlmRequest(contents=[types.Content(role="user", parts=[types.Part(text="write")])])
    sent = lambda: bridge.bodies("/generate")[-1]  # noqa: E731

    # A model built for the row pins its writer, whatever the turn's.
    await _collect(get_model_for_agent("claude-subscription-sonnet"), request)
    assert (sent()["provider"], sent()["tier"], sent()["writer"]) == ("claude", "writing", "sonnet")
    assert sent()["effort"] == "medium"
    await _collect(get_model_for_agent("claude-subscription-sonnet", tier="chat"), request)
    assert (sent()["tier"], sent()["writer"], sent()["effort"]) == ("chat", "sonnet", "medium")
    await _collect(get_model_for_agent("claude-subscription-sonnet", tier="fast"), request)
    assert "writer" not in sent()
    await _collect(get_model_for_agent("grok-subscription", tier="chat"), request)
    assert sent()["effort"] == "low" and "writer" not in sent()
    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "claude-subscription-sonnet"}})
        await _collect(get_model_for_agent("claude-subscription"), request)  # the Opus row: its own
        assert (sent()["writer"], sent()["tier"]) == ("opus", "writing")
        # A model the system chose follows the turn's row; a single writing call too.
        await _collect(get_model_for_agent("sonnet", user_picked=False), request)
        assert sent()["writer"] == "sonnet"
        await LLMClient().complete_result("Polish it", purpose="post_assistant", timeout=8)
        assert sent()["tier"] == "fast" and "writer" not in sent()
        await LLMClient().complete_result("Kept?", purpose="edit_keep_check", timeout=8)
        assert "writer" not in sent()
    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "codex-subscription-astra"}})
        await _collect(get_model_for_agent("sonnet", user_picked=False), request)
        assert (sent()["provider"], sent()["writer"]) == ("codex", "astra")
        # A model pinned to the other subscription takes none of this turn's writer.
        await _collect(get_model_for_agent("claude-subscription"), request)
        assert (sent()["provider"], sent()["writer"]) == ("claude", "opus")
    await LLMClient().complete_result("Polish it", purpose="post_assistant", timeout=8)
    assert "writer" not in sent()  # outside a turn: the default row's writer


def test_a_refusal_the_reply_already_says_does_not_end_the_turn_again(monkeypatch):
    from local_ai import runtime

    with runtime.turn():
        runtime.failed(local_ai.SubscriptionError("codex", "limited"))
        runtime.told("grok", "limited")
        with pytest.raises(local_ai.SubscriptionError):
            runtime.raise_if_failed()
        runtime.told("codex", "limited")
        runtime.raise_if_failed()


def test_a_closing_line_beside_a_refusal_keeps_one_language():
    from app.services.agent_rescue_message import format_rescue_message
    from app.services.agent_run_rescue import RESCUE_FAILED

    line = local_ai.error_line("codex", "unavailable")
    assert format_rescue_message(RESCUE_FAILED, {}, "uk", failure_line=line).startswith(line)
    assert not any("а" <= c <= "я" for c in format_rescue_message(RESCUE_FAILED, {}, "uk", failure_line=line))


@pytest.mark.parametrize("error,code", [(httpx.RemoteProtocolError("cut"), "failed"), (httpx.ReadError("cut"), "failed"),
                                        (httpx.ConnectError("refused"), "unavailable")])
def test_only_an_unreached_service_reads_as_not_running(monkeypatch, error, code):
    from local_ai import bridge

    def post(*args, **kwargs):
        raise error

    monkeypatch.setattr(bridge.httpx, "post", post)
    with pytest.raises(local_ai.SubscriptionError) as raised:
        bridge.image("codex", "a dot", "1:1", [])
    assert raised.value.code == code
    with pytest.raises(local_ai.SubscriptionError) as raised:
        bridge.video_start("grok", "a dot", "1:1", 6, [], 60)
    assert raised.value.code == code
    with pytest.raises(local_ai.SubscriptionError) as raised:
        bridge.video_status("grok", "job")
    assert raised.value.code == "unavailable"
