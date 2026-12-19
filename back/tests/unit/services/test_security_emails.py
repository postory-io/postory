"""Unit tests for `app/services/security_emails.py`.

A security notice is the only signal the account owner gets that their sign-in
changed, so the send fails open and the ERROR line is the only thing that makes
an outage visible. What that line may
carry is what is asserted here: `logger.error` routes to product analytics
Cloud (US), where a recipient address is neither consented to nor reachable by
`delete_person` — so the address goes and `user_id` + `failure_kind` replace it.

Everything is faked at the module seam: `send_mail` and `should_send_email` are
bound into `security_emails`' namespace at import, so patching there is what the
service sees. No DB, no network.
"""

from __future__ import annotations

import logging

import pytest

from app.services import security_emails as se

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_transactional_tracking(monkeypatch):
    """The analytics collaborator opens its own DB session; these are DB-free
    unit tests, so fake it at the source module (send_security_notice imports it
    function-locally, so patching `se` would miss it)."""
    monkeypatch.setattr(
        "app.services.transactional_email_tracking.begin_transactional_tracking",
        lambda **_kw: None,
    )
    monkeypatch.setattr(
        "app.services.transactional_email_tracking.finish_transactional_tracking",
        lambda _tracking, *, sent: None,
    )


async def test_send_failure_never_logs_the_recipient(monkeypatch, caplog):
    """The notice type stays (the failure has to be actionable), the address
    goes, and the account it belongs to arrives as a UUID instead."""

    async def _smtp_is_down(_message):
        raise RuntimeError("smtp is down")

    monkeypatch.setattr(se, "should_send_email", lambda _e: True)
    monkeypatch.setattr(se, "send_mail", _smtp_is_down)
    user_id = "11111111-1111-1111-1111-111111111111"

    with caplog.at_level(logging.ERROR, logger=se.__name__):
        assert (
            await se.send_security_notice(
                "ann@example.com",
                "Ann",
                se.PASSWORD_CHANGED,
                user_id=user_id,
            )
            is False
        )

    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "ann@example.com" not in caplog.text
    assert se.PASSWORD_CHANGED in errors[0].getMessage()  # still actionable
    assert errors[0].failure_kind == "security_notice_send_failed"
    assert errors[0].user_id == user_id


def test_password_changed_notice_has_recovery_guidance():
    html = se.preview_html(se.PASSWORD_CHANGED, name="Ann", ctx={})

    assert "Your Postory password was changed" in html
    assert "If this wasn't you" in html
    assert "reset your password" in html
