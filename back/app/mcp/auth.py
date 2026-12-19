"""JWT auth for the MCP server.

Accepts ONLY tokens the MCP OAuth flow minted — ``use:"mcp"``, with a ``gid``
(grant) and ``cid`` (DCR client) claim. The pasted-login-JWT path is gone: a
30-day login token is the credential to the whole account, and letting one
authorize an agent meant the user could neither see the connection nor revoke
it. A login token now simply fails to verify here.

Deliberately does NOT reuse ``api.deps.get_current_user``: that dependency
refuses every purpose-confined token (``use``), which an MCP token is. The
equivalent checks are re-done here and, for writes, in ``mcp/gates.py``.

What authority comes from where:

- ``is_admin`` and account status come from the freshly loaded User ROW, never
  from JWT claims (claims are informational — see utils/security.py);
- effective scopes are the live GRANT intersected with a ceiling, and the
  ceiling is the client's DCR REGISTRATION unioned with the token's own ``scp``
  claim — never ``scp`` alone. The grant row is the user's own decision and is
  the only thing that widens; the registration is what the app asked for and is
  the cap. So removing a permission stops the very next call AND ticking one
  back on applies on the very next call, in both directions, with no reconnect
  and no wait for the access token to expire. A client with a live refresh
  token is never swept (``oauth_store._cleanup_stale_clients``), so every
  working connection has its registration on hand; when the row IS gone the
  registration reads as ``None`` and the ceiling falls back to ``scp`` alone,
  which is the old behaviour exactly. A token minted before ``postory:data``
  split out of ``postory:read`` has its own ``scp`` read with the old meaning
  first (``scopes.py``);
- a ``token_version`` bump on the user (logout-everywhere, password reset, ban)
  invalidates every grant without touching a grant row, because the grant
  carries the version it was created under;
- the user's "pause AI access" is loaded with the same row and carried to the
  caller as ``access_paused``. It is deliberately NOT a rejection here: a 401
  makes a client re-run OAuth or show the app as disconnected, and a pause keeps
  the connection. The registry wrapper refuses every tool call instead. The
  per-app pause (``mcp_oauth_grants.paused_at`` → ``grant_paused``) is read from
  the same row and works the same way, one app at a time.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Iterator, Optional
from uuid import UUID

import anyio.to_thread
from jwt import ExpiredSignatureError, PyJWTError

from app.api.deps import token_version_matches
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.models.user import BLOCKED_STATUSES, User
from app.mcp import claude_catalog, links, telemetry
from app.mcp.oauth_policy import decode_mcp_token, expired_mcp_claims
from app.mcp.scopes import (
    BASE_SCOPE,
    MCP_SCOPES,
    SCOPE_VOCAB_CLAIM,
    connection_request,
    with_legacy_read,
)

from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token

logger = logging.getLogger(__name__)

#: How stale ``grant.last_used_at`` has to be before a call writes it again. A
#: chatty agent makes many calls a minute; "last used" only needs to be
#: accurate enough for the Settings list, so it is not worth a write per call.
USAGE_TOUCH_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class McpCaller:
    user_id: UUID
    is_admin: bool
    #: The live grant intersected with this call's ceiling (the client's DCR
    #: registration, `scp` as its floor). Empty only for a caller built by hand
    #: in a test.
    scopes: frozenset[str] = field(default_factory=frozenset)
    grant_id: Optional[UUID] = None
    client_id: Optional[str] = None
    #: Epoch seconds of ``grant.last_used_at`` when this call started, so the
    #: registry can decide whether to write it again. None = never used.
    grant_last_used_ts: Optional[float] = None
    #: The user's "pause AI access" was on when this request was verified. The
    #: registry refuses the call with ``access_paused`` before anything else.
    access_paused: bool = False
    #: THIS app was paused on its own (``mcp_oauth_grants.paused_at``). Read from
    #: the same snapshot row, so it takes effect on the next call exactly as fast
    #: as the account-wide pause. Refused with ``app_paused``, right after it.
    grant_paused: bool = False
    #: Which POSTORY account this is, for the ``acting_as`` block every answer
    #: carries (``mcp/identity.py``). Optional because a caller built by hand in
    #: a test has neither, and an absent key is how the block says "unknown".
    email: Optional[str] = None
    plan: Optional[str] = None
    #: Suppress purchase links for ChatGPT or an unavailable registration
    #: (legacy snapshot/token field name; ``links.pricing_link_for``).
    #: False for a caller built by hand in a test: Billing, as before.
    pricing_link: bool = False
    #: The call came by Claude's directory address, ``/mcp/claude``:
    #: the tools Claude's directory bars are refused (``claude_catalog``). False at
    #: ``/mcp``, for an API key and for a hand-built caller.
    claude_host: bool = False
    #: How the call arrived (``mcp`` | ``rest``) and with what credential
    #: (``oauth`` — an AI app's JWT — | ``api_key``, ``mcp/api_key_auth.py``).
    #: A key's kind (``api_key``) and name ride along for provenance.
    transport: str = "mcp"
    credential: str = "oauth"
    key_kind: Optional[str] = None
    key_name: Optional[str] = None
    #: ``users.is_app_reviewer``, from the same fresh row as ``is_admin``: with
    #: it, the networks in preview (``registry.network_available``).
    is_app_reviewer: bool = False
    local_subscriptions: dict = field(default_factory=dict)

    @property
    def created_via(self) -> str:
        """The ``created_via`` a write by this caller records: ``api`` for a
        ``pst_`` key (on ``/api/v1`` or at ``/mcp``, n8n and scripts) and for
        REST, ``mcp`` for an AI app's OAuth grant. Every reader asks
        ``services.posts.provenance.is_agent_write``."""
        if self.credential == "api_key" or self.transport == "rest":
            return "api"
        return "mcp"


def _registered_scopes(client_data) -> Optional[list[str]]:
    """What the DCR client registered for, or ``None`` when the row is gone.

    Read exactly the way ``services/mcp_grants._client_facts`` reads the same
    blob — RFC 7591's space-delimited string, ``.split()`` on any whitespace so
    a client that used tabs is still understood, and run through
    ``connection_request`` so a registration made before a row existed still
    carries it. ``None`` is not "registered for nothing": the client row is
    swept independently of the grant, and the caller falls back to the token's
    own ceiling when it is missing.
    """
    data = client_data if isinstance(client_data, dict) else {}
    scope = data.get("scope")
    return connection_request(str(scope).split()) if scope else None


def _load_caller_snapshot(user_id: UUID, grant_id: UUID) -> Optional[dict]:
    """One indexed round-trip: the grant row joined to its user and its DCR
    client. Runs per request, so it stays ONE query.

    Returns ``None`` when the grant does not exist (which, given the CASCADE
    FK, also covers a user that does not exist). The client join is OUTER: a
    swept client row is normal and must not hide the grant. Every other
    rejection is left to the caller so each one stays visible at the call site.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        row = (
            db.query(
                User.token_version,
                User.status,
                User.is_admin,
                McpOAuthGrant.user_id,
                McpOAuthGrant.client_id,
                McpOAuthGrant.scopes,
                McpOAuthGrant.token_version,
                McpOAuthGrant.revoked_at,
                McpOAuthGrant.last_used_at,
                User.mcp_access_paused_at,
                McpOAuthGrant.paused_at,
                # APPENDED, never inserted: the row is unpacked POSITIONALLY
                # below, so a column added in the middle silently swaps
                # `access_paused` and `grant_paused` — which decides which
                # pause a refusal names. These two are `acting_as`
                # (`mcp/identity.py`), free on a join we already make.
                User.email,
                User.plan,
                # Also appended. The DCR registration blob, for the scope
                # ceiling below. LEFT join: clients are swept independently of
                # grants, so a missing row is normal and reads as "unknown".
                McpOAuthClient.client_data,
                # Appended too: the preview networks' gate (`is_app_reviewer`).
                User.is_app_reviewer,
                User.agent_preferences,
            )
            .select_from(McpOAuthGrant)
            .join(User, User.id == McpOAuthGrant.user_id)
            .outerjoin(
                McpOAuthClient,
                McpOAuthClient.client_id == McpOAuthGrant.client_id,
            )
            .filter(McpOAuthGrant.id == grant_id)
            .first()
        )
        if row is None:
            return None
        return {
            "token_version": row[0],
            "status": row[1],
            "is_admin": row[2],
            "grant_user_id": row[3],
            "grant_client_id": row[4],
            "grant_scopes": list(row[5] or []),
            "grant_token_version": row[6],
            "grant_revoked_at": row[7],
            "grant_last_used_at": row[8],
            "access_paused": row[9] is not None,
            "grant_paused": row[10] is not None,
            "email": row[11],
            "plan": row[12],
            "client_registered_scopes": _registered_scopes(row[13]),
            # Which page a credit refusal links, from the same blob (`links`).
            "pricing_link": links.pricing_link_for(row[13]),
            "is_app_reviewer": bool(row[14]),
            "local_subscriptions": (row[15] or {}).get("local_subscriptions") or {},
        }
    finally:
        db.close()


