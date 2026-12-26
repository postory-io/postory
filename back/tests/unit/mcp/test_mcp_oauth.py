"""MCP OAuth: DCR, authorize, consent, the grant, and the code exchange.

Everything up to a minted token. What happens to that token afterwards —
rotation, replay, revocation — is ``test_mcp_oauth_tokens.py``; shared arrange
helpers are in ``_oauth_support.py``.

Redis goes through ``fake_redis``; every DB helper opens its own
``SessionLocal``, which the ``db`` fixture binds to the test transaction.
The invariants under test:

- OAuth access tokens carry ``use:"mcp"`` — accepted by the MCP verifier,
  REJECTED by ``get_current_user`` (a connector token must never authorize
  the normal API) — plus ``cid``/``gid``, which is what binds them to a grant.
- **Consent creates exactly one LIVE grant per client**; a second consent
  replaces the first rather than adding one, and two different clients get two.
- Codes and grants snapshot ``token_version`` at consent time; a bump ("log out
  everywhere", password reset, ban) kills the exchange.
- Nothing client-supplied decides whose data a grant covers: the code is bound
  to the AUTHENTICATED approver and to the grant their approval created.
"""

from __future__ import annotations

import uuid

import pytest
from mcp.server.auth.provider import RegistrationError, TokenError

