"""Persisted image model binds every helper's source even in a queued worker."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.models.image_generation import ImageGeneration
from app.services.images import jobs, prompt_writer
from app.services.llm import local_ai
from tests.support.local_ai_bridge import turn_on


@pytest.mark.parametrize("model_id,ambient,expected", [
    *((model_id, "api", provider) for model_id, provider in local_ai.SUBSCRIPTION_IMAGE_MODELS.items()),
    ("gpt-image-2", "claude_subscription", None),
])
def test_worker_binds_persisted_model_before_prompt_writer_and_restores_caller(
    model_id, ambient, expected, monkeypatch, _no_unmocked_http,
):
    turn_on(monkeypatch, _no_unmocked_http)
    row = SimpleNamespace(generation_id=None, model=model_id, user_id=uuid4())
    user = SimpleNamespace(agent_preferences={"local_subscriptions": dict.fromkeys(local_ai.PROVIDERS, True)})
    db = Mock()
    db.get.side_effect = lambda cls, key: row if cls is ImageGeneration else user
    seen = []
    def run(db, generation_id, **kwargs):
        assert kwargs["write_prompt"]
        seen.append(local_ai.act_engine())
        return "success"
    monkeypatch.setattr(jobs, "_run_generation", run)
    with local_ai.source(ambient):
        original = local_ai.act_engine()
        assert jobs.run_generation(db, uuid4(), write_prompt=True) == "success"
        assert local_ai.act_engine() == original
    assert seen == [expected]


@pytest.mark.parametrize("model_id", list(local_ai.SUBSCRIPTION_IMAGE_MODELS))
@pytest.mark.parametrize("state", ["provider_off", "package_absent"])
def test_a_stored_subscription_picture_is_refused_without_an_api_call_or_debit(
    model_id, state, monkeypatch, _no_unmocked_http,
):
    """A job whose subscription picture model has its provider switched off or the adapter
    absent fails with the subscription's code: never the paid default, never charged."""
    from app.services.llm import local_ai_loader

    turn_on(monkeypatch, _no_unmocked_http)
    if state == "package_absent":
        monkeypatch.setattr(local_ai_loader, "_import_adapter", lambda: None)
    prefs = {"local_subscriptions": {local_ai.provider_of_image(model_id): state == "package_absent"}}
    row = SimpleNamespace(generation_id=None, model=model_id, user_id=uuid4())
    db = Mock()
    db.get.side_effect = lambda cls, key: row if cls is ImageGeneration else SimpleNamespace(agent_preferences=prefs)
    failed = []
    monkeypatch.setattr(jobs, "mark_failed", lambda db, generation_id, code: failed.append(code))
    monkeypatch.setattr(jobs, "_run_generation", lambda *a, **k: pytest.fail("the draw (and its debit) ran"))
    monkeypatch.setattr("app.services.images.generate.call_provider", lambda *a, **k: pytest.fail("an API call"))
    assert jobs.run_generation(db, uuid4()) == "failed"
    assert failed == ["subscription_unavailable"]


def test_subscription_prompt_writer_refusal_is_not_hidden_by_original_prompt_fallback(monkeypatch):
    error = local_ai.SubscriptionError("codex", "limited")
    def refuse(work):
        work.close()
        raise error
    monkeypatch.setattr("app.services.llm.litellm_clients.run_closing", refuse)
    with pytest.raises(local_ai.SubscriptionError) as caught:
        prompt_writer.write("Draw a house", None)
    assert caught.value is error
