"""Token refresh under the row lock: parallel callers refresh exactly once,
the rotated refresh token is what the database holds, invalid_grant is Reconnect."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.models.tool_connector import ToolConnection, ToolConnectorEvent
from app.services.tool_connectors import tokens
from app.services.tool_connectors.errors import REFRESH_UNAVAILABLE, RECONNECT_NEEDED, ToolConnectorError
from tests.factories import make_user
from tests.unit.tool_connectors.broker_support import ACCESS, MCP, REFRESH, TOKEN_URL, FakeMcp, FakeTokens

pytestmark = pytest.mark.db


def _connection(user_id, *, expires_in: int) -> ToolConnection:
    return ToolConnection(
        user_id=user_id, provider_slug="notion", name="Notion", chat_slug=f"notion-{uuid.uuid4().hex[:4]}",
        server_url=MCP, auth_kind="oauth",
        client_id="client-1", access_token=ACCESS, refresh_token=REFRESH, identity=uuid.uuid4().hex,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        oauth_meta={"token_endpoint": TOKEN_URL, "resource": MCP, "token_endpoint_auth_method": "none"},
    )


async def test_parallel_callers_refresh_exactly_once(engine, server):
    """Five callers on five real connections at once: one token request, one rotation,
    everyone gets the new token, the database holds the new refresh token."""
    factory = sessionmaker(bind=engine, autoflush=False)
    tokens_at = FakeTokens(server, FakeMcp(server))
    tokens_at.delay_s = 0.5
    setup = factory()
    user = make_user(setup)
    conn = _connection(user.id, expires_in=-60)
    setup.add(conn)
    setup.commit()
    conn_id, user_id = conn.id, user.id
    setup.close()
    try:
        auths = await asyncio.gather(*(tokens.fresh_auth(conn_id, session_factory=factory) for _ in range(5)))
        assert len(tokens_at.requests) == 1
        assert tokens_at.requests[0]["refresh_token"] == REFRESH and tokens_at.requests[0]["resource"] == MCP
        assert {a.bearer for a in auths} == {"ACCESS-1-rotated-0099"}
        check = factory()
        row = check.get(ToolConnection, conn_id)
        assert (row.refresh_token, row.access_token) == ("REFRESH-1-rotated-0099", "ACCESS-1-rotated-0099")
        assert row.expires_at > datetime.now(timezone.utc) + timedelta(minutes=50)
        check.close()
        # A valid token takes the fast path: no request.
        await tokens.fresh_auth(conn_id, session_factory=factory)
        assert len(tokens_at.requests) == 1
    finally:
        cleanup = factory()
        cleanup.execute(text("DELETE FROM tool_connections WHERE id = :i"), {"i": conn_id})
        cleanup.execute(text("DELETE FROM users WHERE id = :i"), {"i": user_id})
        cleanup.commit()
        cleanup.close()


async def test_invalid_grant_means_reconnect(db, server):
    tokens_at = FakeTokens(server, FakeMcp(server))
    tokens_at.valid = "SOMETHING-ELSE"  # our refresh token was already used: Notion revoked the grant
    conn = _connection(make_user(db).id, expires_in=10)
    db.add(conn)
    db.commit()
    with pytest.raises(ToolConnectorError) as info:
        await tokens.fresh_auth(conn.id)
    assert info.value.code == RECONNECT_NEEDED
    db.expire_all()
    row = db.get(ToolConnection, conn.id)
    assert (row.status, row.last_error_code) == ("reconnect", RECONNECT_NEEDED)
    assert row.refresh_token == REFRESH  # nothing overwritten
    assert db.query(ToolConnectorEvent).filter_by(connection_id=conn.id, kind="refresh_failed").count() == 1
    with pytest.raises(ToolConnectorError):  # no second request once it is Reconnect
        await tokens.fresh_auth(conn.id)
    assert len(tokens_at.requests) == 1


async def test_a_token_endpoint_blip_keeps_a_still_valid_token(db, server):
    server.on("POST", TOKEN_URL, httpx.Response(503))
    user = make_user(db)
    soon, gone = _connection(user.id, expires_in=30), _connection(user.id, expires_in=-5)
    gone.server_url = "https://mcp.other.example.com/mcp"
    db.add_all([soon, gone])
    db.commit()
    assert (await tokens.fresh_auth(soon.id)).bearer == ACCESS
    with pytest.raises(ToolConnectorError) as info:
        await tokens.fresh_auth(gone.id)
    assert info.value.code == REFRESH_UNAVAILABLE
    db.expire_all()
    assert {db.get(ToolConnection, c.id).status for c in (soon, gone)} == {"connected"}


async def test_an_api_key_is_the_bearer_and_a_401_on_it_means_reconnect(db, server):
    conn = ToolConnection(user_id=make_user(db).id, provider_slug="custom", name="Docs", chat_slug="docs",
                          server_url=MCP,
                          auth_kind="api_key", api_key="KEY-123456789")
    db.add(conn)
    db.commit()
    assert (await tokens.fresh_auth(conn.id)).bearer == "KEY-123456789"
    with pytest.raises(ToolConnectorError) as info:
        await tokens.fresh_auth(conn.id, stale_bearer="KEY-123456789")
    assert info.value.code == RECONNECT_NEEDED
    db.expire_all()
    assert db.get(ToolConnection, conn.id).status == "reconnect"
