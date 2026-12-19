"""The AI-apps refusal of an account on a network they do not publish to
names the networks from the registry, for the caller:
the public ones for everyone, a preview network (Instagram, Facebook) only for
an admin or app reviewer. Was a hard-coded "X, Threads, Bluesky and LinkedIn"."""
from __future__ import annotations

from app.services.publish.preflight import preflight
from tests.factories import make_connection, make_post, make_user


def _refusal(db, user, platform: str, allowed) -> str:
    conn = make_connection(db, user, platform=platform, platform_user_id=f"{platform}-1",
                           platform_username="acme", auth_version="oauth2")
    post = make_post(db, user, social_connection_id=conn.id)
    result = preflight(db, user, post, conn, allowed_platforms=allowed)
    (issue,) = [i for i in result.issues if i.code == "unsupported_platform"]
    return issue.exc.detail


def test_a_user_is_told_the_public_networks(db):
    user = make_user(db)
    assert _refusal(db, user, "facebook", ["x", "threads", "bluesky", "linkedin"]) == (
        "AI apps publish to X, Threads, Bluesky and LinkedIn accounts; this account is on Facebook."
    )


def test_a_reviewer_is_told_the_preview_networks_too(db):
    reviewer = make_user(db, is_app_reviewer=True)
    detail = _refusal(db, reviewer, "linkedin", ["x", "threads", "bluesky", "instagram", "facebook"])
    assert detail == (
        "AI apps publish to X, Threads, Bluesky, Instagram and Facebook accounts; this account is on LinkedIn."
    )


def test_a_preview_network_in_the_allowed_set_stays_unnamed_for_a_user(db, meta_preview):
    user = make_user(db)
    detail = _refusal(db, user, "linkedin", ["x", "instagram", "facebook"])
    assert detail == "AI apps publish to X accounts; this account is on LinkedIn."


def test_paused_network_rejected_before_dispatch_or_auto_schedule(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from app.services.coded_http_error import CodedHTTPException
    from app.services.networks.registry import get_provider, publish_platforms
    from app.services.publish.session_direct import dispatch_session_publish
    from app.services.schedule_token_check import require_publishable

    monkeypatch.setattr(get_provider("mastodon"), "paused", True)
    user = SimpleNamespace(id="owner")
    conn = SimpleNamespace(platform="mastodon")
    assert conn.platform not in publish_platforms(user)
    pf = preflight(None, user, SimpleNamespace(user_id=user.id), conn)
    assert [i.code for i in pf.issues] == ["network_paused"]
    assert preflight(None, user, SimpleNamespace(user_id="another"), conn).issues[0].code == "not_found"
    for action in (pf.raise_first, lambda: dispatch_session_publish(None, user, None, conn),
                   lambda: require_publishable([conn])):
        with pytest.raises(CodedHTTPException) as error:
            action()
        assert error.value.status_code == 409
        assert error.value.fields == {"platform": "mastodon"}


def test_paused_network_keeps_only_a_pending_auto_delivery_when_retimed(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from uuid import uuid4

    import pytest
    from app.services.coded_http_error import CodedHTTPException
    from app.services.networks.registry import get_provider
    from app.services.publish.retime import validate_retime

    conn = SimpleNamespace(id=uuid4(), platform="mastodon", auth_version="oauth2", token_status="valid")
    post = SimpleNamespace(id=uuid4(), user_id=uuid4(), content="Scheduled", media=[], segments=[], per_connection_settings={},
                           repeat_interval=None)
    row = SimpleNamespace(post=post, user_id=uuid4(), mode="auto", status="pending",
                          social_connection=conn, social_connection_id=conn.id)
    monkeypatch.setattr(get_provider("mastodon"), "paused", True)
    validate_retime(MagicMock(), row, prospective_mode="auto", check_media=True)
    for mode, status in [("reminder", "pending"), ("auto", "cancelled"), ("auto", "failed")]:
        row.mode, row.status = mode, status
        with pytest.raises(CodedHTTPException) as error:
            validate_retime(MagicMock(), row, prospective_mode="auto", check_media=True)
        assert error.value.code == "network_paused"
