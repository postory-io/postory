"""A post is stamped with the model that wrote it.

A writer asked for one row can be answered by another: an unpicked Sonnet whose keys
refuse mid-turn runs on its GPT-6 Luna twin, a failing row fails over to a backup.
The writer records each response's ``llm_route`` (stamped by `RetryingLiteLlm`) and
`written_slug` maps the last one to its catalogue row, the way `agent_turn_model`
does for the chip; a route no row holds keeps the slug asked. An edit stamps the
post with the model that wrote its new text. No model is called: the writer's run is
a FakeCtx that plays the after-model callback as RetryingLiteLlm's response would.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.writers import run_writer_attempt, written_slug
from app.agents.tools.post_core import persist_post_update
from app.services.sessions.post_updates import merge_post_update
from tests.support.fakes.graph import FakeCtx

REPLY = '{"text": "hello world", "parts": null}'
ROWS = {
    "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": "medium", "name": "Claude Sonnet 5.6"},
    "chatgpt": {"provider": "openai", "api_name": "gpt-6.2-sol", "reasoning_effort": "medium", "name": "ChatGPT 6.2"},
    "luna": {"provider": "openai", "api_name": "gpt-6-luna", "reasoning_effort": "medium", "name": "GPT-6 Luna"},
}


@pytest.fixture(autouse=True)
def catalogue(monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs", {k: dict(v) for k, v in ROWS.items()})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _answered_on(*routes: str) -> FakeCtx:
    """A writer run whose responses were answered on ``routes``, in order."""

    def run_node(node, node_input, **kwargs):
        for route in routes:
            # Every callback, as ADK runs the list (log_model_usage first).
            for callback in node.canonical_after_model_callbacks:
                callback(None, SimpleNamespace(custom_metadata={"llm_route": route}))
        return REPLY

    return FakeCtx({}, run_node=run_node)


def _own_route(slug: str) -> str:
    row = ROWS[slug]
    return model_config.openrouter_model(row["provider"], row["api_name"])


@pytest.mark.asyncio
async def test_a_post_the_luna_twin_wrote_is_stamped_luna():
    out = await run_writer_attempt(_answered_on("openrouter/openai/gpt-6-luna"), "sonnet", "brief", "post0-try1")

    assert out.text == "hello world"
    assert written_slug(out, "sonnet") == "luna"


@pytest.mark.asyncio
async def test_the_last_response_names_the_writer():
    ctx = _answered_on("openrouter/openai/gpt-6-luna", _own_route("sonnet"))
    out = await run_writer_attempt(ctx, "sonnet", "brief", "post0-try1")

    assert written_slug(out, "sonnet") == "sonnet"


@pytest.mark.asyncio
async def test_the_asked_rows_own_twin_keeps_its_slug():
    """A picked Claude served through OpenRouter is the same model."""
    out = await run_writer_attempt(_answered_on(_own_route("sonnet")), "sonnet", "brief", "edit0-try1", brief_only=True)

    assert written_slug(out, "sonnet") == "sonnet"


@pytest.mark.asyncio
@pytest.mark.parametrize("routes", [("openrouter/unknown/model",), ()])
async def test_an_unmappable_or_missing_route_keeps_the_slug_asked(routes):
    out = await run_writer_attempt(_answered_on(*routes), "chatgpt", "brief", "post0-try1")

    assert written_slug(out, "chatgpt") == "chatgpt"


def test_no_output_keeps_the_slug_asked():
    assert written_slug(None, "sonnet") == "sonnet"


def test_an_edit_stamps_the_post_with_the_model_that_wrote_it():
    state: dict = {}
    update = persist_post_update(state, "p1", "new text", model_slug="luna")

    merged = merge_post_update({"id": "p1", "post": "old", "model": "sonnet"}, update, "now")

    assert merged["model"] == "luna"
    assert merged["post"] == "new text"


def test_an_update_without_a_model_keeps_the_posts_own():
    update = persist_post_update({}, "p1", "new text")

    assert merge_post_update({"id": "p1", "post": "old", "model": "sonnet"}, update, "now")["model"] == "sonnet"
