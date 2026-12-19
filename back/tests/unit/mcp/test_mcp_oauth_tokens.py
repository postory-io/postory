"""The life of a minted MCP token: rotation, reuse, revocation.

Split from ``test_mcp_oauth.py`` on the object boundary — that file covers the
flow that PRODUCES a token (DCR, authorize, consent, the grant, code
exchange); this one covers what happens to it afterwards. Shared arrange
helpers live in ``_oauth_support.py``.

The invariants under test:

- a refresh token is single-use, and its replacement stays inside the grant;
- **presenting a spent refresh token revokes the whole grant** — sequentially
  (caught in ``load_refresh_token``, the only place it can be, because the SDK
  answers ``invalid_grant`` before ``exchange_refresh_token`` ever runs) and
  concurrently (the atomic consume picks one winner; the loser gets the same
  verdict). An unknown hash is NOT a replay and revokes nothing;
- **every mint reads the live grant and nothing else**, so a permission the
  user ticks in Postory reaches the app at its next refresh and one they untick
  stops the very next call — neither needs a reconnect, and neither can be
  blocked by a client that asks for less than it was given (``oauth_provider``);
- ``/revoke`` kills the grant, not just the token that was presented, and it
  keeps the FIRST reason of record.
"""

from __future__ import annotations

import secrets
import uuid

import pytest
from mcp.server.auth.provider import TokenError

