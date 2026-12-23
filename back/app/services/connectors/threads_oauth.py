"""Threads OAuth: the state-bound authorize URL and the code-for-token exchange."""

import asyncio
import logging
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.config import settings
from app.services.connectors.errors import (
    THREADS_API_BASE,
    THREADS_AUTH_URL,
    THREADS_LONG_LIVED_URL,
    THREADS_TOKEN_URL,
)
from app.services import oauth_attempts
from app.services.oauth_state import (
    consume_state,
    issue_state,
)

logger = logging.getLogger(__name__)


THREADS_STATE_PREFIX = "threads:oauth:state:"
#: Reverse index state->user. See ``_consume_threads_state``.


# Reply scopes (threads_manage_replies + threads_read_replies) were approved
# by Meta App Review. They power reply-chain publishing (thread
# posts use reply_to_id, which fails with code 10 without threads_manage_replies)
# and reply fetching for the analyzer / insights (threads_read_replies →
# /me/replies). Requested for every new connection so both work out of the box.
# Threads' token exchange answers no scope list, so a completed connect records
# this list as the connection's ``granted_scopes`` (space-separated, like X's;
# connectors/lifecycle.connect_threads): a scope added here (threads_delete,
# after its review) reads as granted only on accounts that connected since.
# Should a user decline one, the platform's refusal of the call still decides.
THREADS_SCOPES: tuple[str, ...] = (
    "threads_basic",
    "threads_manage_insights",
    "threads_content_publish",
    "threads_manage_replies",
    "threads_read_replies",
)

# Asked of admins and app reviewers only until Meta's review grants it (
# ``registry.preview_access``): a role on the Meta app (admin,
# developer, Threads tester) and Meta's reviewer may grant a permission in
# review, while asking an unapproved one of anyone else breaks their consent
# screen. ``networks/threads.ThreadsProvider`` reads the same owner flags for
# the delete capability.
THREADS_ADMIN_SCOPES: tuple[str, ...] = ("threads_delete",)


def threads_scopes(preview: bool) -> tuple[str, ...]:
    """The scopes a Threads connect asks for (and records as granted);
    ``preview``: the user has ``registry.preview_access``."""
    return THREADS_SCOPES + THREADS_ADMIN_SCOPES if preview else THREADS_SCOPES


def get_threads_auth_url(user_id: UUID | str, *, preview: bool = False) -> dict:
    """Build the Threads OAuth authorization URL, bound to ``user_id``.

    Threads used to ship NO ``state`` at all, which made the callback a pure CSRF
    sink: an attacker could complete Meta's consent with their own Threads
    account and hand the unconsumed callback URL to a logged-in victim, whose own
    JWT then linked the attacker's account into the victim's Postory account.
    The state is now minted and bound like X's and Bluesky's.
    """
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(THREADS_STATE_PREFIX, user_id, attempt)

    params = {
        "client_id": settings.threads_app_id,
        "redirect_uri": settings.threads_redirect_uri,
        "scope": ",".join(threads_scopes(preview)),
        "response_type": "code",
        "state": state,
    }
    # `#weblink` is Meta's documented escape from the iOS Threads app: threads.com's
    # AASA excludes any URL carrying that fragment from universal links (its
    # `/oauth/authorize/*` exclusion needs a trailing slash our path lacks). The
    # fragment never reaches Meta's server, and a browser carries it across the
    # host's 3xx to /login, so the redirect chain itself is unchanged.
    oauth_attempts.capture_started(attempt, platform="threads", distinct_id=user_id)
    return {"auth_url": f"{THREADS_AUTH_URL}?{urlencode(params)}#weblink", "state": state}


def _consume_threads_state(user_id: UUID | str, state: str | None) -> None:
    """Single-use consume of the Threads state, verifying it belongs to ``user_id``.

    Raises 400 on a missing, unknown or foreign state: a callback completes only for the
    user who started that flow, and only once.
    """
    consume_state(THREADS_STATE_PREFIX, user_id, state)


