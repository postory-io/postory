"""HTTP disconnect, shared queue consequences, and credential-only expiry."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette

from app.mcp import grant_store, oauth_store
from app.mcp.connection_state import credential_states, reconnect_preview
from app.mcp.oauth_policy import mcp_resource
from app.mcp.oauth_provider import MCP_SCOPES, PostoryOAuthProvider
from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant, McpOAuthRefreshToken
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from tests.factories import auth_headers, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._oauth_support import _client_info, _grant

pytestmark = pytest.mark.db


async def test_public_http_refresh_revoke_is_opaque_and_kills_access(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    app_client = _client_info()
    await provider.register_client(app_client)
    tokens = await _grant(provider, app_client, user)
    app = Starlette(routes=provider.get_routes())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        refreshed = await http.post("/token", data={
            "client_id": app_client.client_id, "grant_type": "refresh_token",
            "refresh_token": tokens.refresh_token, "resource": mcp_resource(),
        })
        assert refreshed.status_code == 200, refreshed.text
        current = refreshed.json()
        response = await http.post("/revoke", data={
            "client_id": app_client.client_id, "token": current["refresh_token"],
            "token_type_hint": "refresh_token",
        })
        assert response.status_code == 200 and response.content == b""
        assert response.headers["cache-control"] == "no-store"
        assert await provider.load_access_token(tokens.access_token) is None
        assert await provider.load_access_token(current["access_token"]) is None
        unknown = await http.post("/revoke", data={
            "client_id": app_client.client_id, "token": "unknown", "token_type_hint": "future_hint",
        })
        assert unknown.status_code == 200 and unknown.content == b""
    assert db.query(McpAuditEvent).filter_by(user_id=user.id, tool="oauth.revoke").count() == 1


async def test_revoke_keeps_confidential_auth_and_foreign_token_boundaries(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    owner = _client_info()
    other = _client_info(token_endpoint_auth_method="client_secret_post", client_secret="secret")
    for app_client in (owner, other):
        await provider.register_client(app_client)
    tokens = await _grant(provider, owner, user)
    app = Starlette(routes=provider.get_routes())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        data = {"client_id": other.client_id, "token": tokens.refresh_token}
        denied = await http.post("/revoke", data=data)
        assert denied.status_code == 401
        data["client_secret"] = "secret"
        assert (await http.post("/revoke", data=data)).status_code == 200
    assert await provider.load_access_token(tokens.access_token) is not None


@pytest.mark.parametrize("reason", ["user", "client_revoke", "refresh_reuse", "reconsent"])
def test_every_revoke_path_cancels_pending_deliveries_without_transferring_authority(db, reason):
    user = make_user(db)
    connection = make_x_connection(db, user)
    app_client = _client_info()
    grant_id = grant_store.create_grant(user.id, app_client.client_id, MCP_SCOPES, 0)
    post = make_post(db, user)
    schedule = ScheduledPost(post_id=post.id, social_connection_id=connection.id,
        user_id=user.id, scheduled_at=datetime.now(timezone.utc) + timedelta(days=1),
        mcp_grant_id=grant_id, status="pending")
    direct = PublishTask(user_id=user.id, post_id=post.id, platform="x",
        social_connection_id=connection.id, mcp_grant_id=grant_id, status="pending")
    db.add_all([schedule, direct])
    db.commit()
    assert reconnect_preview(user.id, app_client.client_id) == (True, 2)
    if reason == "reconsent":
        replacement, replaced, cancelled = grant_store.create_grant_replacing_with_counts(
            user.id, app_client.client_id, MCP_SCOPES, 0,
        )
        assert replaced and cancelled == 2 and replacement != grant_id
    elif reason == "user":
        from app.services.mcp_grants import revoke_grant
        assert revoke_grant(db, user, grant_id)["cancelled_schedules"] == 2
    else:
        assert grant_store.revoke_grant(grant_id, reason)["cancelled_schedules"] == 2
    db.expire_all()
    assert schedule.status == "cancelled" and direct.status == "failed"
    assert schedule.mcp_grant_id == direct.mcp_grant_id == grant_id
    assert db.get(McpOAuthGrant, grant_id).revoked_reason == reason
    assert grant_store.revoke_grant(grant_id, "client_revoke") is None
    assert db.query(McpAuditEvent).filter_by(grant_id=grant_id).count() == 1


def test_unknown_long_revoke_reason_is_bounded_and_repeat_is_noop(db):
    user = make_user(db)
    grant_id = grant_store.create_grant(user.id, "client", MCP_SCOPES, 0)
    reason = "diagnostic_" * 10
    assert grant_store.revoke_grant(grant_id, reason) is not None
    assert grant_store.revoke_grant(grant_id, "user") is None
    db.expire_all()
    assert db.get(McpOAuthGrant, grant_id).revoked_reason == reason[:32]
    assert db.query(McpAuditEvent).filter_by(grant_id=grant_id).count() == 1


@pytest.mark.parametrize("case,expected", [
    ("fresh_consent", "awaiting_connection"), ("abandoned", "reconnect_required"),
    ("live_refresh", "active"), ("expired_refresh", "reconnect_required"),
    ("access_still_live", "active"), ("missing_client", "reconnect_required"),
])
def test_credential_health_does_not_revoke_standing_authority(db, case, expected):
    user = make_user(db)
    app_client = _client_info()
    if case != "missing_client":
        oauth_store.save_client(app_client.client_id, app_client.model_dump(mode="json"))
    grant_id = grant_store.create_grant(user.id, app_client.client_id, MCP_SCOPES, 0)
    grant = db.get(McpOAuthGrant, grant_id)
    now = datetime.now(timezone.utc)
    if case != "fresh_consent":
        grant.created_at = now - timedelta(days=100)
    if case in ("live_refresh", "expired_refresh", "access_still_live"):
        db.add(McpOAuthRefreshToken(token_hash=uuid4().hex, user_id=user.id,
            client_id=app_client.client_id, grant_id=grant_id, scopes=MCP_SCOPES,
            token_version=0, created_at=now - (timedelta(hours=1) if case == "access_still_live" else timedelta(days=100)),
            expires_at=now + timedelta(days=1) if case == "live_refresh" else now - timedelta(days=1)))
    db.flush()
    assert credential_states(db, [grant])[grant_id] == expected
    assert grant.revoked_at is None


def test_identity_mismatch_does_not_consume_consent(client, db, fake_redis):
    user = make_user(db)
    txn_id = oauth_store.create_txn({"client_id": "client", "redirect_uri": "http://localhost/cb", "scopes": MCP_SCOPES})
    response = client.post("/api/mcp/oauth/consent", headers=auth_headers(user), json={
        "txn_id": txn_id, "approve": True, "expected_user_id": str(uuid4()),
    })
    assert response.status_code == 409
    assert oauth_store.peek_txn(txn_id) is not None
    assert db.query(McpOAuthGrant).filter_by(user_id=user.id).count() == 0
