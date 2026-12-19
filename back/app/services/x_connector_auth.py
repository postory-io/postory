"""X (Twitter) OAuth 2.0 (PKCE) connector service."""

import base64
import hashlib
import logging
import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.config import settings
from app.services import oauth_attempts
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)


class XTokenRevoked(Exception):
    """X rejected a stored OAuth 1.0a user token with a 401.

    Signals that the user revoked Postory's access on X — the token is dead and
    won't recover on retry. Callers should mark the connection
    ``token_status = "expired"`` so the user is prompted to reconnect and
    periodic sweeps stop re-hitting X with the dead token.

    Deliberately NOT raised on 403: X uses 403 for app-level conditions that
    have nothing to do with the user token (usage caps, suspended app access,
    duplicate-content rejections). Flagging on 403 once falsely marked healthy
    connections expired during a dev reload storm that tripped rate limits.
    """


X_API_BASE = "https://api.x.com/2"
CHUNK_SIZE = 4 * 1024 * 1024  # 4MB

# ─── OAuth 2.0 (PKCE) ──────────────────────────────────────────────
X_OAUTH2_AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
X_OAUTH2_TOKEN_URL = "https://api.x.com/2/oauth2/token"
X_MEDIA_UPLOAD_URL = "https://api.x.com/2/media/upload"
# Space-separated scopes. tweet.write posts; media.write uploads media (X returns
# 403 on /2/media/upload without it); users.read fetches identity/profile;
# offline.access is required for a refresh_token to be issued. (follows.write
# left with the Following Cleaner's unfollow.)
X_OAUTH2_SCOPES = "tweet.read tweet.write users.read media.write offline.access"
# Sign-in with X asks for everything connect does PLUS the address, so one consent
# both creates the Postory account and yields a fully usable connection. Kept
# separate from X_OAUTH2_SCOPES so the connect consent screen is unchanged for
# users who already have an account.
X_OAUTH2_LOGIN_SCOPES = X_OAUTH2_SCOPES + " users.email"
# X puts write scopes behind a "Sensitive permissions" box and
# sign-in completion fell. The read variant asks identity + email only; such a
# sign-in creates the account but stores NO connection (it could not post), and
# Connect X later asks X_OAUTH2_SCOPES. Behind product analytics flag ``x-signin-read-scopes``
# (front), default off. It stays read-only.
X_OAUTH2_LOGIN_READ_SCOPES = "tweet.read users.read users.email offline.access"
SCOPE_VARIANT_WRITE = "write"
SCOPE_VARIANT_READ = "read"


def normalize_scope_variant(value) -> str:
    """``read`` as given; anything else (absent, unknown) is today's ``write``."""
    return SCOPE_VARIANT_READ if value == SCOPE_VARIANT_READ else SCOPE_VARIANT_WRITE


def login_scopes_for(variant) -> str:
    if normalize_scope_variant(variant) == SCOPE_VARIANT_READ:
        return X_OAUTH2_LOGIN_READ_SCOPES
    return X_OAUTH2_LOGIN_SCOPES

# TTL for the PKCE code_verifier held in Redis between authorize and callback.
# Kept as the documented budget for this flow; the value actually applied is
# ``oauth_state.OAUTH_STATE_TTL_SECONDS``, shared by every connector.
X_PKCE_TTL_SECONDS = 600
_X_PKCE_REDIS_PREFIX = "x:oauth:pkce:"

AUTH_VERSION_OAUTH2 = "oauth2"


def _is_oauth2(connection) -> bool:
    """True if the connection uses OAuth 2.0. Fail-safe: only an exact "oauth2"
    stamp takes the new bearer path; a legacy "oauth1"/NULL/anything value keeps
    the old OAuth 1.0a signing path (which, post-migration, is gated off)."""
    return getattr(connection, "auth_version", None) == AUTH_VERSION_OAUTH2


def x_requires_reauth(connection) -> bool:
    """True when an X connection is still on OAuth 1.0a and must be reconnected
    via OAuth 2.0 before any API-usage action. False for every non-X platform, and
    for an account Postory Cloud holds (its sign-in is there)."""
    from app.services.cloud_accounts import on_cloud

    return connection.platform == "x" and not _is_oauth2(connection) and not on_cloud(connection)


X_REAUTH_CODE = "x_reauth_required"


def require_x_oauth2(connection) -> None:
    """Block any API-usage action on a legacy OAuth 1.0a X connection.

    Raises 409 with a machine-readable ``code`` the frontend maps to the "reconnect
    to X" migration modal. Legacy connections must reconnect via OAuth 2.0 before
    they can post, run an audit, or refresh again."""
    if x_requires_reauth(connection):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": X_REAUTH_CODE,
                "message": "We upgraded X sign-in to a more secure version. "
                "Reconnect your X account to continue.",
            },
        )


