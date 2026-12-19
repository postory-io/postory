"""The local subscription provider registry (``local_ai_contracts.PROVIDERS``) and the bridge's video job
client (``back/local_ai/bridge.py``, unused until subscription video). No model is called: a fake bridge."""

from __future__ import annotations

import httpx
import pytest

from app.services.llm import local_ai
from app.services.llm.local_ai_contracts import (
    PROVIDER_OF, PROVIDERS, SLUGS, SOURCES, SUBSCRIPTION_IMAGE_MODELS, SUBSCRIPTION_VIDEO_MODELS, AiSource,
    ProviderSpec, provider_of_image, source_of,
)
from tests.support.local_ai_bridge import MP4, URL, turn_on


# --------------------------------------------------------------------------- #
# The registry and what derives from it
# --------------------------------------------------------------------------- #
def test_every_table_derives_from_the_registry():
    from typing import get_args

    assert set(get_args(AiSource)) == {"api", *(f"{key}_subscription" for key in PROVIDERS)} == set(SOURCES)
    assert all(SOURCES[spec.source] == key for key, spec in PROVIDERS.items())
    assert set(SLUGS) == {key for key, spec in PROVIDERS.items() if "chat" in spec.capabilities}
    for key, spec in PROVIDERS.items():
        for model_id in (*spec.chat_slugs, *spec.image_models, *spec.video_models):
            assert PROVIDER_OF[model_id] == key and source_of(model_id) == spec.source
        assert all(SUBSCRIPTION_IMAGE_MODELS[m] == key == provider_of_image(m) for m in spec.image_models)
        assert all(SUBSCRIPTION_VIDEO_MODELS[m] == key for m in spec.video_models)
    assert source_of("sonnet") == source_of(None) == "api" and provider_of_image("codex-subscription") is None
    assert local_ai.NAMES == {key: spec.name for key, spec in PROVIDERS.items()}


def test_a_capability_must_come_with_its_model_ids_and_only_known_ones_are_taken():
    with pytest.raises(ValueError, match="image"):
        ProviderSpec("new", "New", ("chat", "image"), chat_slugs=("new-subscription",))
    with pytest.raises(ValueError, match="chat"):
        ProviderSpec("new", "New", ("search",), chat_slugs=("new-subscription",))
    with pytest.raises(ValueError, match="unknown capabilities"):
        ProviderSpec("new", "New", ("chat", "music"), chat_slugs=("new-subscription",))


def test_a_subscription_error_refuses_an_unknown_provider():
    """Before an unknown provider silently became Claude (its user line named the wrong subscription)."""
    with pytest.raises(ValueError, match="Unknown local subscription provider 'mistral'"):
        local_ai.SubscriptionError("mistral", "limited")
    for key in PROVIDERS:
        assert local_ai.SubscriptionError(key, "logged_out").provider == key


def test_an_edit_on_a_provider_without_chat_is_refused_not_a_key_error(monkeypatch):
    """``assistant_credit.reserve``: a free row names the provider's receipt slug; one without chat has none."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.services import assistant_credit

    monkeypatch.setattr(local_ai, "price_provider", lambda part: "chatless")
    monkeypatch.setattr(local_ai, "SLUGS", {})
    monkeypatch.setattr("app.services.llm.local_ai_errors.PROVIDERS", ("chatless",))
    db = Mock()
    with pytest.raises(local_ai.SubscriptionError) as caught:
        assistant_credit.reserve(db, SimpleNamespace(id="u"))
    assert caught.value.code == "bad_request"
    db.add.assert_not_called()


def test_media_failure_lines_name_the_model_s_own_subscription(monkeypatch, _no_unmocked_http):
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    for model_id, provider in SUBSCRIPTION_IMAGE_MODELS.items():
        bridge.states[provider] = "logged_out"
        line = local_ai.media_failure_line("subscription_logged_out", model_id)
        assert f"Your {PROVIDERS[provider].name} subscription isn't logged in" in line and "Connect your account under Settings" in line
    assert local_ai.media_failure_line("subscription_logged_out", "bytedance-seed/seedream-5-5") is None
    assert local_ai.media_failure_line("timeout", next(iter(SUBSCRIPTION_IMAGE_MODELS))) is None


# --------------------------------------------------------------------------- #
# The bridge's video jobs: start, status, result (repeatable), ack; 404 a lost job
# --------------------------------------------------------------------------- #
@pytest.fixture()
def bridge(monkeypatch, _no_unmocked_http):
    return turn_on(monkeypatch, _no_unmocked_http)


def test_a_video_job_runs_from_start_to_ack(bridge):
    from local_ai import bridge as client

    job = client.video_start("codex", "a lime rolling", "16:9", 6, [("image/png", b"\x89PNG")], timeout=600)
    [body] = bridge.bodies("/video")
    assert body == {"provider": "codex", "prompt": "a lime rolling", "aspect": "16:9", "duration_s": 6,
                    "images": [{"mime_type": "image/png", "data": "iVBORw=="}], "timeout": 600,
                    "start_frame": False}
    assert client.video_status("codex", job) == {"state": "running", "error": None}
    with pytest.raises(local_ai.SubscriptionError) as caught:  # not made yet: 409
        client.video_result("codex", job)
    assert caught.value.code == "unavailable"
    bridge.videos[job]["state"] = "done"
    assert client.video_status("codex", job) == {"state": "done", "error": None}
    assert client.video_result("codex", job) == client.video_result("codex", job) == MP4  # repeatable until ack
    assert client.video_ack("codex", job) is True
    assert client.video_ack("codex", job) is False  # already gone
    for read in (client.video_status, client.video_result):
        with pytest.raises(local_ai.SubscriptionError) as caught:
            read("codex", job)
        assert caught.value.code == client.LOST


def test_a_failed_video_job_carries_the_bridge_s_error(bridge):
    from local_ai import bridge as client

    job = client.video_start("codex", "a lime", "9:16", 4, [], timeout=600)
    bridge.videos[job].update(state="failed", error={"code": "limited", "message": "Weekly limit",
                                                     "resets_at": "2026-12-06T10:00:00Z"})
    status = client.video_status("codex", job)
    assert status["state"] == "failed"
    assert (status["error"].code, status["error"].resets_at) == ("limited", "2026-12-06T10:00:00Z")


def test_a_refused_start_and_a_bridge_restart(bridge, _no_unmocked_http):
    from local_ai import bridge as client

    bridge.video_start_error = {"code": "bad_request", "message": "This subscription makes no videos."}
    with pytest.raises(local_ai.SubscriptionError) as caught:
        client.video_start("claude", "a lime", "16:9", 4, [], timeout=600)
    assert caught.value.code == "bad_request" and caught.value.provider == "claude"
    with pytest.raises(local_ai.SubscriptionError) as caught:  # the bridge restarted: it holds no job of ours
        client.video_status("codex", "job-from-before")
    assert caught.value.code == client.LOST
    _no_unmocked_http.post(f"{URL}/video/status").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(local_ai.SubscriptionError) as caught:  # the bridge down: unavailable, not lost
        client.video_status("codex", "job-1")
    assert caught.value.code == "unavailable"
