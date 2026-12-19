"""``social_connections.granted_scopes``.

The scope string X returns with a token grant is carried through every X token
path into ``upsert_x_connection`` — connect, sign-in, the email-completion
signup ticket and refresh — replacing (never merging) the stored value; a
refresh without ``scope`` keeps it. HTTP mocked with respx.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import token_refresh as tr
from app.services.x_connector import upsert_x_connection
from app.services.x_connector_auth import (
    X_OAUTH2_LOGIN_READ_SCOPES,
    X_OAUTH2_SCOPES,
    exchange_x_token,
)
from app.services.x_login import exchange_x_login_code, get_x_login_auth_url
from app.services.x_login_connection import attach_x_connection
from app.services.x_login_ticket import consume_signup_ticket, issue_signup_ticket
from tests.factories import make_user, make_x_connection
from tests.support.fakes.http import mock_x_api
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

USER = "11111111-1111-1111-1111-111111111111"
GRANTED = "tweet.read users.read follows.write offline.access"
NO_FOLLOWS = "tweet.read tweet.write users.read media.write offline.access"


def _profile(**over) -> dict:
    return {"id": over.pop("id", "x-scope-1"), "username": "scoped", "name": "S", **over}


def _exchanged(scope, **over) -> dict:
    return {
        "access_token": "x-access",
        "refresh_token": "x-refresh",
        "expires_in": 7200,
        "scope": scope,
        "profile": over.pop("profile", _profile()),
        **over,
    }


@pytest.fixture()
def no_background(monkeypatch):
    monkeypatch.setattr("app.services.x_connector.run_connect_ingestion_task", lambda *a, **kw: None)


# --------------------------------------------------------------------------- #
# Scopes asked
# --------------------------------------------------------------------------- #
def test_no_x_grant_asks_follows_write():
    """Unfollowing on X moved to another product: Postory asks no follow scope."""
    from app.services.x_connector_auth import X_OAUTH2_LOGIN_SCOPES

    assert "follows.write" not in X_OAUTH2_SCOPES.split()
    assert "follows.write" not in X_OAUTH2_LOGIN_SCOPES.split()
    assert "follows.write" not in X_OAUTH2_LOGIN_READ_SCOPES.split()


# --------------------------------------------------------------------------- #
# Token paths carry X's scope string
# --------------------------------------------------------------------------- #
async def test_connect_exchange_returns_the_scope_x_granted(fake_redis, mock_http):
    fake_redis.set("x:oauth:pkce:st", json.dumps({"verifier": "v", "user_id": USER}), ex=600)
    mock_x_api(
        mock_http, "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200, "scope": GRANTED},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"id": "1", "username": "u"}})

    result = await exchange_x_token("code", "st", USER)

    assert result["scope"] == GRANTED


async def test_connect_exchange_without_scope_returns_none(fake_redis, mock_http):
    fake_redis.set("x:oauth:pkce:st", json.dumps({"verifier": "v", "user_id": USER}), ex=600)
    mock_x_api(mock_http, "/2/oauth2/token", {"access_token": "AT", "expires_in": 7200}, method="POST")
    mock_x_api(mock_http, "/2/users/me", {"data": {"id": "1", "username": "u"}})

    assert (await exchange_x_token("code", "st", USER))["scope"] is None


async def test_sign_in_exchange_returns_the_scope_x_granted(fake_redis, mock_http, monkeypatch):
    monkeypatch.setattr(settings, "x_client_id", "cid")
    state = get_x_login_auth_url()["state"]
    mock_x_api(
        mock_http, "/2/oauth2/token",
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 7200, "scope": GRANTED},
        method="POST",
    )
    mock_x_api(mock_http, "/2/users/me", {"data": {"id": "1", "username": "u"}})

    result = await exchange_x_login_code("code", state)

    assert result["scope"] == GRANTED


def test_signup_ticket_keeps_scope_and_scope_variant(fake_redis):
    ticket = issue_signup_ticket(_exchanged(GRANTED, scope_variant="write"))

    payload = consume_signup_ticket(ticket)

    assert payload["scope"] == GRANTED
    assert payload["scope_variant"] == "write"


def test_read_sign_in_stays_read_only_after_the_email_detour(db, fake_redis):
    """Before the ticket dropped ``scope_variant``, so a read-only token
    finished through the email form was attached as a connection."""
    user = make_user(db)
    ticket = issue_signup_ticket(_exchanged(X_OAUTH2_LOGIN_READ_SCOPES, scope_variant="read"))
    tokens = consume_signup_ticket(ticket)

    assert attach_x_connection(db, user, tokens, BackgroundTasks()) is None
    assert db.query(SocialConnection).filter(SocialConnection.user_id == user.id).count() == 0


# --------------------------------------------------------------------------- #
# The one writer: upsert_x_connection
# --------------------------------------------------------------------------- #
def test_new_connection_stores_the_granted_scopes(db, no_background):
    user = make_user(db)

    conn = upsert_x_connection(db, user.id, _exchanged(GRANTED), BackgroundTasks())

    db.refresh(conn)
    assert conn.granted_scopes == GRANTED


@pytest.mark.parametrize("new_scope", [NO_FOLLOWS, None])
def test_reconnect_replaces_the_scopes_never_merges(db, no_background, new_scope):
    user = make_user(db)
    existing = make_x_connection(db, user, platform_user_id="x-scope-1", granted_scopes=GRANTED)

    conn = upsert_x_connection(db, user.id, _exchanged(new_scope), BackgroundTasks())

    assert conn.id == existing.id
    db.refresh(conn)
    assert conn.granted_scopes == new_scope


# --------------------------------------------------------------------------- #
# Refresh
# --------------------------------------------------------------------------- #
async def test_refresh_request_returns_the_scope(mock_http):
    mock_x_api(
        mock_http, "/2/oauth2/token",
        {"access_token": "AT2", "refresh_token": "RT2", "expires_in": 7200, "scope": NO_FOLLOWS},
        method="POST",
    )

    result = await tr._x_refresh_request("conn-1", "RT")

    assert result["scope"] == NO_FOLLOWS


class _Conn:
    def __init__(self, granted_scopes):
        self.id = "conn-1"
        self.user_id = "user-1"
        self.auth_version = "oauth2"
        self.access_token = "at"
        self.refresh_token = "rt"
        self.token_status = "valid"
        self.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        self.granted_scopes = granted_scopes


class _DB:
    def refresh(self, obj, with_for_update=False):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.mark.parametrize(
    ("returned", "expected"),
    [(NO_FOLLOWS, NO_FOLLOWS), (None, GRANTED), ("", GRANTED)],
    ids=["replaced", "absent-keeps", "empty-keeps"],
)
async def test_refresh_replaces_scopes_and_keeps_them_when_x_sends_none(monkeypatch, returned, expected):
    async def fake_refresh(cid, rt):
        return {"access_token": "new", "refresh_token": "rt2", "expires_in": 7200, "scope": returned}

    monkeypatch.setattr(tr, "refresh_x_token", fake_refresh)
    conn = _Conn(GRANTED)

    assert await tr.ensure_x_token_fresh(conn, _DB()) is True

    assert conn.access_token == "new"
    assert conn.granted_scopes == expected


