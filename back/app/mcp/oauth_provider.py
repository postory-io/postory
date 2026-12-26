"""OAuth 2.1 authorization server for the MCP mount.

The SDK (mcp 1.29 via fastmcp ``OAuthProvider``) owns the endpoints — DCR
``/register``, ``/authorize``, ``/token``, ``/revoke`` — plus PKCE,
redirect_uri and client validation. This class is only storage + policy:

- ``authorize()`` parks the request in Redis and sends the browser to the
  frontend consent page; the consent API (``api/routes/mcp_oauth.py``) creates
  the GRANT and mints the code after the logged-in user approves.
- Access tokens are Postory-signed JWTs with ``use:"mcp"`` and a 24h expiry —
  accepted by the MCP verifier, rejected by ``get_current_user``, so a
  connector token can never call the normal API. They carry ``cid`` (the DCR
  client), ``gid`` (the grant) and ``jti``.
- **The GRANT decides what a token may do.** Every mint reads the live grant
  row, so a permission the user ticks in Postory reaches the app on its next
  refresh with no re-consent, and one they untick stops the very next call
  (``auth`` intersects as well). A client that asks for LESS than the user
  granted — ChatGPT's authorize request carries no ``postory:publish`` — can no
  longer lock the connection out of it: the client controls the request, the
  user controls the grant, and the grant is the user's explicit in-product
  decision. The response's ``scope`` reports what was really granted, which is
  what RFC 6749 §5.1 asks of an AS that grants a different scope.
- Codes, refresh tokens and grants carry the user's ``token_version`` from
  consent time; a mismatch (logout-everywhere, password reset, ban) kills the
  grant at exchange/refresh instead of silently re-minting with the new
  version.

Revocation (RFC 7009) IS enabled. It could not be before: the SDK's
``RevocationHandler`` only calls ``revoke_token`` when
``token.client_id == client.client_id``, and our stateless access-token JWT had
the USER id there. Now the JWT carries ``cid`` and the verifier puts the DCR
client id in ``AccessToken.client_id``, which makes the SDK's own handler
correct with no SDK changes — and a revoke kills the whole grant, not just the
one token that was presented.

Refresh rotation is atomic and reuse is fatal: see ``load_refresh_token`` and
``oauth_store.consume_refresh_token``.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from uuid import UUID

import anyio.to_thread
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from fastmcp.server.auth import AccessToken, OAuthProvider

from app.config import settings
from app.mcp import grant_store, oauth_store, telemetry_lifecycle as lifecycle
from app.mcp.auth import _load_caller_snapshot, verify_postory_token
from app.mcp.api_key_auth import verify_api_key
from app.mcp.grant_verdict import grant_revoked as _grant_revoked, grant_unusable as _grant_unusable
from app.mcp.observe import OBSERVED_OAUTH_PATHS, OAuthEndpointObserver
from app.mcp.oauth_policy import (
    TokenResourceGuard, code_rejection, directory_resources, mcp_issuer, mcp_resource, safe_callback, safe_client,
    valid_resource,
)
from app.mcp.revocation import is_revocation_request, record_spent_refresh
from app.mcp.scopes import (  # noqa: F401 — MCP_SCOPES / BASE_SCOPE re-exported
    BASE_SCOPE,
    MCP_SCOPES,
    SCOPE_VOCAB_CLAIM,
    SCOPE_VOCAB_VERSION,
    canonical,
    connection_request,
)
from app.schemas.storable_text import unstorable_path
from app.utils.security import create_access_token

logger = logging.getLogger(__name__)

#: ``MCP_SCOPES`` (re-exported from ``mcp/scopes.py``) is what a DCR client may
#: register for. The SDK narrows scopes at REGISTRATION, not at consent, so the
#: list is permissive (``valid_scopes == default_scopes``) and the consent
#: checkboxes (``routes/mcp_oauth``) are the only place a grant is narrowed.
#: ``BASE_SCOPE`` is a prerequisite: ``register_client`` and ``authorize``
#: refuse without it, and ``authorize`` adds the always-on drafts scope and
#: read's legacy archive meaning (``scopes.connection_request``), so a granted
#: set is always a SUBSET of ``txn["scopes"]``.


class PostoryAuthorizationCode(AuthorizationCode):
    token_version: int = 0
    #: The grant the consent page created. Carried through the code so the
    #: exchange can bind the access token to it.
    grant_id: str = ""


class PostoryRefreshToken(RefreshToken):
    token_version: int = 0
    grant_id: str = ""


def _refused_callbacks(client) -> str:
    """``scheme://host`` of each callback ``safe_callback`` turns away."""
    out = []
    for uri in client.redirect_uris or ():
        if not safe_callback(str(uri)):
            out.append(f"{getattr(uri, 'scheme', '')}://{getattr(uri, 'host', '') or ''}"[:80])
    return ", ".join(out[:5]) or "none sent"


