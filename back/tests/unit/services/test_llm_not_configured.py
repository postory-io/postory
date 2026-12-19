"""A stack with no model key (local, e2e) makes no call and logs no error for the
best-effort bio rebuild after a publish (Studio fix round 2, #6).

The client says "nothing configured" by its own error type before any attempt
(``LLMNotConfiguredError``, still an ``LLMUnavailableError`` for every other
caller); ``enrich_bio_best_effort`` skips quietly on it and still logs an error for
a real failure. No test calls a model.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from app import edition
from app.config import settings
from app.services.connectors import analysis
from app.services.llm import LLMNotConfiguredError, LLMUnavailableError, get_llm_client


#: The model keys a stack may hold: each is blanked for "nothing configured".
KEY_SETTINGS: tuple[str, ...] = ("openrouter_api_key",)
if edition.CLOUD:  # the cloud's own keys
    from tests.unit.services.test_llm_not_configured_cloud import CLOUD_KEY_SETTINGS

    KEY_SETTINGS = (*CLOUD_KEY_SETTINGS, *KEY_SETTINGS)


@pytest.fixture()
def no_keys(monkeypatch):
    for name in KEY_SETTINGS:
        monkeypatch.setattr(settings, name, "")


async def test_with_no_key_the_client_refuses_before_any_attempt(no_keys):
    with pytest.raises(LLMNotConfiguredError) as raised:
        await get_llm_client().complete("hi", model="claude-haiku-5-5", purpose="connectors_bio")
    assert isinstance(raised.value, LLMUnavailableError)


async def test_the_bio_rebuild_skips_quietly_with_no_key(no_keys, caplog):
    connection = SimpleNamespace(id="c1", bio="old", platform="x", enriched_bio="kept")

    with caplog.at_level(logging.INFO, logger=analysis.logger.name):
        rebuilt = await analysis.enrich_bio_best_effort(connection, [{"text": "a post"}])

    assert rebuilt is False
    assert connection.enriched_bio == "kept"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_a_real_failure_still_logs_an_error(monkeypatch, caplog):
    async def down(posts, bio):
        raise LLMUnavailableError("connectors_bio: no answer within 120 s")

    monkeypatch.setattr(analysis, "analyze_bio_and_niches", down)
    connection = SimpleNamespace(id="c1", bio="old", platform="x", enriched_bio="kept")

    with caplog.at_level(logging.INFO, logger=analysis.logger.name):
        assert await analysis.enrich_bio_best_effort(connection, [{"text": "a post"}]) is False

    assert [r for r in caplog.records if r.levelno >= logging.ERROR]