def _upgrade_avatar_url(url: str | None) -> str | None:
    """X's v2 API returns the `_normal` (48x48) crop of the profile image.
    Swap it for the 400x400 variant so the avatar renders sharp at >48px.

    Kept as a name because several call sites in this module use it; the rule
    itself lives in `x_connector_author` (a leaf that imports nothing), because
    three private copies is what let the timeline ingestion path forget it.
    """
    from app.services.x_connector_author import upgrade_avatar_variant

    return upgrade_avatar_variant(url)


def refresh_user_avatar_from_x(user, x_user_id, fresh_url: str | None) -> bool:
    """Follow X's rotated profile image on the users row (the old URL 404s).

    Only for the user's sign-in X identity, and only while the avatar is empty
    or already an X CDN URL: a Google, uploaded or hand-set avatar is never
    overwritten. Does not commit.
    """
    if not user or not x_user_id or user.x_user_id != x_user_id:
        return False
    new_url = _upgrade_avatar_url(fresh_url)
    if not new_url or new_url == user.avatar_url:
        return False
    if user.avatar_url and not user.avatar_url.startswith("https://pbs.twimg.com/"):
        return False
    user.avatar_url = new_url
    return True


def _empty_x_insights() -> dict:
    return {
        "followers_count": 0, "following_count": 0, "tweet_count": 0,
        "views": 0, "likes": 0, "replies": 0, "reposts": 0, "quotes": 0,
    }


def _apply_x_profile_metrics(connection, profile: dict | None) -> None:
    """Persist follower/following/tweet counts from a /2/users payload onto the
    connection and stamp ``profile_refreshed_at``.

    Called wherever we make a fresh X profile fetch (connect, analyzer run,
    manual refresh) so the detail/insights pages can read counts straight from
    the DB instead of re-billing ``GET /2/users`` on every page view.
    """
    # Deferred: x_data's package imports the X connector, which imports this module.
    from app.services.x_data.metric_days import record_followers

    metrics = (profile or {}).get("public_metrics") or {}
    now = datetime.now(timezone.utc)
    if metrics:
        record_followers(
            connection, metrics.get("followers_count"), now,
            following=metrics.get("following_count"), posts=metrics.get("tweet_count"),
        )
    connection.profile_refreshed_at = now


def _pkce_pair() -> tuple[str, str]:
    """Generate an OAuth 2.0 PKCE (code_verifier, code_challenge) pair."""
    verifier = secrets.token_urlsafe(64)  # 43-128 chars once base64url-encoded
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _x_basic_auth_header() -> str:
    """HTTP Basic header for the confidential-client token endpoint."""
    raw = f"{settings.x_client_id}:{settings.x_client_secret}".encode()
    return "Basic " + base64.b64encode(raw).decode()