async def _threads_oauth_request(
    client: httpx.AsyncClient, method: str, url: str, *, what: str, **kwargs
) -> httpx.Response:
    """Run one leg of the Threads OAuth handshake, retrying connection blips.

    Outbound connects to graph.threads.net fail intermittently from prod
    (``ConnectError: All connection attempts failed``). Anywhere else that just
    costs a retry, but the OAuth ``code`` is single-use and short-lived, so one
    blip here forces the user through Meta's whole authorize flow again. Same
    bounded retry the /me/replies fetch already uses.
    """
    last_error: httpx.RequestError | None = None
    for attempt in range(3):
        if attempt:
            await asyncio.sleep(attempt)  # 1s, 2s
        try:
            return await client.request(method, url, **kwargs)
        except httpx.RequestError as e:
            last_error = e
            # repr(): ConnectError's message is often empty, and a bare %s
            # would log nothing (the exact blank-line problem this fixes).
            logger.warning(
                "%s network error (attempt %d/3): %r", what, attempt + 1, e
            )
    logger.error("%s failed after 3 attempts: %r", what, last_error)
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Could not reach Threads. Please try connecting again.",
    )


def _log_exchange_refusal(what: str, response: httpx.Response) -> None:
    """Log Meta's own code for a refused exchange: the status alone names no cause.

    Meta answers ``{"error": {"code", "error_subcode", "type"}}`` or the flat
    ``{"code", "error_type"}``. Only these fields are logged, never the body.
    """
    try:
        body = response.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    nested = body.get("error")
    error = nested if isinstance(nested, dict) else body
    logger.error(
        "%s failed (status=%d, code=%s, subcode=%s, type=%s)",
        what,
        response.status_code,
        error.get("code"),
        error.get("error_subcode"),
        error.get("type") or error.get("error_type"),
    )


async def exchange_threads_token(code: str) -> dict:
    """Phase 1: Exchange authorization code for long-lived token + profile."""
    # 15s per attempt keeps the worst case (3 attempts + backoff ≈ 48s) well
    # inside nginx's 100s proxy_read_timeout, leaving room for the rest of
    # connect_threads in the same request.
    async with httpx.AsyncClient(timeout=15.0) as client:
        # Step 1: Exchange code for short-lived token
        token_response = await _threads_oauth_request(
            client,
            "POST",
            THREADS_TOKEN_URL,
            what="Threads token exchange",
            data={
                "client_id": settings.threads_app_id,
                "client_secret": settings.threads_app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": settings.threads_redirect_uri,
                "code": code,
            },
        )
        if token_response.status_code != 200:
            _log_exchange_refusal("Threads token exchange", token_response)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange authorization code",
            )
        token_data = token_response.json()
        short_token = token_data["access_token"]

        # Step 2: Exchange short-lived token for long-lived token (60 days)
        refresh_response = await _threads_oauth_request(
            client,
            "GET",
            THREADS_LONG_LIVED_URL,
            what="Threads long-lived token exchange",
            params={
                "grant_type": "th_exchange_token",
                "client_secret": settings.threads_app_secret,
                "access_token": short_token,
            },
        )
        if refresh_response.status_code != 200:
            _log_exchange_refusal("Threads long-lived token exchange", refresh_response)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange for long-lived token",
            )
        long_token_data = refresh_response.json()
        long_token = long_token_data["access_token"]
        expires_in = long_token_data.get("expires_in", 5184000)

        # Step 3: Fetch user profile (including biography)
        profile_response = await _threads_oauth_request(
            client,
            "GET",
            f"{THREADS_API_BASE}/me",
            what="Threads profile fetch",
            params={
                "fields": "id,username,name,threads_profile_picture_url,threads_biography,is_verified",
                "access_token": long_token,
            },
        )
        if profile_response.status_code != 200:
            logger.error("Threads profile fetch failed: %s", profile_response.text)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to fetch Threads profile",
            )
        profile = profile_response.json()

        oauth_attempts.mark_exchanged()
        return {
            "access_token": long_token,
            "expires_in": expires_in,
            "profile": profile,
        }
