"""Bluesky OAuth access/refresh token lifecycle."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.services.bluesky import core
from app.services.bluesky import token_refresh as tr

UTC = timezone.utc


def _connection(**overrides):
    values = {
        "id": "bsky-1",
        # SocialConnection.user_id is nullable=False, so the real object always
        # carries it — this stand-in just predated anything reading it. The
        # terminal-grant branch reports WHO has to reconnect, which is the only
        # actionable part of that event, so leaving it off the fixture made the
        # test assert against a connection shape production never produces.
        "user_id": "11111111-1111-1111-1111-111111111111",
        "access_token": "access-old",
        "refresh_token": "refresh-old",
        "token_status": "valid",
        "token_expires_at": datetime.now(UTC) - timedelta(minutes=1),
        "platform_user_id": "did:plc:test",
        "platform_username": "test.bsky.social",
        "platform_auth_meta": json.dumps(
            {
                "pds_url": "https://custom-pds.example",
                "authserver_iss": "https://auth.custom-pds.example",
                "dpop_private_jwk": '{"kty":"EC"}',
                "dpop_authserver_nonce": "old-nonce",
                "dpop_pds_nonce": "pds-nonce",
            }
        ),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeDB:
    def __init__(self, on_refresh=None):
        self.on_refresh = on_refresh
        self.refresh_calls = []
        self.commits = 0
        self.rollbacks = 0

    def refresh(self, connection, with_for_update=False):
        self.refresh_calls.append(with_for_update)
        if self.on_refresh:
            self.on_refresh(connection)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


@pytest.mark.asyncio
async def test_fresh_access_token_skips_refresh_and_lock(monkeypatch):
    connection = _connection(
        token_expires_at=datetime.now(UTC)
        + timedelta(seconds=tr.BLUESKY_REFRESH_BUFFER_SECONDS + 60)
    )
    db = FakeDB()

    async def unexpected(_connection):
        raise AssertionError("fresh token should not rotate")

    monkeypatch.setattr(tr, "refresh_bluesky_token", unexpected)

    assert await tr.ensure_bluesky_token_fresh(connection, db) is True
    assert db.refresh_calls == []


@pytest.mark.asyncio
async def test_refresh_rotates_both_tokens_and_nonce_under_lock(monkeypatch):
    connection = _connection()
    db = FakeDB()

    async def rotate(_connection):
        return {
            "access_token": "access-new",
            "refresh_token": "refresh-new",
            "expires_in": 900,
            "dpop_authserver_nonce": "new-nonce",
            "dpop_private_jwk": '{"kty":"EC"}',
        }

    monkeypatch.setattr(tr, "refresh_bluesky_token", rotate)

    assert await tr.ensure_bluesky_token_fresh(connection, db) is True
    assert db.refresh_calls == [True]
    assert connection.access_token == "access-new"
    assert connection.refresh_token == "refresh-new"
    assert json.loads(connection.platform_auth_meta)["dpop_authserver_nonce"] == "new-nonce"
    assert connection.token_status == "valid"
    assert db.commits == 1


@pytest.mark.asyncio
async def test_concurrent_loser_reloads_winners_token_without_second_rotation(
    monkeypatch,
):
    connection = _connection()

    def concurrent_winner(conn):
        conn.access_token = "winner-access"
        conn.refresh_token = "winner-refresh"
        conn.token_expires_at = datetime.now(UTC) + timedelta(
            seconds=tr.BLUESKY_REFRESH_BUFFER_SECONDS + 60
        )

    db = FakeDB(on_refresh=concurrent_winner)

    async def unexpected(_connection):
        raise AssertionError("single-use refresh token was redeemed twice")

    monkeypatch.setattr(tr, "refresh_bluesky_token", unexpected)

    assert await tr.ensure_bluesky_token_fresh(connection, db) is True
    assert connection.refresh_token == "winner-refresh"
    assert db.refresh_calls == [True]
    assert db.commits == 1


@pytest.mark.asyncio
async def test_transient_failure_does_not_expire_connection(monkeypatch):
    connection = _connection()
    db = FakeDB()

    async def unavailable(_connection):
        return None

    monkeypatch.setattr(tr, "refresh_bluesky_token", unavailable)

    with pytest.raises(tr.BlueskyTokenRefreshTransient):
        await tr.ensure_bluesky_token_fresh(connection, db)

    assert connection.token_status == "valid"
    assert db.rollbacks == 1
    assert db.commits == 0


@pytest.mark.asyncio
async def test_invalid_refresh_grant_marks_connection_expired(monkeypatch):
    connection = _connection()
    db = FakeDB()

    async def rejected(_connection):
        return {"dead": True}

    monkeypatch.setattr(tr, "refresh_bluesky_token", rejected)

    assert await tr.ensure_bluesky_token_fresh(connection, db) is False
    assert connection.token_status == "expired"
    assert db.commits == 1


@pytest.mark.asyncio
async def test_custom_pds_issuer_is_used_for_refresh(monkeypatch):
    connection = _connection()
    captured = {}

    monkeypatch.setattr(core, "_client_id_and_redirect", lambda: ("client-id", "redirect"))
    monkeypatch.setattr(core, "_client_secret_jwk", lambda: "client-key")

    def token_request(user, client_id, client_secret):
        captured.update(user)
        assert client_id == "client-id"
        assert client_secret == "client-key"
        return (
            {
                "access_token": "access-new",
                "refresh_token": "refresh-new",
                "expires_in": 900,
            },
            "new-nonce",
        )

    from app.services.bluesky import oauth

    monkeypatch.setattr(oauth, "refresh_token_request", token_request)

    result = await tr.refresh_bluesky_token(connection)

    assert result["refresh_token"] == "refresh-new"
    assert captured["authserver_iss"] == "https://auth.custom-pds.example"
    assert captured["pds_url"] == "https://custom-pds.example"


@pytest.mark.asyncio
async def test_only_invalid_grant_is_terminal(monkeypatch):
    connection = _connection()
    monkeypatch.setattr(core, "_client_id_and_redirect", lambda: ("client-id", "redirect"))
    monkeypatch.setattr(core, "_client_secret_jwk", lambda: "client-key")

    from app.services.bluesky import oauth

    def raise_status(error):
        request = httpx.Request("POST", "https://auth.example/oauth/token")
        response = httpx.Response(400, request=request, json={"error": error})
        raise httpx.HTTPStatusError("rejected", request=request, response=response)

    monkeypatch.setattr(
        oauth,
        "refresh_token_request",
        lambda *_args: raise_status("invalid_grant"),
    )
    assert await tr.refresh_bluesky_token(connection) == {"dead": True}

    monkeypatch.setattr(
        oauth,
        "refresh_token_request",
        lambda *_args: raise_status("invalid_client"),
    )
    assert await tr.refresh_bluesky_token(connection) is None


@pytest.mark.asyncio
async def test_pds_401_forces_one_refresh_then_retries(monkeypatch):
    connection = _connection(
        token_expires_at=datetime.now(UTC) + timedelta(minutes=50)
    )
    db = FakeDB()
    seen_tokens = []

    def pds_request(_method, url, user, **_kwargs):
        seen_tokens.append(user["access_token"])
        request = httpx.Request("POST", url)
        if len(seen_tokens) == 1:
            return httpx.Response(401, request=request), "nonce-1"
        return httpx.Response(200, request=request, json={"ok": True}), "nonce-2"

    async def forced_refresh(conn, _db, *, force=False):
        assert force is True
        conn.access_token = "access-new"
        return True

    from app.services.bluesky import oauth

    monkeypatch.setattr(oauth, "pds_authed_req", pds_request)
    monkeypatch.setattr(tr, "ensure_bluesky_token_fresh", forced_refresh)

    result = await core._pds_req(connection, db, "POST", "/xrpc/test")

    assert result == {"ok": True}
    assert seen_tokens == ["access-old", "access-new"]
    assert connection.token_status == "valid"


# ── The issuing OAuth client ─────────────────────────────────
# A worktree stack's loopback client_id embeds its own port, so it differs from
# the client that issued the dev DB's tokens; its refresh got invalid_grant and
# expired the real connection.

ISSUER_CLIENT = "http://localhost?redirect_uri=http%3A%2F%2F127.0.0.1%3A5550%2Fcb"
OTHER_CLIENT = "http://localhost?redirect_uri=http%3A%2F%2F127.0.0.1%3A6650%2Fcb"


def _with_client(client_id):
    meta = json.loads(_connection().platform_auth_meta)
    meta["client_id"] = client_id
    return _connection(platform_auth_meta=json.dumps(meta))


def _token_ok(calls):
    def token_request(_user, client_id, _secret):
        calls.append(client_id)
        return {"access_token": "access-new", "refresh_token": "refresh-new", "expires_in": 900}, "n"

    return token_request


@pytest.mark.asyncio
async def test_foreign_client_makes_no_call_and_keeps_the_row_valid(monkeypatch, caplog):
    from app.services.bluesky import oauth

    connection = _with_client(ISSUER_CLIENT)
    db = FakeDB()
    monkeypatch.setattr(core, "_client_id_and_redirect", lambda: (OTHER_CLIENT, "redirect"))
    monkeypatch.setattr(core, "_client_secret_jwk", lambda: None)

    def unexpected(*_args):
        raise AssertionError("refresh token spent under a foreign client")

    monkeypatch.setattr(oauth, "refresh_token_request", unexpected)

    assert await tr.refresh_bluesky_token(connection) is None
    (record,) = [r for r in caplog.records if getattr(r, "failure_kind", None)]
    assert record.failure_kind == "bluesky_client_mismatch"
    assert record.connection_id == "bsky-1" and record.platform == "bluesky"

    with pytest.raises(tr.BlueskyTokenRefreshTransient):
        await tr.ensure_bluesky_token_fresh(connection, db)
    assert connection.token_status == "valid"
    assert connection.refresh_token == "refresh-old"
    assert json.loads(connection.platform_auth_meta)["client_id"] == ISSUER_CLIENT


@pytest.mark.asyncio
async def test_issuing_client_refreshes_and_keeps_its_id(monkeypatch):
    from app.services.bluesky import oauth

    connection = _with_client(ISSUER_CLIENT)
    calls = []
    monkeypatch.setattr(core, "_client_id_and_redirect", lambda: (ISSUER_CLIENT, "redirect"))
    monkeypatch.setattr(core, "_client_secret_jwk", lambda: None)
    monkeypatch.setattr(oauth, "refresh_token_request", _token_ok(calls))

    assert await tr.ensure_bluesky_token_fresh(connection, FakeDB()) is True
    assert calls == [ISSUER_CLIENT]
    assert connection.refresh_token == "refresh-new"
    assert json.loads(connection.platform_auth_meta)["client_id"] == ISSUER_CLIENT


@pytest.mark.asyncio
async def test_legacy_row_refreshes_as_before_and_records_the_client(monkeypatch):
    from app.services.bluesky import oauth

    connection = _connection()  # no client_id recorded
    calls = []
    monkeypatch.setattr(core, "_client_id_and_redirect", lambda: (ISSUER_CLIENT, "redirect"))
    monkeypatch.setattr(core, "_client_secret_jwk", lambda: None)
    monkeypatch.setattr(oauth, "refresh_token_request", _token_ok(calls))

    assert await tr.ensure_bluesky_token_fresh(connection, FakeDB()) is True
    assert calls == [ISSUER_CLIENT]
    meta = json.loads(connection.platform_auth_meta)
    assert meta["client_id"] == ISSUER_CLIENT
    assert meta["pds_url"] == "https://custom-pds.example"


def test_pds_session_write_keeps_the_issuing_client():
    connection = _with_client(ISSUER_CLIENT)
    user = core._session_user(connection)
    user["dpop_pds_nonce"] = "pds-new"

    core._persist_session(connection, user)

    meta = json.loads(connection.platform_auth_meta)
    assert meta["client_id"] == ISSUER_CLIENT and meta["dpop_pds_nonce"] == "pds-new"
