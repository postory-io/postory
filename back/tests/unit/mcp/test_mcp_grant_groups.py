"""Settings → AI apps: app families, the "older" fold and its one-click prune.

Pinned here:

- the family each real prod registration lands in (``mcp/client_family``),
  Gemini by its redirect host because it registers as ``Google``;
- a grant used (a tool call or a token refresh) within ``STALE_AFTER`` is
  never older, the most recently active grant of a group never is, a paused
  one never is — so the prune can never take a live client away;
- the prune revokes only the older grants of the group it names, and a
  revoked grant's refresh and access tokens are refused at once.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.mcp.client_family import client_family
from app.mcp.oauth_provider import PostoryOAuthProvider
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant, McpOAuthRefreshToken
from app.services.mcp_grant_groups import STALE_AFTER, older_ids, prune_older
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._oauth_support import _client_info, _grant

NOW = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "name, redirect, family",
    [
        ("Claude", "https://claude.ai/api/mcp/auth_callback", "claude"),
        ("Claude Code (postory)", "http://localhost:53123/callback", "claude_code"),
        ("ChatGPT", "https://chatgpt.com/connector_platform_oauth_redirect", "chatgpt"),
        ("Codex", "http://127.0.0.1:1455/callback", "codex"),
        ("Google", "https://oauth-redirect-sandbox.googleusercontent.com/r/x", "gemini"),
        ("Grok", "https://grok.com/oauth/callback", "grok"),
        ("Make", "https://www.make.com/oauth/cb/mcp", "make"),
        ("n8n", "http://localhost:5678/rest/oauth2-credential/callback", "n8n"),
        ("Zapier MCP Integration", "https://zapier.com/dashboard/auth/oauth/return/x", "zapier"),
        ("Cursor", "cursor://anysphere.cursor-retrieval/oauth/user-postory/callback", "cursor"),
        ("Gemini CLI", "http://localhost:7777/oauth/callback", "gemini_cli"),
        ("Postory review sweep", "http://127.0.0.1:9/cb", "other"),
        ("Claude", "https://claude.ai.evil.example/cb", "claude"),
        ("Totally New App", "https://claude.ai.evil.example/cb", "other"),
    ],
)
def test_family_of_each_registration(name, redirect, family):
    assert client_family({"client_name": name, "redirect_uris": [redirect]}) == family


def test_family_of_a_missing_blob_is_other():
    assert client_family(None) == "other"
    assert client_family({"client_name": None}) == "other"


def _g(days_idle, *, paused=False):
    return SimpleNamespace(
        id=uuid.uuid4(), paused_at=NOW if paused else None, _active=NOW - timedelta(days=days_idle)
    )


def test_older_is_superseded_idle_and_unpaused_only():
    newest_idle = _g(40)
    used_recently = _g(STALE_AFTER.days - 1)
    idle = _g(STALE_AFTER.days + 1)
    idle_paused = _g(90, paused=True)
    lone_idle_other_app = _g(200)
    claude = [newest_idle, used_recently, idle, idle_paused]
    grants = [*claude, lone_idle_other_app]
    keys = {g.id: "claude" for g in claude} | {lone_idle_other_app.id: "make"}
    # newest_idle is NOT the most recent here: used_recently is.
    older = older_ids(grants, keys, {g.id: g._active for g in grants}, NOW)
    assert older == {newest_idle.id, idle.id}


def test_the_most_recent_grant_of_a_group_is_never_older():
    a, b = _g(100), _g(300)
    older = older_ids([a, b], {a.id: "claude", b.id: "claude"}, {a.id: a._active, b.id: b._active}, NOW)
    assert older == {b.id}


# --------------------------------------------------------------------------- #
# The prune, on real grants and real tokens
# --------------------------------------------------------------------------- #
needs_db = pytest.mark.db


async def _connect(db, provider, user, name="Claude Code (postory)"):
    client = _client_info(client_name=name)
    db.add(McpOAuthClient(client_id=client.client_id, client_data=client.model_dump(mode="json")))
    db.flush()
    tokens = await _grant(provider, client, user)
    grant = (
        db.query(McpOAuthGrant)
        .filter(McpOAuthGrant.client_id == client.client_id, McpOAuthGrant.revoked_at.is_(None))
        .one()
    )
    return client, tokens, grant


def _age(db, grant, *, days, used_days=None):
    """Back-date the grant, its refresh rows and (optionally) its last call."""
    then = datetime.now(timezone.utc) - timedelta(days=days)
    grant.created_at = then
    grant.last_used_at = (
        datetime.now(timezone.utc) - timedelta(days=used_days) if used_days is not None else None
    )
    db.query(McpOAuthRefreshToken).filter(McpOAuthRefreshToken.grant_id == grant.id).update(
        {McpOAuthRefreshToken.created_at: then}, synchronize_session=False
    )
    db.flush()


@needs_db
async def test_prune_revokes_only_idle_superseded_grants_and_their_tokens_die(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    old_client, old_tokens, old_grant = await _connect(db, provider, user)
    used_client, used_tokens, used_grant = await _connect(db, provider, user)
    _new_client, new_tokens, new_grant = await _connect(db, provider, user)
    other_client, other_tokens, other_grant = await _connect(db, provider, user, name="Make")
    _age(db, old_grant, days=60)
    _age(db, used_grant, days=60, used_days=2)  # old by creation, used two days ago
    _age(db, other_grant, days=60)  # idle, but the only grant of its app

    revoked, cancelled = prune_older(db, user, "claude_code")
    assert (revoked, cancelled) == (1, 0)

    for grant in (old_grant, used_grant, new_grant, other_grant):
        db.refresh(grant)
    assert old_grant.revoked_at is not None and old_grant.revoked_reason == "user"
    assert used_grant.revoked_at is None
    assert new_grant.revoked_at is None
    assert other_grant.revoked_at is None

    # The revoked grant's tokens are refused at once; the kept ones still work.
    assert await provider.load_refresh_token(old_client, old_tokens.refresh_token) is None
    assert await provider.load_access_token(old_tokens.access_token) is None
    assert await provider.load_refresh_token(used_client, used_tokens.refresh_token) is not None
    assert await provider.load_refresh_token(other_client, other_tokens.refresh_token) is not None
    assert await provider.load_access_token(new_tokens.access_token) is not None


@needs_db
async def test_a_refresh_counts_as_use(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client, tokens, grant = await _connect(db, provider, user)
    await _connect(db, provider, user)
    _age(db, grant, days=60)
    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    await provider.exchange_refresh_token(client, loaded, loaded.scopes)

    assert prune_older(db, user, "claude_code") == (0, 0)
    db.refresh(grant)
    assert grant.revoked_at is None


@needs_db
async def test_list_and_prune_routes(client, db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    _c, _t, old_grant = await _connect(db, provider, user, name="Claude")
    _c, _t, new_grant = await _connect(db, provider, user, name="Claude")
    _age(db, old_grant, days=45)

    listed = client.get("/api/mcp/grants", headers=auth_headers(user)).json()["grants"]
    by_id = {row["id"]: row for row in listed}
    assert by_id[str(old_grant.id)]["app_family"] == "claude"
    assert by_id[str(old_grant.id)]["older"] is True
    assert by_id[str(new_grant.id)]["older"] is False

    response = client.post(
        "/api/mcp/grants/prune", headers=auth_headers(user), json={"group": "claude"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revoked"] == 1
    assert [row["id"] for row in body["grants"]] == [str(new_grant.id)]

    # Another user's prune touches nothing of this user's.
    stranger = make_user(db)
    again = client.post(
        "/api/mcp/grants/prune", headers=auth_headers(stranger), json={"group": "claude"}
    )
    assert again.json()["revoked"] == 0
    db.refresh(new_grant)
    assert new_grant.revoked_at is None
