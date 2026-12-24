"""Whose connections the nightly profile sweep keeps fresh (``profile_refresh._active_connections``)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.services import profile_refresh as pr
from tests.factories import make_connection, make_post, make_user
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)

NOW = datetime.now(timezone.utc)


def _swept(db, *, login_days, signup_days=200, post_days=None, platform="instagram", status="valid") -> bool:
    def ago(days):
        return None if days is None else NOW - timedelta(days=days)

    user = make_user(db, last_login_at=ago(login_days), created_at=ago(signup_days))
    connection = make_connection(db, user, platform=platform, token_status=status)
    if post_days is not None:
        make_post(db, user, created_at=ago(post_days))
    db.flush()
    return connection.id in {row.id for row, _owner in pr._active_connections(db, NOW)}


@pytest.mark.parametrize("platform", ["instagram", "facebook", "threads", "linkedin"])
def test_a_person_still_signed_in_is_swept(db, platform):
    """A sign-in lasts 30 days; using the app moves no login date."""
    assert _swept(db, login_days=9, platform=platform) is True


def test_a_person_who_never_signs_in_again_is_swept_while_posting(db):
    """Work through an AI app or the API makes posts, never a sign-in."""
    assert _swept(db, login_days=60, post_days=1) is True
    assert _swept(db, login_days=None, post_days=1) is True


def test_a_sign_up_counts_as_the_first_login(db):
    assert _swept(db, login_days=None, signup_days=5) is True


def test_an_idle_owner_a_dead_token_and_x_are_not_swept(db):
    assert _swept(db, login_days=31) is False
    assert _swept(db, login_days=31, post_days=40) is False
    assert _swept(db, login_days=None) is False
    assert _swept(db, login_days=1, status="revoked") is False
    assert _swept(db, login_days=1, platform="x") is False


@pytest.mark.parametrize("platform, status, body, marked", [
    ("threads", 400, {"error": {"code": 190}}, "revoked"),
    ("threads", 400, {"error": {"code": 102}}, "revoked"),
    ("threads", 500, {"error": {"code": 2, "is_transient": True}}, "valid"),
    ("threads", 502, None, "valid"),
    ("linkedin", 401, {"serviceErrorCode": 65601}, "expired"),
    ("linkedin", 403, {"serviceErrorCode": 100}, "valid"),
])
def test_a_token_the_network_refused_for_good_is_marked_dead(db, mock_http, platform, status, body, marked):
    """Its owner hears it by the reconnect alert, not from the next post that fails; an outage marks nothing."""
    url, refresh = {
        "threads": (pr.THREADS_ME_URL, pr._refresh_threads),
        "linkedin": (pr.LINKEDIN_USERINFO_URL, pr._refresh_linkedin),
    }[platform]
    answer = httpx.Response(status, json=body) if body else httpx.Response(status, text="bad gateway")
    mock_http.get(url__startswith=url).mock(return_value=answer)
    connection = make_connection(db, make_user(db), platform=platform, token_status="valid")

    assert asyncio.run(refresh(connection)) is False
    db.refresh(connection)
    assert connection.token_status == marked