class PostoryOAuthProvider(OAuthProvider):
    def __init__(self) -> None:
        super().__init__(
            base_url=mcp_issuer(),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=list(MCP_SCOPES),
                default_scopes=list(MCP_SCOPES),
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=[BASE_SCOPE],
        )

    def get_routes(self, mcp_path=None):
        from mcp.server.auth.routes import cors_middleware
        from app.mcp.revoke_handler import PostoryRevocationHandler

        routes = super().get_routes(mcp_path)
        for route in routes:
            if route.path == "/revoke":
                route.app = cors_middleware(
                    PostoryRevocationHandler(self).handle, ["POST", "OPTIONS"]
                )
            if route.path == "/token":
                route.app = TokenResourceGuard(route.app)
            if route.path in OBSERVED_OAUTH_PATHS:  # outermost: sees the guard's errors too
                route.app = OAuthEndpointObserver(route.app, route.path.strip("/"))
        return routes

    # ------------------------------------------------------------------ #
    # Clients (RFC 7591 DCR)
    # ------------------------------------------------------------------ #
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        data = await anyio.to_thread.run_sync(oauth_store.get_client_data, client_id)
        if data is None:
            return None
        client = OAuthClientInformationFull.model_validate(data)
        # SDK error paths redirect before authorize(); unsafe legacy clients
        # must be absent here, including malformed authorization requests.
        if not safe_client(client):
            return None
        # The SDK checks an authorize request's `scope` against THIS string.
        # A registration made before `postory:data` split out of
        # `postory:read` (or before drafts became always-on) must still be able
        # to ask for what read now needs alongside it; consent shows the user
        # every one of them before anything is granted.
        if client.scope:
            client.scope = " ".join(connection_request(client.scope.split()))
        return client

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not safe_client(client_info):
            # Scheme and host only (a callback can carry per-install tokens): what an app we turn away sent is
            # the one thing that tells us which to support (was found in another server's bug report).
            logger.info("mcp register refused: callback %s", _refused_callbacks(client_info))
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="Unsafe callback URL: each redirect_uri must be https, or http on localhost or 127.0.0.1",
            )
        # /register is unauthenticated — cap what may reach the table.
        if (
            client_info.client_name
            and len(client_info.client_name) > oauth_store.MAX_CLIENT_NAME_LEN
        ):
            raise RegistrationError(
                error="invalid_client_metadata", error_description="client_name too long"
            )
        if (
            client_info.redirect_uris
            and len(client_info.redirect_uris) > oauth_store.MAX_REDIRECT_URIS
        ):
            raise RegistrationError(
                error="invalid_client_metadata", error_description="too many redirect_uris"
            )
        # `postory:read` is a prerequisite, not an option. The registration
        # handler already applied `default_scopes` to a client that sent no
        # `scope`, so what is here is the effective set.
        if BASE_SCOPE not in (client_info.scope or "").split():
            raise RegistrationError(
                error="invalid_client_metadata",
                error_description=f"scope must include {BASE_SCOPE}",
            )
        data = client_info.model_dump(mode="json", exclude_none=True)
        # Text Postgres cannot store (a NUL, a lone surrogate) would fail the
        # write as a 500; the field is named only when it
        # is one of the metadata's own.
        unstorable = unstorable_path(data)
        if unstorable is not None:
            field = unstorable[0] if unstorable[0] in type(client_info).model_fields else "client metadata"
            raise RegistrationError(
                error="invalid_client_metadata",
                error_description=f"{field} has a character that can't be saved",
            )
        if len(json.dumps(data)) > oauth_store.MAX_CLIENT_DATA_BYTES:
            raise RegistrationError(
                error="invalid_client_metadata", error_description="client metadata too large"
            )
        await anyio.to_thread.run_sync(
            oauth_store.save_client, client_info.client_id, data
        )
        lifecycle.client_registered(client_info)

    # ------------------------------------------------------------------ #
    # Authorization: park the request, send the browser to consent
    # ------------------------------------------------------------------ #
    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if not safe_client(client) or not safe_callback(str(params.redirect_uri)):
            raise AuthorizeError(error="invalid_request", error_description="Unsafe callback URL")
        if not valid_resource(params.resource):
            raise AuthorizeError(error="invalid_request", error_description="Unsupported MCP resource")
        # default_scopes are applied at registration only; an authorize
        # request omitting `scope` arrives as None but AuthorizationCode
        # requires a list — fall back to the client's registered scopes.
        scopes = connection_request(
            params.scopes
            or (client.scope.split() if client.scope else list(MCP_SCOPES))
        )
        # Consent can only NARROW this set, so a request without the base scope
        # could never produce a usable grant. Refuse it here, where the client
        # still gets a protocol error it can act on.
        if BASE_SCOPE not in scopes:
            raise AuthorizeError(
                error="invalid_scope",
                error_description=f"scope must include {BASE_SCOPE}",
            )
        txn = {
            "client_id": client.client_id,
            "client_name": client.client_name,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "state": params.state,
            "code_challenge": params.code_challenge,
            "scopes": scopes,
            "resource": mcp_resource(),
            # Asked for the directory address: the consent page says only what that catalog does.
            "listing": params.resource in directory_resources(),
        }
        txn_id = await anyio.to_thread.run_sync(oauth_store.create_txn, txn)
        lifecycle.authorize_started(client, scopes)
        return f"{settings.frontend_url}/ai-apps/connect?txn={txn_id}"

    # ------------------------------------------------------------------ #
    # Code exchange
    # ------------------------------------------------------------------ #
    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> PostoryAuthorizationCode | None:
        payload = await anyio.to_thread.run_sync(
            oauth_store.consume_code, authorization_code
        )
        reason = code_rejection(payload, client.client_id)
        if reason is not None:
            lifecycle.token_exchange_failed(grant_type="authorization_code", reason=reason,
                                            client_id=client.client_id, client_name=client.client_name)
            return None
        return PostoryAuthorizationCode(
            code=authorization_code,
            scopes=payload["scopes"],
            expires_at=payload["expires_at"],
            client_id=payload["client_id"],
            code_challenge=payload["code_challenge"],
            redirect_uri=payload["redirect_uri"],
            redirect_uri_provided_explicitly=payload["redirect_uri_provided_explicitly"],
            resource=payload.get("resource"),
            subject=payload["user_id"],
            token_version=payload["token_version"],
            grant_id=payload.get("grant_id") or "",
        )

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: PostoryAuthorizationCode,
    ) -> OAuthToken:
        user_id = UUID(authorization_code.subject or "")
        grant_id = _parse_grant_id(authorization_code.grant_id)
        if grant_id is None:
            raise _grant_revoked("authorization_code", "grant_id_missing", client)
        snapshot = await anyio.to_thread.run_sync(
            _load_caller_snapshot, user_id, grant_id
        )
        reason = _grant_unusable(snapshot, authorization_code.token_version, user_id, client.client_id)
        if reason is None and not valid_resource(authorization_code.resource):
            reason = "invalid_resource"
        if reason is not None:
            raise _grant_revoked("authorization_code", reason, client)
        # The code's own scope list is not consulted: consent created the grant
        # from it moments ago, and the grant is the authority from here on.
        return await self._mint_tokens(user_id, client, grant_id, snapshot)

    # ------------------------------------------------------------------ #
    # Refresh (rotated on every use, reuse is fatal)
    # ------------------------------------------------------------------ #
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> PostoryRefreshToken | None:
        """Load a live refresh token — and detect a SEQUENTIAL replay here.

        The SDK's token handler calls this first and answers ``invalid_grant``
        itself when it returns ``None``, so ``exchange_refresh_token`` never
        sees a token that was already spent. That makes this the only place a
        sequential reuse can be caught: a hash that exists with ``revoked_at``
        set, presented by the matching client, whose grant is still live,
        revokes that grant before we return ``None``.

        The revocation handler calls this too, where the same token means the
        opposite (``mcp/revocation.py``): a quiet ``client_revoke``. The
        grant dies either way, so a stolen token gains nothing by asking at
        ``/revoke``.
        """
        row = await anyio.to_thread.run_sync(
            oauth_store.get_refresh_token_row, refresh_token
        )
        if row is None:
            replayed = await anyio.to_thread.run_sync(
                oauth_store.find_replayed_refresh, refresh_token, client.client_id
            )
            at_revoke = is_revocation_request()
            if replayed is not None:
                await anyio.to_thread.run_sync(
                    lambda: record_spent_refresh(replayed, revocation=at_revoke)
                )
            elif not at_revoke:  # at /revoke an unknown token is a normal 200
                lifecycle.token_exchange_failed(grant_type="refresh_token", reason="refresh_unknown",
                                                client_id=client.client_id, client_name=client.client_name)
            return None
        if row["client_id"] != client.client_id:
            if not is_revocation_request():
                lifecycle.token_exchange_failed(grant_type="refresh_token", reason="client_mismatch",
                                                client_id=client.client_id, client_name=client.client_name)
            return None
        return PostoryRefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            # Stored token ceiling intersected with the current grant.
            scopes=row["scopes"],
            expires_at=int(row["expires_at"].timestamp()),
            subject=str(row["user_id"]),
            token_version=row["token_version"],
            grant_id=str(row["grant_id"]),
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: PostoryRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        user_id = UUID(refresh_token.subject or "")
        grant_id = _parse_grant_id(refresh_token.grant_id)
        if grant_id is None:
            raise _grant_revoked("refresh_token", "grant_id_missing", client)
        snapshot = await anyio.to_thread.run_sync(
            _load_caller_snapshot, user_id, grant_id
        )
        reason = _grant_unusable(snapshot, refresh_token.token_version, user_id, client.client_id)
        if reason is not None:
            raise _grant_revoked("refresh_token", reason, client)
        # ``scopes`` — what this client asked for, defaulted by the SDK to the
        # spent token's own list — is deliberately NOT a ceiling any more: a
        # knowing deviation from RFC 6749 §6, which lets a client ask for a
        # narrower scope at refresh. That list is frozen at consent, so honouring
        # it meant a permission the user added in Postory could never reach an
        # app that asks for less than it was given, and nothing she did could fix
        # it (ChatGPT). Narrowing is not lost, it is hers: she unticks
        # the row in Postory and ``auth`` intersects it away on the next call.
        return await self._mint_tokens(
            user_id, client, grant_id, snapshot, rotate_from=refresh_token.token
        )

    async def _mint_tokens(
        self,
        user_id: UUID,
        client: OAuthClientInformationFull,
        grant_id: UUID,
        snapshot: dict,
        rotate_from: str | None = None,
    ) -> OAuthToken:
        client_id = client.client_id
        token_version = snapshot["token_version"] or 0
        # The live grant, and nothing the client sent (module docstring).
        # ``grant_unusable`` has already refused a grant without BASE_SCOPE.
        scopes = canonical(snapshot["grant_scopes"])
        if rotate_from is not None:
            consumed = await anyio.to_thread.run_sync(
                oauth_store.consume_refresh_token, rotate_from, scopes, token_version
            )
            if consumed is None:
                # Two concurrent uses of one refresh token; the database picked
                # the other one. Same verdict as a sequential replay: the grant
                # dies and the user reconnects. Returning None here would not
                # produce invalid_grant — the SDK needs the TokenError.
                lost = {
                    "grant_id": grant_id,
                    "user_id": user_id,
                    "client_id": client_id,
                }
                await anyio.to_thread.run_sync(
                    lambda: record_spent_refresh(lost, revocation=False)
                )
                raise _grant_revoked("refresh_token", "refresh_race_lost", client)
            new_refresh = consumed["token"]
        else:
            new_refresh, _ = await anyio.to_thread.run_sync(
                oauth_store.create_refresh_token,
                user_id,
                client_id,
                grant_id,
                scopes,
                token_version,
            )
        access_token = create_access_token(
            str(user_id),
            is_admin=snapshot["is_admin"],
            status=snapshot["status"],
            token_version=token_version,
            purpose="mcp",
            expires_delta=oauth_store.ACCESS_TOKEN_TTL,
            extra={
                "cid": client_id,
                "gid": str(grant_id),
                "aud": mcp_resource(),
                "iss": mcp_issuer(),
                # The ceiling this token was minted with. It tracks the grant,
                # which can still narrow it mid-life (``auth``).
                "scp": " ".join(scopes),
                # Marks the vocabulary the ceiling is written in, so the
                # verifier widens only tokens minted before postory:data.
                SCOPE_VOCAB_CLAIM: SCOPE_VOCAB_VERSION,
                "jti": secrets.token_urlsafe(16),
            },
        )
        lifecycle.tokens_minted(user_id=user_id, client_id=client_id, client_name=client.client_name,
                                grant_id=grant_id, scopes=scopes, refreshed=rotate_from is not None)
        return OAuthToken(
            access_token=access_token,
            token_type="Bearer",
            expires_in=int(oauth_store.ACCESS_TOKEN_TTL.total_seconds()),
            scope=" ".join(scopes),
            refresh_token=new_refresh,
        )

    # ------------------------------------------------------------------ #
    # Verification + revocation
    # ------------------------------------------------------------------ #
    async def load_access_token(self, token: str) -> AccessToken | None:
        if token.startswith("pst_"):  # an API key is a grant too (api_key_auth)
            return await verify_api_key(token)
        return await verify_postory_token(token)

    async def revoke_token(
        self, token: AccessToken | PostoryRefreshToken
    ) -> None:
        """RFC 7009. Revoking either token kills the whole GRANT.

        §2.1 asks that revoking one token of a pair invalidate the other; a
        grant is the pair's parent, so revoking it satisfies that and is also
        what the user means by "disconnect this app". The SDK has already
        authenticated the client and checked that the token belongs to it.
        """
        raw_grant_id = None
        claims = getattr(token, "claims", None)
        if claims:
            raw_grant_id = claims.get("grant_id")
        if raw_grant_id is None:
            raw_grant_id = getattr(token, "grant_id", None)
        grant_id = _parse_grant_id(raw_grant_id)
        if grant_id is None:
            return None
        await anyio.to_thread.run_sync(
            grant_store.revoke_grant, grant_id, "client_revoke"
        )
        return None


def _parse_grant_id(value) -> UUID | None:
    if not value:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def mint_authorization_code(
    txn: dict,
    user_id: UUID,
    token_version: int,
    grant_id: UUID,
    scopes: list[str] | None = None,
) -> dict:
    """The consent endpoint's half of the flow: bind the parked request to the
    approving user AND to the grant their approval created. Returns the payload
    to store under the new code.

    ``scopes`` is what the user approved, so the token response's ``scope``
    tells the client the truth on the first exchange; omit it and the txn's own
    scopes stand. The effective authority is the grant row either way.
    """
    return {
        **txn,
        **({"scopes": list(scopes)} if scopes is not None else {}),
        "user_id": str(user_id),
        "token_version": token_version,
        "grant_id": str(grant_id),
        "expires_at": time.time() + oauth_store.CODE_TTL_SECONDS,
    }
