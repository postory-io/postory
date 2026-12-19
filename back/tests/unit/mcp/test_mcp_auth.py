"""MCP auth: what ``verify_token`` accepts, and what the grant row decides.

``verify_token`` opens its own ``SessionLocal`` — the ``db`` fixture binds it to
the test transaction, so factory rows are visible without commits.

The invariants under test, in the order they matter:

1. **Only tokens the MCP OAuth flow minted.** A 30-day login JWT is the
   credential to the whole account; it used to authorize MCP calls, which meant
   a connection the user could neither see nor revoke. It is now rejected.
2. **The grant row is the authority.** Revoked, belonging to someone else,
   issued to another client, or left behind by a ``token_version`` bump — each
   one kills the call even though the JWT itself is perfectly valid.
3. **Scopes are the live grant intersected with a ceiling, and the ceiling is
   the client's DCR REGISTRATION** (``scp`` only as its floor, and as the
   fallback when the client row has been swept). Both directions apply on the
   very next call: a permission unticked in Settings stops working at once, and
   one ticked back on works at once too — it used to wait for the access token
   to expire, which left us unable to publish from
   claude.ai at all. The registration is a cap, never a source: nothing here
   widens past what the grant row holds.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from app.mcp.oauth_policy import mcp_issuer, mcp_resource
from app.mcp.auth import McpCaller, PostoryJWTVerifier, usage_is_stale
from app.mcp.scopes import SCOPE_VOCAB_CLAIM, SCOPE_VOCAB_VERSION
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.utils.security import create_access_token
from tests.factories import make_user

pytestmark = pytest.mark.db


def _make_grant(db, user, *, client_id=None, scopes=("postory:read",), **overrides):
    grant = McpOAuthGrant(
        id=uuid.uuid4(),
        user_id=overrides.pop("user_id", user.id),
        client_id=client_id or f"client-{uuid.uuid4().hex[:8]}",
        scopes=list(scopes),
        token_version=overrides.pop("token_version", user.token_version or 0),
        **overrides,
    )
    db.add(grant)
    db.flush()
    return grant


def _register_client(db, client_id, scope):
    """The DCR row for ``client_id``, registered for ``scope``.

    ``_make_grant`` deliberately leaves this out — clients are swept
    independently of grants, and the no-row case is the fallback path. A test
    that cares about the registration ceiling adds it.
    """
    db.add(
        McpOAuthClient(
            client_id=client_id,
            client_data={"client_id": client_id, "scope": scope},
        )
    )
    db.flush()


def _mcp_token(user, grant, *, extra=None, **overrides) -> str:
    # `scv` marks a token minted since `postory:data` split out of read — what
    # the provider mints today. Pass `extra={"scv": None}` for a pre-split one.
    claims = {"cid": grant.client_id, "gid": str(grant.id), "scp": "postory:read",
              "aud": mcp_resource(), "iss": mcp_issuer(),
              SCOPE_VOCAB_CLAIM: SCOPE_VOCAB_VERSION}
    claims.update(extra or {})
    # PyJWT refuses to sign a non-string `iss`: `extra={"iss": None}` means a
    # legacy token minted with no issuer at all.
    if claims.get("iss", "") is None:
        del claims["iss"]
    kwargs = {
        "is_admin": user.is_admin,
        "status": user.status,
        "token_version": user.token_version or 0,
        "purpose": "mcp",
        "extra": claims,
    }
    kwargs.update(overrides)
    return create_access_token(str(user.id), **kwargs)


async def _verify(token):
    return await PostoryJWTVerifier().verify_token(token)


# --------------------------------------------------------------------------- #
# Accepted
# --------------------------------------------------------------------------- #
async def test_valid_mcp_token_resolves_user_and_grant(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    access = await _verify(_mcp_token(user, grant))
    assert access is not None
    assert access.claims["user_id"] == str(user.id)
    assert access.claims["is_admin"] is False
    assert access.claims["grant_id"] == str(grant.id)
    assert access.claims["client_id"] == grant.client_id
    # client_id is the DCR CLIENT, not the user — that is what makes the SDK's
    # RFC 7009 revocation handler route to revoke_token at all.
    assert access.client_id == grant.client_id


async def test_effective_scopes_intersect_token_and_grant(db):
    """Neither the signed token ceiling nor the grant can widen the other."""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=["postory:read", "postory:drafts"])
    access = await _verify(
        _mcp_token(user, grant, extra={"scp": "postory:read postory:publish"})
    )
    assert access is not None
    assert set(access.scopes) == {"postory:read"}
    assert set(access.claims["scopes"]) == {"postory:read"}


async def test_a_retired_scope_on_the_grant_and_token_is_dropped_not_refused(db):
    """A grant stored before a scope left the catalog still connects: the scope string no
    tool is behind is dropped from the effective set, the rest keep working."""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=[
        "postory:read", "postory:drafts", "postory:legacy",
    ])
    access = await _verify(_mcp_token(user, grant, extra={
        "scp": "postory:read postory:drafts postory:legacy",
    }))
    assert access is not None
    assert set(access.scopes) == {"postory:read", "postory:drafts"}


async def test_a_ticked_permission_reaches_an_already_minted_token(db):
    """THE 2026-09-20 INCIDENT, second half. The ceiling used to be the token's
    own ``scp`` snapshot, so a permission ticked in Settings could not reach the
    app until its access token expired (up to 24h) while REMOVING one bit on the
    next call. The ceiling is now the client's registration, so both directions
    are the next call.

    The registration here is ``postory:read`` alone — exactly what claude.ai
    registered that day — and ``connection_request`` is what turns it into the
    whole vocabulary.
    """
    user = make_user(db)
    grant = _make_grant(db, user, scopes=[
        "postory:read", "postory:drafts", "postory:publish", "postory:data",
    ])
    _register_client(db, grant.client_id, "postory:read")

    # A token minted BEFORE publish was ticked: its `scp` does not carry it.
    access = await _verify(
        _mcp_token(user, grant, extra={"scp": "postory:read postory:drafts"})
    )
    assert access is not None
    assert "postory:publish" in access.scopes
    assert "postory:data" in access.scopes


async def test_the_registration_caps_what_the_grant_can_reach(db):
    """The registration WIDENS the ceiling; it never widens past the grant. A
    scope the user did not tick is absent however the app registered."""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=["postory:read", "postory:drafts"])
    _register_client(db, grant.client_id, " ".join([
        "postory:read", "postory:drafts", "postory:publish",
        "postory:data", "postory:import",
    ]))

    access = await _verify(_mcp_token(user, grant))
    assert access is not None
    assert set(access.scopes) == {"postory:read", "postory:drafts"}


async def test_a_swept_client_row_falls_back_to_the_token_ceiling(db):
    """No registration to read — the old behaviour exactly, `scp` alone. A
    client with a live refresh token is never swept
    (`oauth_store._cleanup_stale_clients`), so this is the tail case."""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=["postory:read", "postory:publish"])

    access = await _verify(_mcp_token(user, grant))
    assert access is not None
    assert set(access.scopes) == {"postory:read"}


@pytest.mark.parametrize(
    ("redirect_uris", "expected"),
    [
        (["https://chatgpt.com/connector/oauth/Mru4MnurP_wq"], True),
        (["https://claude.ai/api/mcp/auth_callback"], False),
        (None, True),  # the client row was swept: an app we cannot name
    ],
)
async def test_the_registration_decides_the_buy_link(db, redirect_uris, expected):
    """A ChatGPT connection's credit refusals link the
    public pricing page, every other app keeps Billing. Read from the DCR row
    the verifier already joins — never from the user agent."""
    user = make_user(db)
    grant = _make_grant(db, user)
    if redirect_uris is not None:
        db.add(
            McpOAuthClient(
                client_id=grant.client_id,
                client_data={"client_id": grant.client_id, "redirect_uris": redirect_uris},
            )
        )
        db.flush()

    access = await _verify(_mcp_token(user, grant))
    assert access is not None
    assert access.claims["pricing_link"] is expected


async def test_a_pre_split_token_keeps_the_archive_its_read_scope_covered(db):
    """Tokens minted before `postory:data` existed carry `scp: postory:read`
    and no `scv`. The data migration gave their grant `postory:data`; the
    verifier reads the old ceiling the old way so they do not lose the archive
    mid-session — and never gain drafts or publish from THAT. (This grant's
    client row is absent, so the registration adds nothing either.)"""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=[
        "postory:read", "postory:drafts", "postory:publish", "postory:data",
    ])
    access = await _verify(_mcp_token(user, grant, extra={"scv": None}))
    assert access is not None
    assert set(access.scopes) == {"postory:read", "postory:data"}


async def test_a_current_token_without_data_is_never_widened_to_it(db):
    """The legacy widening is for pre-split tokens only: a token minted today
    without `postory:data` was narrowed on purpose (unticked at consent). With
    no client row there is no registration to widen the ceiling either, so this
    token reaches nothing but read."""
    user = make_user(db)
    grant = _make_grant(db, user, scopes=["postory:read", "postory:data"])
    access = await _verify(_mcp_token(user, grant))
    assert access is not None
    assert set(access.scopes) == {"postory:read"}


async def test_forged_admin_claim_is_ignored(db):
    """is_admin comes from the DB row, never the JWT claim."""
    user = make_user(db, is_admin=False)
    grant = _make_grant(db, user)
    access = await _verify(_mcp_token(user, grant, is_admin=True))
    assert access is not None
    assert access.claims["is_admin"] is False


# --------------------------------------------------------------------------- #
# Rejected: the token itself
# --------------------------------------------------------------------------- #
async def test_garbage_token_rejected(db):
    assert await _verify("not-a-jwt") is None


async def test_plain_login_jwt_is_rejected(db):
    """The pasted-login-token path is gone — a login JWT has no `use:"mcp"`."""
    user = make_user(db)
    _make_grant(db, user)
    login_token = create_access_token(
        str(user.id), token_version=user.token_version or 0
    )
    assert await _verify(login_token) is None


async def test_mcp_token_without_grant_claims_rejected(db):
    user = make_user(db)
    bare = create_access_token(
        str(user.id), token_version=user.token_version or 0, purpose="mcp"
    )
    assert await _verify(bare) is None


async def test_unknown_grant_rejected(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    ghost = _mcp_token(user, grant, extra={"gid": str(uuid.uuid4())})
    assert await _verify(ghost) is None


async def test_unknown_user_rejected(db):
    ghost = create_access_token(
        str(uuid.uuid4()),
        purpose="mcp",
        extra={"cid": "c", "gid": str(uuid.uuid4())},
    )
    assert await _verify(ghost) is None


async def test_stale_token_version_rejected(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    token = _mcp_token(user, grant)
    user.token_version = (user.token_version or 0) + 1  # "log out everywhere"
    db.flush()
    assert await _verify(token) is None


@pytest.mark.parametrize("status", ["banned", "suspended"])
async def test_blocked_status_rejected(db, status):
    user = make_user(db, status=status)
    grant = _make_grant(db, user)
    assert await _verify(_mcp_token(user, grant)) is None


# --------------------------------------------------------------------------- #
# Rejected: the grant row
# --------------------------------------------------------------------------- #
async def test_revoked_grant_rejected(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    token = _mcp_token(user, grant)
    assert await _verify(token) is not None
    grant.revoked_at = datetime.now(timezone.utc)
    grant.revoked_reason = "user"
    db.flush()
    assert await _verify(token) is None


async def test_grant_of_another_user_rejected(db):
    """A token whose `sub` is not the grant's owner buys nothing."""
    user, other = make_user(db), make_user(db)
    grant = _make_grant(db, other)
    token = _mcp_token(user, grant)
    assert await _verify(token) is None


