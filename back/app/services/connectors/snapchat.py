"""Snapchat's Public Profile API: OAuth connect and the account's profile.

developers.snap.com/marketing-api/Public-Profile-API (read 2026-12-25):

* authorize — ``https://accounts.snapchat.com/login/oauth2/authorize`` with
  ``client_id``, ``redirect_uri``, ``response_type=code``, ``scope``, ``state``;
* token — ``POST https://accounts.snapchat.com/login/oauth2/access_token``, form
  ``grant_type=authorization_code|refresh_token`` with the client id and secret. The
  answer: ``access_token`` (``expires_in`` 3600), ``refresh_token``, ``scope``;
* no revoke endpoint is documented, so a disconnect revokes nothing (the user removes
  the app in Snapchat's settings);
* the client id is an OAuth app made in Ads Manager → Business Details (a Developer
  Portal one "will not work with the Public Profile API"), and Snap must allowlist it:
  until then the API answers 403 ``AUTHORIZATION_PERMISSION_DENIED``;
* an answer is ``{"request_status": "SUCCESS|ERROR|PARTIAL", "error_code": …}``: a
  refusal is read by the HTTP status and ``error_code``, never by its message.
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

import httpx

from app.config import settings
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

API = "https://businessapi.snapchat.com"
AUTHORIZE_URL = "https://accounts.snapchat.com/login/oauth2/authorize"
TOKEN_URL = "https://accounts.snapchat.com/login/oauth2/access_token"
#: The profile, its posts and posting to it.
SCOPE = "snapchat-profile-api"
STATE_PREFIX = "snapchat:state:"
TIMEOUT = 20.0
#: An access token's life when an answer leaves ``expires_in`` out.
ACCESS_TOKEN_SECONDS = 3600


def credentials() -> dict[str, str]:
    """The app's id and secret as the token form takes them, or 503 ``snapchat_not_configured``."""
    if not settings.snapchat_client_id or not settings.snapchat_client_secret:
        raise CodedHTTPException(503, detail="Snapchat connection is unavailable.", code="snapchat_not_configured")
    return {"client_id": settings.snapchat_client_id, "client_secret": settings.snapchat_client_secret}


def auth_url(user_id) -> dict:
    client_id = credentials()["client_id"]
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(STATE_PREFIX, user_id, attempt)
    query = urlencode({"client_id": client_id, "redirect_uri": settings.snapchat_redirect_uri,
                       "response_type": "code", "scope": SCOPE, "state": state})
    oauth_attempts.capture_started(attempt, platform="snapchat", distinct_id=user_id)
    return {"auth_url": f"{AUTHORIZE_URL}?{query}", "state": state}


def body_of(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def ok(response: httpx.Response) -> bool:
    """Snap answers a refusal in the body too, so a 200 alone is no success."""
    return response.is_success and body_of(response).get("request_status") != "ERROR"


def expire_dead_grant(db, connection, token: str) -> None:
    """Mark ``connection`` expired after Snapchat refused ``token`` (a 401), only
    while it is still the stored one: a grant refreshed meanwhile stays."""
    db.refresh(connection, with_for_update=True)
    if connection.access_token == token:
        connection.token_status = "expired"
    db.commit()


def reconnect() -> CodedHTTPException:
    return CodedHTTPException(401, detail="Snapchat no longer accepts this account's sign-in. Reconnect Snapchat.",
                              code="snapchat_auth_failed")


def refused(response: httpx.Response, *, what: str) -> CodedHTTPException:
    """Snapchat's refusal of a call: 401 reconnect, 429 its rate, 5xx retried (502),
    403 and the rest terminal (422: the sign-in is fine, the act is not allowed)."""
    body = body_of(response)
    code = body.get("error_code")
    fields = {"provider_code": code, "provider_status": response.status_code}
    # Never Snap's own words: a warning reaches our analytics, and the profile's data must not (privacy §14m).
    logger.warning("Snapchat refused %s: %s %s (request %s)", what, response.status_code, code, body.get("request_id"))
    if response.status_code == 401:
        return reconnect()
    if response.status_code == 429:
        return CodedHTTPException(429, detail="Snapchat's rate limit was reached. Try again later.",
                                  code="snapchat_rate_limited", fields=fields)
    if response.status_code >= 500:
        return CodedHTTPException(502, detail="Snapchat could not complete this request. Try again.",
                                  code="snapchat_unavailable", fields=fields)
    if response.status_code == 403:
        return CodedHTTPException(422, detail="Snapchat does not let Postory do this on this profile.",
                                  code="snapchat_forbidden", fields=fields)
    return CodedHTTPException(422, detail="Snapchat declined this request.", code="snapchat_declined", fields=fields)


async def profile(client: httpx.AsyncClient, token: str) -> dict:
    """The Public Profile this sign-in posts to (``my_profile``)."""
    response = await client.get(f"{API}/v1/public_profiles/my_profile", headers=bearer(token))
    if response.status_code == 404:
        raise _no_profile()
    if not ok(response):
        raise refused(response, what="the profile read")
    found = body_of(response).get("public_profile") or {}
    if not found.get("id"):
        raise _no_profile()
    return found


def _no_profile() -> CodedHTTPException:
    return CodedHTTPException(422, detail="This Snapchat account has no Public Profile yet. Create one in Snapchat, "
                                          "then connect again.", code="snapchat_no_profile")


async def connect(db, user_id, state: str, code: str):
    """Exchange the code, read the Public Profile, upsert the row. Of the profile only
    what names it is kept (privacy §14m): no subscriber count, organization or tier."""
    from app.services.connectors.meta_connect import upsert_connection

    consume_state(STATE_PREFIX, user_id, state)
    db.commit()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(TOKEN_URL, data={
            **credentials(), "grant_type": "authorization_code", "code": code,
            "redirect_uri": settings.snapchat_redirect_uri})
        grant = body_of(response)
        if not response.is_success or not grant.get("access_token"):
            logger.warning("Snapchat code exchange refused: %s %s", response.status_code, grant.get("error"))
            raise CodedHTTPException(400, detail="Connect Snapchat again.", code="snapchat_exchange_failed")
        body = await profile(client, grant["access_token"])
    logos = body.get("logo_urls") or {}
    connection = upsert_connection(
        db, user_id, "snapchat", platform_user_id=str(body["id"]), username=body.get("snap_user_name"),
        display_name=body.get("display_name") or body.get("snap_user_name"),
        avatar_url=logos.get("manage_profile_logo_url") or logos.get("original_logo_url"),
        followers_count=None, access_token=grant["access_token"], refresh_token=grant.get("refresh_token"),
        expires_in=int(grant.get("expires_in") or ACCESS_TOKEN_SECONDS),
        granted=(grant.get("scope") or SCOPE).split(), auth_meta={},
    )
    oauth_attempts.mark_exchanged()
    return connection


async def usable_token(db, connection) -> str:
    """The account's access token, refreshed when due; 401 (reconnect) when the
    grant is dead. No transaction stays open past this call."""
    from app.services.token_refresh_snapchat import ensure_snapchat_token_fresh

    if not await ensure_snapchat_token_fresh(connection, db):
        raise reconnect()
    token = connection.access_token
    db.commit()
    return token