from app.mcp import grant_store, oauth_store
from app.mcp.auth import verify_postory_token
from app.mcp.oauth_provider import MCP_SCOPES, PostoryOAuthProvider
from app.models.mcp_oauth import McpOAuthGrant
from app.mcp.oauth_policy import decode_mcp_token as decode_token
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._oauth_support import _client_info, _consent, _grant, _params

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# Refresh rotation + reuse
# --------------------------------------------------------------------------- #
async def test_refresh_rotates_and_old_token_dies(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    assert loaded is not None
    new_tokens = await provider.exchange_refresh_token(client, loaded, loaded.scopes)
    assert new_tokens.refresh_token != tokens.refresh_token
    assert await provider.load_refresh_token(client, new_tokens.refresh_token) is not None


async def test_refresh_bound_to_client(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    assert await provider.load_refresh_token(_client_info(), tokens.refresh_token) is None


async def test_version_bump_kills_refresh(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    user.token_version = (user.token_version or 0) + 1
    db.flush()
    with pytest.raises(TokenError):
        await provider.exchange_refresh_token(client, loaded, loaded.scopes)


async def test_sequential_refresh_replay_revokes_the_grant(db, fake_redis):
    """Presenting a SPENT refresh token is fatal to the whole grant.

    The SDK never reaches exchange_refresh_token for a spent token — it calls
    load_refresh_token first and answers invalid_grant on None — so this is the
    only place the replay can be seen.
    """
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    rotated = await provider.exchange_refresh_token(client, loaded, loaded.scopes)

    # The spent token, presented again.
    assert await provider.load_refresh_token(client, tokens.refresh_token) is None

    replayed_grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(replayed_grant)
    assert replayed_grant.revoked_at is not None
    assert replayed_grant.revoked_reason == "refresh_reuse"
    # and the descendant the thief would have used is dead with it
    assert await provider.load_refresh_token(client, rotated.refresh_token) is None
    assert await provider.load_access_token(rotated.access_token) is None


async def test_unknown_refresh_hash_is_not_a_replay(db, fake_redis):
    """A hash we never issued is a typo or a scanner, not a stolen token — it
    must not revoke anything."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    assert await provider.load_refresh_token(client, secrets.token_urlsafe(48)) is None
    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.revoked_at is None


async def test_concurrent_consume_has_one_winner(db, fake_redis):
    """The atomic UPDATE … WHERE revoked_at IS NULL is what stops two
    concurrent uses of one token from both minting a descendant."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)

    first = oauth_store.consume_refresh_token(
        tokens.refresh_token, list(MCP_SCOPES), user.token_version or 0
    )
    second = oauth_store.consume_refresh_token(
        tokens.refresh_token, list(MCP_SCOPES), user.token_version or 0
    )
    assert first is not None
    assert second is None


async def test_lost_consume_inside_exchange_revokes_the_grant(db, fake_redis):
    """The concurrent loser gets the same verdict as a sequential replay."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    # Somebody else spends it between our load and our exchange.
    oauth_store.consume_refresh_token(
        tokens.refresh_token, list(MCP_SCOPES), user.token_version or 0
    )
    with pytest.raises(TokenError):
        await provider.exchange_refresh_token(client, loaded, loaded.scopes)

    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.revoked_reason == "refresh_reuse"


async def test_refresh_scopes_follow_the_grant(db, fake_redis):
    """A refresh row is never wider than the live grant: what ``get_refresh_
    token_row`` hands back is the stored list intersected with that row."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    grant = db.get(McpOAuthGrant, grant_id)
    grant.scopes = ["postory:read", "postory:drafts"]
    db.flush()

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    assert set(loaded.scopes) == {"postory:read", "postory:drafts"}


# --------------------------------------------------------------------------- #
# The grant is the authority
# --------------------------------------------------------------------------- #
async def _connect_without_publish(provider, client, user):
    """The incident's shape: a client whose authorize request omits
    ``postory:publish`` (ChatGPT does), consented and exchanged for a token."""
    asked = [s for s in MCP_SCOPES if s != "postory:publish"]
    url = await provider.authorize(client, _params(scopes=asked))
    txn = oauth_store.consume_txn(url.split("txn=")[1])
    # Publish is OFFERED with drafts even when the client omits it, so
    # what leaves the user without it is leaving the box unticked on consent.
    txn = {**txn, "scopes": [s for s in txn["scopes"] if s != "postory:publish"]}
    code, grant_id = _consent(txn, user)
    loaded = await provider.load_authorization_code(client, code)
    return await provider.exchange_authorization_code(client, loaded), grant_id


async def test_ticking_a_permission_on_reaches_the_app_at_its_next_refresh(db, fake_redis):
    """The fix for a real user who could never publish (Product analytics).

    ChatGPT's authorize request carries no ``postory:publish``, so the grant —
    and the token — started without it. Ticking the box in Postory used to be
    unreachable: the mint was capped by the client's frozen list, and so was
    every refresh after it. Now the mint reads the grant, so the tick lands on
    the next refresh and the widened set is stored in the new rotation row.
    """
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens, grant_id = await _connect_without_publish(provider, client, user)
    assert "postory:publish" not in tokens.scope.split()
    assert "postory:publish" not in (await verify_postory_token(tokens.access_token)).scopes

    # What Settings writes (``services/mcp_grants.update_grant_scopes``).
    grant = db.get(McpOAuthGrant, grant_id)
    grant.scopes = list(MCP_SCOPES)
    db.flush()

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    # The client asks for what it has always asked for — it never learns.
    assert "postory:publish" not in loaded.scopes
    refreshed = await provider.exchange_refresh_token(client, loaded, loaded.scopes)
    assert refreshed.scope.split() == MCP_SCOPES  # RFC 6749 §5.1
    assert "postory:publish" in (await verify_postory_token(refreshed.access_token)).scopes
    child = await provider.load_refresh_token(client, refreshed.refresh_token)
    assert "postory:publish" in child.scopes


async def test_unticking_a_permission_stops_the_very_next_call(db, fake_redis):
    """Narrowing needs no refresh at all: ``auth`` intersects the signed
    ceiling with the live grant on every call, so the token in the app's hand
    loses the permission the moment the box is cleared."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])
    assert "postory:publish" in (await verify_postory_token(tokens.access_token)).scopes

    grant = db.get(McpOAuthGrant, grant_id)
    grant.scopes = ["postory:read", "postory:drafts"]
    db.flush()

    assert (await verify_postory_token(tokens.access_token)).scopes == [
        "postory:drafts", "postory:read"
    ]


async def test_a_revoked_grant_still_mints_nothing(db, fake_redis):
    """Minting from the grant did not soften any grant check: a revoked row is
    refused at both exchanges, and the client gets ``invalid_grant``."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    grant_store.revoke_grant(grant_id, "user")
    with pytest.raises(TokenError):
        await provider.exchange_refresh_token(client, loaded, loaded.scopes)
    # and it is dead to a fresh presentation too
    assert await provider.load_refresh_token(client, tokens.refresh_token) is None


async def test_a_grant_without_the_base_scope_mints_nothing(db, fake_redis):
    """``BASE_SCOPE`` is enforced on the grant now that the requested list is
    not consulted — a token minted without it is one the SDK's bearer
    middleware would refuse on every call (``grant_verdict``)."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    grant = db.get(McpOAuthGrant, grant_id)
    grant.scopes = ["postory:drafts"]
    db.flush()
    with pytest.raises(TokenError):
        await provider.exchange_refresh_token(client, loaded, loaded.scopes)


# --------------------------------------------------------------------------- #
# Revocation (RFC 7009)
# --------------------------------------------------------------------------- #
async def test_revoke_access_token_kills_the_grant(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    access = await provider.load_access_token(tokens.access_token)
    await provider.revoke_token(access)

    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.revoked_reason == "client_revoke"
    assert await provider.load_access_token(tokens.access_token) is None
    assert await provider.load_refresh_token(client, tokens.refresh_token) is None


async def test_revoke_refresh_token_kills_the_grant(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    grant_id = uuid.UUID(decode_token(tokens.access_token)["gid"])

    loaded = await provider.load_refresh_token(client, tokens.refresh_token)
    await provider.revoke_token(loaded)

    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.revoked_reason == "client_revoke"
    assert await provider.load_access_token(tokens.access_token) is None


def test_revoke_is_idempotent_and_keeps_the_first_reason(db):
    user = make_user(db)
    grant_id = grant_store.create_grant(user.id, "c1", list(MCP_SCOPES), 0)
    assert grant_store.revoke_grant(grant_id, "user") is not None
    assert grant_store.revoke_grant(grant_id, "client_revoke") is None
    grant = db.get(McpOAuthGrant, grant_id)
    db.refresh(grant)
    assert grant.revoked_reason == "user"