async def test_grant_of_another_client_rejected(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    token = _mcp_token(user, grant, extra={"cid": "some-other-client"})
    assert await _verify(token) is None


async def test_grant_left_behind_by_a_version_bump_rejected(db):
    """A grant carries the token_version it was consented under, so a bump
    kills every grant without writing to a single grant row."""
    user = make_user(db)
    grant = _make_grant(db, user, token_version=(user.token_version or 0) - 1)
    token = _mcp_token(user, grant)
    assert await _verify(token) is None


# --------------------------------------------------------------------------- #
# last_used throttle
# --------------------------------------------------------------------------- #
def test_usage_is_stale_only_past_the_interval():
    now = datetime.now(timezone.utc).timestamp()
    assert usage_is_stale(None) is True
    assert usage_is_stale(now) is False
    assert usage_is_stale(now - 301) is True


# --------------------------------------------------------------------------- #
# Whose data a call reads — there is no answer but "the caller's"
# --------------------------------------------------------------------------- #
def test_there_is_no_way_to_name_another_user(db):
    """``resolve_target_user_id`` and the admin cross-user override do not exist:
    support reads a user's archive in the admin panel.

    Asserted on the module. The other half — that no tool carries a
    ``target_user*`` parameter either — is ``test_tool_manifest.py``; the
    scoping itself is ``test_scope_is_x_only.py``.
    """
    import app.mcp.auth as auth_mod

    assert not hasattr(auth_mod, "resolve_target_user_id")
    # An admin is an admin of Postory, not of an MCP call: the flag rides along
    # for the audit trail and authorises nothing here.
    caller = McpCaller(user_id=make_user(db, is_admin=True).id, is_admin=True)
    assert caller.scopes == frozenset()
