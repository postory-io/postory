"""The app's sign-in routes over the facade: only an enabled subscription, a bridge that is down reads as such, and a
finished sign-in drops the cached readiness."""
import pytest

from app.api.routes import local_ai as routes
from app.services.coded_http_error import CodedHTTPException
from app.services.llm import local_ai
from app.services.llm.local_ai_access import permissions

ENABLED = {"local_subscriptions": {"claude": True}}


def _bridge(monkeypatch, view=None, error=None):
    calls = []

    def sign_in(provider, step, code=None):
        calls.append((provider, step, code))
        if error:
            raise local_ai.SubscriptionError(provider, error)
        return view

    monkeypatch.setattr(local_ai, "require_provider", lambda e: local_ai.validate_source(f"{e}_subscription"))
    monkeypatch.setattr(local_ai, "_module", lambda name: type("M", (), {"sign_in": staticmethod(sign_in)}))
    forgotten = []
    monkeypatch.setattr(local_ai, "forget_status", lambda: forgotten.append(True))
    return calls, forgotten


def test_a_finished_sign_in_drops_the_cached_readiness(monkeypatch):
    calls, forgotten = _bridge(monkeypatch, view={"state": "done", "url": None, "code": None, "reason": None,
                                                  "needs_code": False})
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    with permissions(ENABLED):
        assert routes.send_login_code("claude", routes.LocalSignInCode(code="abcd-1234")).state == "done"
    assert calls == [("claude", "code", "abcd-1234")] and forgotten == [True]


def test_a_provider_not_enabled_is_refused_before_the_bridge(monkeypatch):
    calls, _ = _bridge(monkeypatch, view={})
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    with permissions(ENABLED), pytest.raises(local_ai.SourceValidationError):
        routes.start_login("codex")
    assert calls == []


@pytest.mark.parametrize("error,expected", [("unavailable", "unavailable"), ("bad_request", 409)])
def test_a_bridge_refusal_reads_as_down_or_not_waiting(monkeypatch, error, expected):
    _bridge(monkeypatch, error=error)
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    with permissions(ENABLED):
        if expected == 409:
            with pytest.raises(CodedHTTPException) as raised:
                routes.start_login("claude")
            assert raised.value.status_code == 409
        else:
            view = routes.get_login("claude")
            assert (view.state, view.reason) == ("failed", expected)


def test_a_logout_drops_the_cached_readiness_whatever_it_answers(monkeypatch):
    calls, forgotten = _bridge(monkeypatch, view={"state": "failed", "url": None, "code": None, "reason": "failed",
                                                  "needs_code": False})
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    with permissions(ENABLED):
        assert routes.log_out("claude").state == "failed"
        with pytest.raises(local_ai.SourceValidationError):
            routes.log_out("codex")
    assert calls == [("claude", "logout", None)] and forgotten == [True]