from app.api.deps import get_current_user
from app.config import settings
from app.mcp import grant_store, oauth_store
from app.mcp.oauth_provider import (
    MCP_SCOPES,
    PostoryOAuthProvider,
    mint_authorization_code,
)
from app.models.mcp_oauth import McpOAuthGrant
from app.utils.security import create_access_token
from app.mcp.oauth_policy import decode_mcp_token as decode_token
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._oauth_support import (
    REDIRECT,
    _authorize,
    _client_info,
    _grant,
    _live_grants,
    _params,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# DCR
# --------------------------------------------------------------------------- #
async def test_register_and_get_client_roundtrip(db, fake_redis):
    provider = PostoryOAuthProvider()
    info = _client_info()
    await provider.register_client(info)
    loaded = await provider.get_client(info.client_id)
    assert loaded is not None
    assert loaded.client_name == "Test MCP Client"
    assert str(loaded.redirect_uris[0]).rstrip("/") == REDIRECT
    assert await provider.get_client("nope") is None


async def test_register_rejects_oversize_metadata(db):
    provider = PostoryOAuthProvider()
    with pytest.raises(RegistrationError):
        await provider.register_client(_client_info(client_name="x" * 201))
    with pytest.raises(RegistrationError):
        await provider.register_client(
            _client_info(redirect_uris=[f"http://localhost/{i}" for i in range(11)])
        )


def test_revocation_and_base_scope_are_advertised(db):
    """RFC 7009 is on, and every grant must carry the base read scope."""
    provider = PostoryOAuthProvider()
    assert provider.revocation_options.enabled is True
    assert provider.required_scopes == ["postory:read"]


# --------------------------------------------------------------------------- #
# Authorize + consent
# --------------------------------------------------------------------------- #
async def test_authorize_parks_txn_and_redirects_to_consent(db, fake_redis):
    provider = PostoryOAuthProvider()
    client = _client_info()
    url = await provider.authorize(client, _params())
    assert "/ai-apps/connect?txn=" in url
    txn = oauth_store.peek_txn(url.split("txn=")[1])
    assert txn["client_id"] == client.client_id
    assert txn["scopes"] == MCP_SCOPES
    assert txn["state"] == "st4te"


@pytest.mark.parametrize("path, listing", [("/mcp/claude", True), ("/mcp/claude/", True), ("/mcp", False), (None, False)])
async def test_a_request_for_the_directory_address_is_marked_for_the_consent_page(db, fake_redis, path, listing):
    provider = PostoryOAuthProvider()
    resource = None if path is None else f"{settings.mcp_public_origin}{path}"
    url = await provider.authorize(_client_info(), _params(resource=resource))
    assert oauth_store.peek_txn(url.split("txn=")[1])["listing"] is listing


async def test_authorize_normalizes_omitted_scope(db, fake_redis):
    provider = PostoryOAuthProvider()
    url = await provider.authorize(_client_info(), _params(scopes=None))
    txn = oauth_store.peek_txn(url.split("txn=")[1])
    assert txn["scopes"] == MCP_SCOPES  # not None — AuthorizationCode needs a list


@pytest.mark.parametrize(
    "requested",
    [
        ["postory:read", "postory:drafts", "postory:publish"],  # pre-split default
        # A step-1 registration from before drafts existed — and THE
        # 2026-09-20 INCIDENT: every claude.ai connector registered that day
        # asked for `postory:read` and nothing else. The publish row was not
        # offered, so it never rendered on the consent page, never became a
        # checkbox in Settings, and no reconnect could produce it — we
        # could not publish a reply from claude.ai for hours.
        ["postory:read"],
    ],
)
async def test_authorize_offers_every_row_to_a_narrow_request(
    db, fake_redis, requested
):
    """A client asking in a vocabulary narrower than the product's gets the
    always-on drafts scope, read's old archive meaning, and the publish and
    import rows OFFERED — the consent page shows every one of them as a box
    before anything is granted (`scopes.OFFER_WITH`, `REQUIRED_SCOPES`)."""
    provider = PostoryOAuthProvider()
    url = await provider.authorize(_client_info(), _params(scopes=requested))
    txn = oauth_store.peek_txn(url.split("txn=")[1])
    # Canonical order, every row: a registration narrower than the vocabulary
    # must not silently remove a permission from the page.
    assert txn["scopes"] == [
        "postory:read", "postory:drafts", "postory:publish",
        "postory:data", "postory:import",
    ]


async def test_a_pre_split_registration_may_ask_for_the_new_scopes(db, fake_redis):
    """The SDK checks an authorize `scope` against the stored registration, so
    `get_client` must read an old one with the new vocabulary."""
    provider = PostoryOAuthProvider()
    info = _client_info(scope="postory:read postory:drafts postory:publish")
    await provider.register_client(info)
    loaded = await provider.get_client(info.client_id)
    assert loaded.scope.split() == MCP_SCOPES
    assert loaded.validate_scope("postory:read postory:data") == [
        "postory:read", "postory:data",
    ]


async def test_authorize_without_read_is_refused(db, fake_redis):
    from mcp.server.auth.provider import AuthorizeError

    provider = PostoryOAuthProvider()
    with pytest.raises(AuthorizeError):
        await provider.authorize(_client_info(), _params(scopes=["postory:data"]))


async def test_txn_outlives_a_newcomers_walk_to_consent(db, fake_redis):
    """Sign-up, the plan step and channel connects stand between Connect and
    consent; ten minutes did not cover them."""
    url = await PostoryOAuthProvider().authorize(_client_info(), _params())
    key = f"mcp:oauth:txn:{url.split('txn=')[1]}"
    assert fake_redis.ttl(key) > 45 * 60


async def test_txn_is_single_use(db, fake_redis):
    txn_id = oauth_store.create_txn({"client_id": "c"})
    assert oauth_store.consume_txn(txn_id) is not None
    assert oauth_store.consume_txn(txn_id) is None


async def test_consent_creates_one_live_grant(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    _, grant_id = await _authorize(provider, client, user)

    grants = _live_grants(db, user)
    assert [g.id for g in grants] == [grant_id]
    assert grants[0].client_id == client.client_id
    assert grants[0].scopes == MCP_SCOPES
    assert grants[0].token_version == (user.token_version or 0)


async def test_reconsent_replaces_the_earlier_grant(db, fake_redis):
    """One live grant per client is the invariant — a reconnect must not leave
    the old grant alive next to the new one."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    _, first = await _authorize(provider, client, user)
    _, second = await _authorize(provider, client, user)

    assert first != second
    assert [g.id for g in _live_grants(db, user)] == [second]
    replaced = db.get(McpOAuthGrant, first)
    assert replaced.revoked_at is not None
    assert replaced.revoked_reason == "reconsent"


async def test_two_clients_get_two_live_grants(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    _, first = await _authorize(provider, _client_info(), user)
    _, second = await _authorize(provider, _client_info(), user)
    assert {g.id for g in _live_grants(db, user)} == {first, second}


# --------------------------------------------------------------------------- #
# Code exchange
# --------------------------------------------------------------------------- #
async def test_full_grant_mints_mcp_token(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)

    assert tokens.expires_in == int(oauth_store.ACCESS_TOKEN_TTL.total_seconds())
    assert tokens.scope == " ".join(MCP_SCOPES)
    assert tokens.refresh_token

    claims = decode_token(tokens.access_token)
    assert claims["use"] == "mcp"
    # Stamped so the verifier never reads this token's ceiling as pre-split.
    assert claims["scv"] == 2
    assert claims["cid"] == client.client_id
    assert claims["gid"]
    assert claims["jti"]

    access = await provider.load_access_token(tokens.access_token)
    assert access is not None
    assert access.claims["user_id"] == str(user.id)
    assert access.claims["is_admin"] is False
    assert access.claims["grant_id"] == claims["gid"]


async def test_refresh_row_is_bound_to_the_grant(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    tokens = await _grant(provider, client, user)
    row = oauth_store.get_refresh_token_row(tokens.refresh_token)
    assert row is not None
    assert str(row["grant_id"]) == decode_token(tokens.access_token)["gid"]


async def test_code_is_single_use(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    code, _ = await _authorize(provider, client, user)
    assert await provider.load_authorization_code(client, code) is not None
    assert await provider.load_authorization_code(client, code) is None


async def test_code_bound_to_client(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    code, _ = await _authorize(provider, _client_info(), user)
    assert await provider.load_authorization_code(_client_info(), code) is None


async def test_version_bump_kills_code_exchange(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    code, _ = await _authorize(provider, client, user)
    user.token_version = (user.token_version or 0) + 1  # "log out everywhere"
    db.flush()
    loaded = await provider.load_authorization_code(client, code)
    with pytest.raises(TokenError):
        await provider.exchange_authorization_code(client, loaded)


async def test_banned_user_rejected_at_exchange(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    code, _ = await _authorize(provider, client, user)
    user.status = "banned"
    db.flush()
    loaded = await provider.load_authorization_code(client, code)
    with pytest.raises(TokenError):
        await provider.exchange_authorization_code(client, loaded)


async def test_revoked_grant_rejected_at_exchange(db, fake_redis):
    """The window between consent and /token is short, but a user who hits
    "disconnect" inside it must not end up with a working connector."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    client = _client_info()
    code, grant_id = await _authorize(provider, client, user)
    grant_store.revoke_grant(grant_id, "user")
    loaded = await provider.load_authorization_code(client, code)
    with pytest.raises(TokenError):
        await provider.exchange_authorization_code(client, loaded)


# --------------------------------------------------------------------------- #
# Token confinement: use:"mcp" never authorizes the normal API
# --------------------------------------------------------------------------- #
async def test_mcp_token_rejected_by_get_current_user(db, fake_redis):
    from fastapi import HTTPException

    provider = PostoryOAuthProvider()
    user = make_user(db)
    tokens = await _grant(provider, _client_info(), user)

    with pytest.raises(HTTPException) as exc:
        # The purpose check fires before request/db are ever touched.
        await get_current_user(None, tokens.access_token, db)
    assert exc.value.status_code == 401


async def test_plain_login_jwt_is_rejected_by_mcp(db):
    """The pasted-login-token path is removed: a login JWT authorizes nothing
    on the MCP surface, because there would be no grant to see or revoke."""
    provider = PostoryOAuthProvider()
    user = make_user(db)
    token = create_access_token(str(user.id), token_version=user.token_version or 0)
    assert await provider.load_access_token(token) is None


async def test_version_bump_kills_access_token(db, fake_redis):
    provider = PostoryOAuthProvider()
    user = make_user(db)
    tokens = await _grant(provider, _client_info(), user)
    user.token_version = (user.token_version or 0) + 1
    db.flush()
    assert await provider.load_access_token(tokens.access_token) is None


# --------------------------------------------------------------------------- #
# Consent payload binding
# --------------------------------------------------------------------------- #
def test_mint_authorization_code_binds_the_approving_user(db):
    txn = {"client_id": "c", "scopes": MCP_SCOPES, "user_id": "attacker-supplied"}
    user_id = uuid.uuid4()
    grant_id = uuid.uuid4()
    payload = mint_authorization_code(txn, user_id, 3, grant_id)
    assert payload["user_id"] == str(user_id)  # caller wins over txn contents
    assert payload["token_version"] == 3
    assert payload["grant_id"] == str(grant_id)
    assert payload["expires_at"] > 0
