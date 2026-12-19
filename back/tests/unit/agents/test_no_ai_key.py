"""A production server with no AI key says so, and no person's words go out to OpenRouter keyless."""

import pytest

from app.agents import llm_routes
from app.config import settings
from app.services import ai_access, ai_down
from app.services.agent_error import AgentError
from app.services.llm.base import LLMNotConfiguredError


def _route():
    model = "openrouter/openai/gpt-6-luna"
    return llm_routes._Route(llm_routes.LiteLlm(model), model)


@pytest.fixture()
def keyless(monkeypatch):
    monkeypatch.setattr(ai_access, "openrouter", lambda: None)


def test_production_without_a_key_is_refused_before_the_call(keyless, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(LLMNotConfiguredError) as raised:
        llm_routes._dev_route(_route())
    error = AgentError.from_exception(raised.value)
    assert error.user_message == " ".join(ai_down.CHAT)
    assert error.code == "service_unavailable"


def test_a_development_stack_goes_on_as_before(keyless, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    route = _route()
    assert llm_routes._dev_route(route) is route


def test_an_own_key_is_used_as_it_is(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(ai_access, "openrouter", lambda: ai_access.Access("sk-own", "https://openrouter.ai/api/v1"))
    route = _route()
    assert llm_routes._dev_route(route) is route


@pytest.mark.skipif(not hasattr(ai_down, "_cloud_link"), reason="the open edition's copy only")
def test_a_copy_whose_cloud_refused_names_the_cloud_plan_not_a_key(keyless, monkeypatch):
    """A linked copy whose cloud plan ended read "no working AI key… OPENROUTER_API_KEY"."""
    monkeypatch.setattr(ai_down, "_cloud_link", lambda: (True, False))
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(LLMNotConfiguredError) as raised:
        llm_routes._dev_route(_route())
    error = AgentError.from_exception(raised.value)
    assert error.user_message == " ".join(ai_down.CLOUD_CHAT)
    assert "OPENROUTER_API_KEY" not in error.user_message
    assert ai_down.chat("uk") == ai_down.CLOUD_CHAT_UK


@pytest.mark.skipif(not hasattr(ai_down, "_cloud_link"), reason="the open edition's copy only")
def test_a_copy_whose_cloud_key_is_stopped_names_the_key_not_credits(monkeypatch):
    """A paused or revoked copy key read "no credits left, or the plan ended": its owner would buy credits in vain."""
    monkeypatch.setattr(ai_down, "_cloud_link", lambda: (True, True))
    assert ai_down.chat() == ai_down.CLOUD_KEY
    assert ai_down.chat("uk") == ai_down.CLOUD_KEY_UK
    assert "credits" not in " ".join(ai_down.CLOUD_KEY)


@pytest.mark.skipif(not hasattr(ai_down, "_cloud_link"), reason="the open edition's copy only")
def test_the_link_reads_its_key_refusal(db, monkeypatch):
    from contextlib import contextmanager

    from app.models.install_owner import InstallOwner
    from app.models.sync import CloudLink
    from app.services.cloud_link.client import KEY_REFUSED
    from tests.factories import make_user

    monkeypatch.setattr(settings, "registration_enabled", False)
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    user = make_user(db)
    db.merge(InstallOwner(id=1, user_id=user.id))
    link = CloudLink(user_id=user.id, url="https://postory.io", key="k", state={}, use_ai=True)
    db.add(link)
    db.commit()
    monkeypatch.setattr("app.database.SessionLocal", contextmanager(lambda: (yield db)))
    assert ai_down._cloud_link() == (True, False)
    link.error_code = KEY_REFUSED
    db.commit()
    assert ai_down._cloud_link() == (True, True)
