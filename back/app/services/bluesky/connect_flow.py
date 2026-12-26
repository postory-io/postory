"""Bluesky OAuth connect flow: build the auth URL (PAR) and exchange the code."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlencode

from authlib.jose import JsonWebKey
from fastapi import HTTPException, status

from app.config import settings
from app.services.bluesky import identity, oauth
from app.services.bluesky.core import (
    OAUTH_SCOPE,
    _client_id_and_redirect,
    _client_secret_jwk,
    is_loopback_client,
)
from app.services.bluesky.security import is_safe_url
from app.services import oauth_attempts
from app.services.oauth_state import consume_state, store_state

logger = logging.getLogger(__name__)

_REDIS_PREFIX = "bluesky:oauth:state:"

# Default entryway for accounts hosted on Bluesky (most users). When no handle
# is supplied we start OAuth here; the user picks their account on Bluesky's UI.
DEFAULT_AUTH_SERVER = "https://bsky.social"


async def get_bluesky_auth_url(handle: str | None = None, user_id=None) -> dict:
    """Start Bluesky OAuth and return the authorization URL, bound to ``user_id``.

    Handle is optional. Without it we open the default ``bsky.social`` entryway
    (same one-click flow as X/Threads). Pass a handle for custom-domain /
    self-hosted PDS accounts so we resolve the correct auth server + login_hint.

    The state is minted by the PAR helper (``send_par_auth_request``), so it is
    stored — not issued — through ``oauth_state``; the payload gains the
    initiating user so the callback can reject a state issued to someone else.
    """
    # The loopback public client signs nothing, so needs no client key.
    if not is_loopback_client() and not settings.bluesky_client_secret_jwk:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Bluesky connection is not configured.",
        )

    username = "".join(ch for ch in (handle or "") if ord(ch) >= 32).strip().removeprefix("@").lower()
    # A handle is a domain, so a bare name ("alice") is never valid — and it is
    # the one thing people type into an optional "handle" field. Bluesky's own
    # login completes it the same way; a custom-domain user who types a bare
    # name still lands on a resolution error, not a silent wrong account.
    if username and "." not in username:
        username = f"{username}.bsky.social"
    did: str | None = None
    resolved_handle: str | None = None
    pds_url: str | None = None
    login_hint: str | None = None

    try:
        if username:
            if not identity.is_valid_handle(username):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Enter a valid Bluesky handle (e.g. name.bsky.social).",
                )
            did, resolved_handle, did_doc = await asyncio.to_thread(
                identity.resolve_identity, username
            )
            pds_url = identity.pds_endpoint(did_doc)
            authserver_url = await asyncio.to_thread(
                oauth.resolve_pds_authserver, pds_url
            )
            login_hint = resolved_handle
        else:
            # No handle: start at the Bluesky entryway. Account identity is
            # resolved after the callback from the token ``sub`` (DID).
            authserver_url = DEFAULT_AUTH_SERVER
        authserver_meta = await asyncio.to_thread(
            oauth.fetch_authserver_meta, authserver_url
        )
    except HTTPException:
        raise
    except Exception as e:
        # With no handle this block covers only the entryway metadata fetch, so a
        # failure means nobody can connect Bluesky at all — ERROR. With a handle
        # the likeliest cause is a typo the user can fix, an expected path that
        # must not report (`app.services.bluesky` forwards warnings now), so keep
        # it off the wire at INFO.
        # Traceback only on the ERROR branch: str(e) is empty for httpx timeouts,
        # which would leave the reported event with no cause at all.
        log = logger.info if username else logger.error
        log(
            "Bluesky auth start failed (handle=%r): %s",
            username or None,
            e,
            exc_info=not username,
            extra={"failure_kind": "bluesky_authserver_unreachable", "platform": "bluesky"},
        )
        detail = (
            f"We couldn't find the Bluesky handle {username}. Check the spelling, "
            "or leave the field blank and sign in on Bluesky."
            if username
            else "Could not reach Bluesky authorization server. Try again."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from e

    if not await asyncio.to_thread(is_safe_url, authserver_url):  # a blocking DNS lookup: off the loop
        raise HTTPException(status_code=400, detail="Unsafe auth server URL")

    dpop_private_jwk = JsonWebKey.generate_key("EC", "P-256", is_private=True)
    client_id, redirect_uri = _client_id_and_redirect()
    client_secret = _client_secret_jwk()

    def _par():
        return oauth.send_par_auth_request(
            authserver_url,
            authserver_meta,
            login_hint,
            client_id,
            redirect_uri,
            OAUTH_SCOPE,
            client_secret,
            dpop_private_jwk,
        )

    pkce_verifier, state, dpop_authserver_nonce, resp = await asyncio.to_thread(_par)
    if resp.status_code >= 400:
        logger.error("Bluesky PAR failed: %s %s", resp.status_code, resp.text[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to start Bluesky authorization.",
        )
    par_request_uri = resp.json()["request_uri"]

    attempt = oauth_attempts.new_attempt("connect")
    store_state(
        _REDIS_PREFIX,
        state,
        user_id,
        {
            **attempt,
            "authserver_iss": authserver_meta["issuer"],
            "did": did,
            "handle": resolved_handle,
            "pds_url": pds_url,
            "pkce_verifier": pkce_verifier,
            "scope": OAUTH_SCOPE,
            "dpop_authserver_nonce": dpop_authserver_nonce,
            "dpop_private_jwk": dpop_private_jwk.as_json(is_private=True),
        },
    )

    auth_url = authserver_meta["authorization_endpoint"]
    if not await asyncio.to_thread(is_safe_url, auth_url):
        raise HTTPException(status_code=400, detail="Unsafe authorization endpoint")
    q = urlencode({"client_id": client_id, "request_uri": par_request_uri})
    oauth_attempts.capture_started(attempt, platform="bluesky", distinct_id=user_id)
    return {"auth_url": f"{auth_url}?{q}", "state": state}


async def exchange_bluesky_token(
    code: str, state: str, iss: str | None, user_id=None
) -> dict:
    # Single-use consume + owner check. A payload written by the previous deploy
    # has no `user_id` and is accepted unbound for its remaining ≤10-min TTL, so
    # connects already in flight are not broken by the rollout.
    auth_request = consume_state(_REDIS_PREFIX, user_id, state)
    # RFC 9207: we only start OAuth with servers that advertise
    # `authorization_response_iss_parameter_supported`, so the callback must carry
    # `iss` — a missing one is as much a forged callback as a mismatched one.
    if not iss or auth_request["authserver_iss"] != iss:
        raise HTTPException(status_code=400, detail="Authorization server mismatch")

    client_id, redirect_uri = _client_id_and_redirect()
    client_secret = _client_secret_jwk()

    def _token():
        return oauth.initial_token_request(
            auth_request, code, client_id, redirect_uri, client_secret
        )

    tokens, dpop_authserver_nonce = await asyncio.to_thread(_token)
    sub = tokens.get("sub") or ""
    if not identity.is_valid_did(sub):
        raise HTTPException(status_code=400, detail="Bluesky did not return a valid account identity")

    expected_did = auth_request.get("did")
    if expected_did:
        # Flow started with a handle — token must match that account.
        if sub != expected_did:
            raise HTTPException(
                status_code=400, detail="Authorized account did not match the handle you entered"
            )
        did = expected_did
        handle = auth_request.get("handle")
        pds_url = auth_request.get("pds_url")
    else:
        # Flow started at the entryway with no handle — resolve DID → handle/PDS.
        try:
            did, handle, did_doc = await asyncio.to_thread(identity.resolve_identity, sub)
            pds_url = identity.pds_endpoint(did_doc)
            authserver_url = await asyncio.to_thread(oauth.resolve_pds_authserver, pds_url)
        except Exception as e:
            logger.warning("Bluesky post-auth identity resolve failed for %s: %s", sub, e)
            raise HTTPException(
                status_code=400, detail="Could not resolve the authorized Bluesky account"
            ) from e
        if authserver_url.rstrip("/") != (auth_request.get("authserver_iss") or "").rstrip("/"):
            # Self-hosted PDS entryways can differ; log but only hard-fail if
            # the issuer is completely missing.
            logger.info(
                "Bluesky authserver after resolve differs: token_iss=%s resolved=%s",
                auth_request.get("authserver_iss"),
                authserver_url,
            )

    if not pds_url or not handle:
        raise HTTPException(status_code=400, detail="Incomplete Bluesky account identity")

    expires_in = int(tokens.get("expires_in") or 3600)
    oauth_attempts.mark_exchanged()
    return {
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "expires_in": expires_in,
        "did": did,
        "handle": handle,
        "pds_url": pds_url,
        "authserver_iss": auth_request["authserver_iss"],
        "dpop_private_jwk": auth_request["dpop_private_jwk"],
        "dpop_authserver_nonce": dpop_authserver_nonce,
        "dpop_pds_nonce": "",
        "scope": tokens.get("scope"),
        # The client these tokens were issued to: refresh refuses to spend the
        # single-use refresh token under any other.
        "client_id": client_id,
    }