def touch_grant_usage(grant_id: UUID, client_id: Optional[str], tool: str) -> None:
    """Record "this grant used this tool just now". Best effort, throttled by
    the caller — never fails the call it is describing."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).update(
            {
                McpOAuthGrant.last_used_at: now,
                McpOAuthGrant.last_used_tool: tool[:64],
            },
            synchronize_session=False,
        )
        if client_id:
            db.query(McpOAuthClient).filter(
                McpOAuthClient.client_id == client_id
            ).update({McpOAuthClient.last_used_at: now}, synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
        logger.error(
            "Failed to record MCP grant usage",
            exc_info=True,
            extra={"failure_kind": "mcp_grant_usage_touch"},
        )
    finally:
        db.close()


def usage_is_stale(last_used_ts: Optional[float]) -> bool:
    """Whether ``last_used_at`` is old enough to be worth rewriting."""
    if last_used_ts is None:
        return True
    age = datetime.now(timezone.utc).timestamp() - last_used_ts
    return age >= USAGE_TOUCH_INTERVAL.total_seconds()


def _as_epoch(value: Optional[datetime]) -> Optional[float]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


@dataclass(frozen=True)
class _Rejected:
    """Why a token failed — for ``telemetry.auth_rejected`` only, never the client."""

    reason: str
    payload: Optional[dict] = None


def _ids(payload: Optional[dict]) -> dict:
    """user/grant/client ids from a SIGNATURE-VERIFIED payload, where parseable."""
    out: dict = {}
    for key, claim in (("user_id", "sub"), ("grant_id", "gid")):
        try:
            out[key] = UUID(str((payload or {}).get(claim) or ""))
        except (TypeError, ValueError):
            pass
    cid = (payload or {}).get("cid")
    out["client_id"] = cid if isinstance(cid, str) else None
    return out


async def verify_postory_token(token: str) -> AccessToken | None:
    """Verify an MCP access token against the user row AND its grant row.

    Every rejection returns ``None`` — the SDK turns that into one uniform 401,
    so this is deliberately not an oracle for *which* check failed. The reason
    goes to product analytics only (``mcp_auth_rejected``, throttled per grant+reason).
    """
    verdict = await _verify(token)
    if isinstance(verdict, _Rejected):
        # The SDK's /revoke handler tries every presented token as an access
        # token first, so an ordinary refresh-token revoke "fails" here. Not a
        # rejection worth recording.
        from app.mcp.revocation import is_revocation_request

        if not is_revocation_request():
            telemetry.auth_rejected(reason=verdict.reason, **_ids(verdict.payload))
        return None
    return verdict


async def _verify(token: str) -> AccessToken | _Rejected:
    try:
        payload = decode_mcp_token(token)
    except ExpiredSignatureError:
        return _Rejected("expired", expired_mcp_claims(token))
    except PyJWTError:
        return _Rejected("bad_token")

    # Only tokens minted by our own OAuth flow. A login JWT has no `use`.
    if payload.get("use") != "mcp":
        return _Rejected("not_mcp_token", payload)

    client_id = payload.get("cid")
    if not client_id or not isinstance(client_id, str):
        return _Rejected("missing_claims", payload)
    try:
        user_id = UUID(payload.get("sub") or "")
        grant_id = UUID(payload.get("gid") or "")
    except (TypeError, ValueError):
        return _Rejected("missing_claims", payload)

    snapshot = await anyio.to_thread.run_sync(
        _load_caller_snapshot, user_id, grant_id
    )
    if snapshot is None:
        return _Rejected("grant_not_found", payload)

    row = SimpleNamespace(token_version=snapshot["token_version"])
    if not token_version_matches(payload, row):
        return _Rejected("token_version_mismatch", payload)
    if snapshot["status"] in BLOCKED_STATUSES:
        return _Rejected("user_blocked", payload)
    # The grant has to belong to the subject, to the presenting client, still be
    # live, and still be current with the user's token_version — that last one
    # is how a logout-everywhere / ban / password reset kills every connector
    # without writing to a single grant row.
    if snapshot["grant_user_id"] != user_id:
        return _Rejected("grant_user_mismatch", payload)
    if snapshot["grant_client_id"] != client_id:
        return _Rejected("grant_client_mismatch", payload)
    if snapshot["grant_revoked_at"] is not None:
        return _Rejected("grant_revoked", payload)
    if (snapshot["grant_token_version"] or 0) != (snapshot["token_version"] or 0):
        return _Rejected("grant_version_stale", payload)

    token_scopes = payload.get("scp")
    if not isinstance(token_scopes, str) or BASE_SCOPE not in token_scopes.split():
        return _Rejected("missing_base_scope", payload)
    ceiling = token_scopes.split()
    if payload.get(SCOPE_VOCAB_CLAIM) is None:
        # Minted before `postory:data` split out of `postory:read`, when read
        # still covered the archive. The data migration gave the grant the
        # scope; this keeps the token's `scp` in step with what it was issued
        # for. A token minted since carries the claim and is read as written.
        ceiling = with_legacy_read(ceiling)
    registered = snapshot["client_registered_scopes"]
    if registered:
        # The ceiling is the app's REGISTRATION, with `scp` only as a floor.
        # `scp` is a snapshot of the grant at mint time, so using it as the
        # ceiling meant a permission the user ticked in Settings could not
        # reach the app until its access token expired (up to
        # `oauth_store.ACCESS_TOKEN_TTL`) — while removing one bit instantly.
        # The grant row below is the user's own decision and the only thing
        # that widens; the registration caps it at what the app actually asked
        # for, so this can never hand an app authority it never requested.
        # `None` (client row swept, which never happens while a refresh token
        # is live — `oauth_store._cleanup_stale_clients`) keeps `scp` alone.
        ceiling = list(set(ceiling) | set(registered))
    # Only the current vocabulary: a scope no tool is behind any more (a row
    # stored before a product left the catalog) is dropped, never a refusal.
    scopes = sorted(set(ceiling) & set(snapshot["grant_scopes"]) & set(MCP_SCOPES))
    return AccessToken(
        token=token,
        # The DCR client, NOT the user id. This is what makes the SDK's
        # RFC 7009 RevocationHandler work: it only calls revoke_token when
        # token.client_id == the authenticated client's id.
        client_id=client_id,
        scopes=scopes,
        expires_at=payload.get("exp"),
        claims={
            "user_id": str(user_id),
            "is_admin": bool(snapshot["is_admin"]),
            "grant_id": str(grant_id),
            "client_id": client_id,
            "scopes": scopes,
            "grant_last_used_ts": _as_epoch(snapshot["grant_last_used_at"]),
            # Not a rejection — see the module docstring. Refused per tool call.
            "access_paused": bool(snapshot["access_paused"]),
            # Same, for this one app. Also not a rejection: pausing an app must
            # not make the client think it was disconnected.
            "grant_paused": bool(snapshot["grant_paused"]),
            # `acting_as`. Assembled per request FROM THE DB SNAPSHOT, not from
            # the signed JWT — the opposite reading is the natural one, and it
            # would put the user's email inside a bearer token.
            "email": snapshot["email"],
            "plan": snapshot["plan"],
            # The buy link's page, from the registration — never the user agent.
            "pricing_link": bool(snapshot["pricing_link"]),
            # The preview networks, with `is_admin` (`registry.network_available`).
            "is_app_reviewer": bool(snapshot.get("is_app_reviewer")),
            "local_subscriptions": snapshot.get("local_subscriptions") or {},
        },
    )


class PostoryJWTVerifier(TokenVerifier):
    """Verify a Postory MCP JWT and re-check the user + grant against the DB."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return await verify_postory_token(token)


