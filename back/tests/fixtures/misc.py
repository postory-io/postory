"""Opt-in handles on the machinery the autouse guards install.

`mock_http` hands a test the autouse respx router, `rate_limited` turns the slowapi
limiter back on for the 429 assertions and `celery_eager` runs tasks inline. Nothing
here is autouse — the guards themselves are in `tests/fixtures/guards.py`.
"""

from __future__ import annotations

import uuid

import pytest


@pytest.fixture()
def mock_http(_no_unmocked_http):
    """Explicit handle on the autouse respx router, for tests that stub outbound calls."""
    return _no_unmocked_http


@pytest.fixture()
def rate_limited(fastapi_app):
    """Opt in to real rate limiting, with a unique client IP so buckets never collide."""
    fastapi_app.state.limiter.enabled = True
    yield {"X-Real-IP": f"203.0.113.{uuid.uuid4().int % 254 + 1}"}
    fastapi_app.state.limiter.enabled = False


@pytest.fixture()
def celery_eager():
    """Run .delay()/.apply_async() inline. Opt-in ONLY — see §0.5."""
    from app.celery_app import celery_app

    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True
    yield
    celery_app.conf.task_always_eager = False
    celery_app.conf.task_eager_propagates = False


@pytest.fixture()
def meta_preview(monkeypatch):
    """Put Instagram and Facebook back in preview for a test about the preview gate: both are
    public since Meta's App Review approved them."""
    from app.agents.shared import networks as agent_networks
    from app.services.networks import catalog
    from app.services.networks.registry import PROVIDERS

    for platform in ("instagram", "facebook"):
        monkeypatch.setattr(PROVIDERS[platform], "release", "preview")
    # Built at import: writing-only again for a user without preview access.
    writing_only = catalog.writing_only_limits()
    monkeypatch.setattr(catalog, "WRITING_ONLY_LIMITS", writing_only)
    monkeypatch.setattr(agent_networks, "WRITING_ONLY_LIMITS", writing_only)


@pytest.fixture()
def model_rows(monkeypatch):
    """The chat's two default rows in the model registry, with no database read: for a test that builds a chat
    graph, whose talking agents run on a catalogue row (``model_config.chat_model_for``)."""
    from app.agents import model_config

    monkeypatch.setattr(model_config, "_model_configs", {
        "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": "medium"},
        "gemini-hydrogen": {"provider": "google", "api_name": "gemini-4-hydrogen", "reasoning_effort": "medium"},
    })
    monkeypatch.setattr(model_config, "_configs_loaded", True)