async def get_x_auth_url(user_id: UUID | str) -> dict:
    """Build the OAuth 2.0 (PKCE) authorization URL, bound to ``user_id``.

    Generates a code_verifier/code_challenge pair + an opaque state, stashes the
    verifier in Redis keyed by state (10-min TTL) so the callback can complete the
    exchange, and returns the ``x.com/i/oauth2/authorize`` URL. Replaces the old
    OAuth 1.0a request-token dance (no network call needed to build this URL).

    The stored payload carries the initiating user, so a state minted by one
    Postory user can no longer complete a callback for another.
    """
    if not settings.x_client_id:
        logger.error("X OAuth2 not configured: x_client_id missing")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="X connection is not configured.",
        )
    verifier, challenge = _pkce_pair()
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(
        _X_PKCE_REDIS_PREFIX, user_id, {"verifier": verifier, **attempt}
    )

    params = {
        "response_type": "code",
        "client_id": settings.x_client_id,
        "redirect_uri": settings.x_redirect_uri,
        "scope": X_OAUTH2_SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{X_OAUTH2_AUTHORIZE_URL}?{urlencode(params)}"
    oauth_attempts.capture_started(attempt, platform="x", distinct_id=user_id)
    return {"auth_url": auth_url, "state": state}


def _x_problem_type(resp: httpx.Response) -> str:
    """The ``type`` URI from an X API problem payload, or "" if there is none."""
    try:
        return str((resp.json() or {}).get("type") or "")
    except ValueError:
        return ""


_X_ME_FIELDS = (
    "id,name,username,profile_image_url,description,public_metrics,verified_type,"
    # The account's own subscription (Basic/Premium/PremiumPlus/None): only the
    # account's token can read it, and it is what says a Premium Basic account
    # (no checkmark) may post past 280.
    "subscription_type"
)

X_ACCOUNT_SUSPENDED_CODE = "x_account_suspended"


class XAccountSuspended(Exception):
    """Marker: X refused the profile read because the account is suspended.

    Carried as the ``__cause__`` of the plain 400 (the connect flow's response,
    unchanged) so the sign-in path (:func:`fetch_x_login_profile`) can recognise
    it and answer with a coded detail instead. A cause, not an ``HTTPException``
    subclass, because the server-string registry
    (``tests/unit/contract/test_server_strings.py``) reads copy only from a
    literal ``HTTPException(...)`` call.
    """


def _note_suspended() -> None:
    """Name the refusal ``account_suspended`` on the running OAuth attempt.

    Beside the refusal, never able to change it:
    ``note_failure`` is guarded itself, and this guards the call as well.
    """
    try:
        oauth_attempts.note_failure(oauth_attempts.REASON_ACCOUNT_SUSPENDED)
    except Exception:
        logger.error("Suspended X refusal could not be noted", exc_info=True)


async def _fetch_x_profile_me(access_token: str, *, include_email: bool = False) -> dict:
    """Fetch the authenticated user's profile via GET /2/users/me (bearer).

    ``include_email=True`` also requests ``confirmed_email`` — X's only way to
    hand over an address, and only valid on a token granted the ``users.email``
    scope. Asking for the field without the scope makes X reject the whole call,
    so it stays off for the connect flow, which never requests that scope.

    Even with the scope, ``confirmed_email`` is absent for X accounts that have
    no confirmed address. Callers must treat it as optional.
    """
    fields = _X_ME_FIELDS + ",confirmed_email" if include_email else _X_ME_FIELDS
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{X_API_BASE}/users/me",
            params={"user.fields": fields},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code == 200:
        return resp.json().get("data", {})

    # X hands out tokens to suspended accounts but then 403s every read with
    # `problems/user-suspended`. Nothing is broken on our side and no retry will
    # help, so tell the user what actually happened instead of "Failed to fetch
    # X profile", and log it as a warning so it doesn't land in error tracking.
    if _x_problem_type(resp).endswith("user-suspended"):
        logger.warning("X connect aborted: account is suspended (/users/me 403)")
        _note_suspended()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This X account is suspended, so X won't share its profile with "
                "Postory. Connect a different account, or try again once X lifts "
                "the suspension."
            ),
        ) from XAccountSuspended()

    logger.error("X /users/me fetch failed (status=%d): %s", resp.status_code, resp.text[:300])
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Failed to fetch X profile",
    )


async def fetch_x_login_profile(access_token: str) -> dict:
    """Sign in with X's profile read (``confirmed_email`` included).

    A suspended account gets a coded refusal the sign-in page answers with the
    Google and email sign-up options; the connect flow
    keeps the plain detail of :func:`_fetch_x_profile_me`.
    """
    try:
        return await _fetch_x_profile_me(access_token, include_email=True)
    except HTTPException as exc:
        if not isinstance(exc.__cause__, XAccountSuspended):
            raise
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": X_ACCOUNT_SUSPENDED_CODE,
                "message": "This X account is suspended, so X won't let Postory "
                "sign you in with it. You can still sign up with Google or email.",
            },
        ) from None


async def exchange_x_token(code: str, state: str, user_id: UUID | str) -> dict:
    """Exchange an OAuth 2.0 authorization code for tokens, then fetch the profile.

    Looks up (and single-use consumes) the PKCE code_verifier stashed under
    ``state`` in Redis; a missing/expired verifier, or one issued to a different
    Postory user, is a stale or forged callback.

    ``legacy_key="verifier"`` keeps connects that were already in flight at
    deploy time working: those keys hold a bare verifier string rather than the
    JSON payload, and they all expire within 10 minutes.
    """
    payload = consume_state(
        _X_PKCE_REDIS_PREFIX, user_id, state, legacy_key="verifier"
    )
    verifier = payload.get("verifier")
    if not verifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired authorization. Please try connecting again.",
        )

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            X_OAUTH2_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.x_redirect_uri,
                "code_verifier": verifier,
            },
            headers={
                "Authorization": _x_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
    if resp.status_code != 200:
        logger.error("X token exchange failed (status=%d): %s", resp.status_code, resp.text[:300])
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to complete X authorization",
        )
    token = resp.json()
    access_token = token["access_token"]
    refresh_token = token.get("refresh_token")  # only present with offline.access
    expires_in = int(token.get("expires_in") or 7200)

    profile = await _fetch_x_profile_me(access_token)
    logger.info(
        "X profile fetched (oauth2): username=%s, verified_type=%s, raw_keys=%s",
        profile.get("username"), profile.get("verified_type"), list(profile.keys()),
    )

    oauth_attempts.mark_exchanged()
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": expires_in,
        # What X actually granted (space-separated); upsert_x_connection stores it.
        "scope": token.get("scope"),
        "profile": profile,
    }
