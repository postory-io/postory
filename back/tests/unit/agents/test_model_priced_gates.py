"""Every gate and hold prices the model that does the work, before the turn's record names it (code review 2026-12-26)."""
from types import SimpleNamespace

import pytest

from app.agents.generation_turn import GenerationInput, turn_delta
from app.agents.graph.agent_v2 import post_credits
from app.agents.graph.pipeline import edits
from app.services.llm import local_ai
from app.services.llm.local_ai_contracts import PROVIDER_OF
from app.services.sessions import chat

SUBSCRIPTION = next(slug for slug, provider in PROVIDER_OF.items() if provider == "claude")


@pytest.fixture(autouse=True)
def _subscriptions_on(monkeypatch):
    monkeypatch.setattr(local_ai, "validate_model", lambda slug: PROVIDER_OF.get(slug or ""))
    monkeypatch.setattr(local_ai, "provider", lambda: object())


def _asks(session_model, request_model):
    session = SimpleNamespace(state={"models": {"slug": session_model}})
    return chat._message_subscription(session, turn_delta(GenerationInput(fields={"model": request_model})))


def test_a_requests_own_model_says_whether_its_message_is_free():
    assert _asks(SUBSCRIPTION, "chatgpt") is None  # a paid model in a subscription chat passes the credit gates
    assert _asks("sonnet", SUBSCRIPTION) == "claude"
    assert _asks(SUBSCRIPTION, None) == "claude"


def test_a_translated_copy_is_priced_by_the_model_that_writes_it(monkeypatch):
    monkeypatch.setattr(local_ai, "act_engine", lambda slug=None, *, picked=False: PROVIDER_OF.get(slug or ""))
    post = {"id": "p", "model": "chatgpt"}
    slug = edits._writer_slug_for_post({}, post)  # a chat with no model: the post's own
    acts = edits._copy_acts({}, [("a", slug), ("b", SUBSCRIPTION)])
    assert acts["a"] == {"part": "posts", "model": "chatgpt"}
    assert acts["b"]["sub"] == "claude"
