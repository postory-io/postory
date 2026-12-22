"""With no route before OpenRouter (`services/llm/direct_routes`), Claude runs as Claude through
OpenRouter: a single call and a planner's model alike, whoever chose the model — never another model."""

from __future__ import annotations

import pytest

from app import edition
from app.agents import model_config
from app.config import settings
from app.services.llm.client import LLMClient, anthropic_max_tokens
from app.services.llm.openrouter import openrouter_claude_id
from tests.support.fakes.llm import mock_openrouter_chat, openrouter_sent_payloads

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(edition.CLOUD, reason="the cloud runs Claude on its own keys first"),
]


def test_a_native_claude_id_maps_to_openrouters():
    assert openrouter_claude_id("claude-haiku-5-5") == "anthropic/claude-haiku-5.5"
    assert openrouter_claude_id("claude-sonnet-4-5") == "anthropic/claude-sonnet-4.5"
    assert openrouter_claude_id("claude-sonnet-5.6") == "anthropic/claude-sonnet-5.6"


async def test_a_single_claude_call_goes_to_openrouter_as_claude(monkeypatch, mock_http):
    monkeypatch.setattr(settings, "openrouter_api_key", "test-or")
    route = mock_openrouter_chat(mock_http, {"lang": "en"})

    result = await LLMClient().complete_result(
        "x", purpose="analyzer_classifier", model="claude-haiku-5-5", schema={"type": "object"},
    )

    assert result.provider == "openrouter" and result.content == {"lang": "en"}
    [payload] = openrouter_sent_payloads(route)
    assert payload["model"] == "anthropic/claude-haiku-5.5"
    assert payload["max_tokens"] >= anthropic_max_tokens("analyzer_classifier", 1, "low")


@pytest.mark.parametrize("user_picked", [False, True])
def test_a_claude_agent_model_is_claude_through_openrouter(user_picked):
    model = model_config.claude_model("claude-sonnet-5-6", "medium", user_picked=user_picked)

    assert [r.model for r in model.routes()] == ["openrouter/anthropic/claude-sonnet-5.6"]
    assert model._additional_args["extra_body"] == {"reasoning": {"effort": "medium"}}
