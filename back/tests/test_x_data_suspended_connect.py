"""A suspended X account's connect says so.

X answers a suspended account's ``/2/users/{id}`` with a 403 whose problem
``type`` is ``.../problems/user-suspended``. The
connect run decides by that typed field — never by message words — and lands
``account_suspended`` / ``connect_account_suspended`` instead of the
protected-account words; every other 403 keeps today's behaviour.
"""
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest

from app.services import x_connector_detail
from app.services.x_connector_auth import XAccountSuspended
from app.services.x_connector_detail import fetch_x_profile
from app.services.x_data import execute, ingest
from app.services.x_data.page_types import USER_UNAVAILABLE, WalkResult
from tests.support.x_data_walk import ctx, install_pages, tweet  # noqa: F401

_SUSPENDED_403 = httpx.Response(403, json={
    "title": "Forbidden", "type": "https://api.twitter.com/2/problems/user-suspended",
    "detail": "User has been suspended: [123].", "status": 403,
})
_FORBIDDEN_403 = httpx.Response(403, json={
    "title": "Forbidden", "type": "https://api.twitter.com/2/problems/client-forbidden",
    "detail": "When authenticating requests ...", "status": 403,
})
_PROTECTED_200 = httpx.Response(200, json={"data": {
    "id": "111222333", "username": "me_user", "protected": True,
    "public_metrics": {"followers_count": 3, "following_count": 4, "tweet_count": 9},
}})
_WORDS = (
    "X has suspended this account — Postory can't read or post for it until X "
    "lifts the suspension."
)


class _Client:
    def __init__(self, resp, calls):
        self._resp, self._calls = resp, calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        self._calls.append(url)
        return self._resp


def _x_users(monkeypatch, resp):
    """X's real /2/users answer through the real ``fetch_x_profile``."""
    calls = []
    monkeypatch.setattr(x_connector_detail.httpx, "AsyncClient", lambda *a, **k: _Client(resp, calls))
    return calls


def _unavailable(monkeypatch):
    """The timeline walk reports X's own ``user_unavailable`` on page 0, every time."""
    failed = WalkResult(status="failed", stop_reason=USER_UNAVAILABLE)
    install_pages(monkeypatch, {"posts": [failed], "replies": [failed]})


def _stale(db, connection, tweet_count=0):
    connection.tweet_count = tweet_count
    connection.profile_refreshed_at = datetime(2026, 9, 6, tzinfo=timezone.utc)
    db.commit()


# ---- fetch_x_profile ------------------------------------------------------ #
async def test_suspended_403_raises_only_when_asked(monkeypatch):
    _x_users(monkeypatch, _SUSPENDED_403)
    with pytest.raises(XAccountSuspended):
        await fetch_x_profile("tok", "123", raise_suspended=True)
    assert await fetch_x_profile("tok", "123") is None  # every other caller: as today


async def test_other_403_stays_none_when_asked(monkeypatch):
    _x_users(monkeypatch, _FORBIDDEN_403)
    assert await fetch_x_profile("tok", "123", raise_suspended=True) is None


# ---- the connect run ------------------------------------------------------ #
@pytest.mark.parametrize("archived", [False, True])
async def test_suspended_account_connect_says_suspended(db, monkeypatch, ctx, archived):
    _user, connection = ctx
    if archived:
        await ingest.ingest_items(db, connection, stream="posts", items=[tweet("old1")])
    _stale(db, connection)
    calls = _x_users(monkeypatch, _SUSPENDED_403)
    _unavailable(monkeypatch)
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert calls and calls[0].endswith("/users/111222333")
    assert run.status == "failed" and run.error_code == "account_suspended"
    assert run.error_message.startswith("X has suspended this account")
    assert run.credits_charged == Decimal(0)
    assert connection.processing_status == "error"
    assert connection.processing_error_code == "connect_account_suspended"
    assert connection.processing_error == _WORDS
    assert connection.token_status != "expired"


@pytest.mark.parametrize("resp", [_FORBIDDEN_403, _PROTECTED_200], ids=["plain_403", "protected"])
async def test_not_suspended_keeps_user_unavailable(db, monkeypatch, ctx, resp):
    _user, connection = ctx
    _stale(db, connection)
    _x_users(monkeypatch, resp)
    _unavailable(monkeypatch)
    run = await execute.run_connect_ingestion(db, connection)
    db.refresh(run)
    db.refresh(connection)
    assert run.status == "failed" and run.error_code == "user_unavailable"
    assert run.credits_charged == Decimal(0)
    assert connection.processing_error_code == "connect_user_unavailable"