#: The principal of a call that arrives with no FastMCP context — set only by
#: ``guard.invoke`` (the ``/api/v1`` adapter's entry) for the length of one
#: call. Unset on every MCP request, so the MCP path reads the access token
#: exactly as before.
_CALLER: ContextVar[Optional[McpCaller]] = ContextVar("mcp_caller_override", default=None)


@contextmanager
def acting_as_caller(caller: McpCaller) -> Iterator[None]:
    """Make ``caller`` what :func:`resolve_caller` answers inside the block."""
    token = _CALLER.set(caller)
    try:
        yield
    finally:
        _CALLER.reset(token)


def resolve_caller() -> McpCaller:
    """The authenticated caller for the current tool call: the override a
    non-MCP transport set (:func:`acting_as_caller`), else FastMCP's token."""
    override = _CALLER.get()
    if override is not None:
        return override
    access = get_access_token()
    claims = access.claims or {}
    grant_id = claims.get("grant_id")
    return McpCaller(
        user_id=UUID(claims["user_id"]),
        is_admin=bool(claims.get("is_admin")),
        scopes=frozenset(claims.get("scopes") or ()),
        grant_id=UUID(grant_id) if grant_id else None,
        client_id=claims.get("client_id"),
        grant_last_used_ts=claims.get("grant_last_used_ts"),
        access_paused=bool(claims.get("access_paused")),
        grant_paused=bool(claims.get("grant_paused")),
        # `.get()`: a hand-built test caller carries neither, and the block
        # degrades to an omitted key rather than raising.
        email=claims.get("email"),
        plan=claims.get("plan"),
        pricing_link=bool(claims.get("pricing_link")),
        # Claude's directory address (``/mcp/claude``), read per request: never the token.
        claude_host=claude_catalog.directory_request(),
        is_app_reviewer=bool(claims.get("is_app_reviewer")),
        local_subscriptions=claims.get("local_subscriptions") or {},
        # Set only for a `pst_` key at /mcp (`mcp/api_key_auth.verify_api_key`).
        credential=claims.get("credential") or "oauth",
        key_kind=claims.get("key_kind"),
        key_name=claims.get("key_name"),
    )


# There is no `resolve_target_user_id`: no MCP call can name another user, so
# every tool's scope is `caller.user_id` and nothing else. `tests/unit/mcp/test_tool_manifest.py`
# holds the other half — no tool may carry a `target_user*` parameter.
