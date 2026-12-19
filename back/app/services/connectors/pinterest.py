"""Pinterest API v5: OAuth connect, the account's profile and boards.

developers.pinterest.com/docs/api/v5 (the OpenAPI ``pinterest/api-description``
v5.32, read 2026-11-24):

* authorize — ``https://www.pinterest.com/oauth/`` with ``client_id``,
  ``redirect_uri``, ``response_type=code``, ``scope`` (comma-separated), ``state``;
* token — ``POST {base}/oauth/token`` with HTTP Basic (client id:secret), form
  ``grant_type=authorization_code&code&redirect_uri``, or
  ``grant_type=refresh_token&refresh_token``. The answer: ``access_token``,
  ``expires_in`` (30 days), ``refresh_token`` and ``refresh_token_expires_in``
  (the continuous refresh token: a 60-day window renewed by every refresh, which
  rotates it: the new one is stored, the old one is dead);
* ``/oauth/token/revoke`` takes system users' tokens only, so a disconnect
  revokes nothing (the user removes the app under connected apps in Pinterest settings);
* errors are ``{"code": <int>, "message": …}``: the HTTP status says what
  happened (401 the grant, 403 not permitted, 404 not found, 429 the rate),
  never the message.

Trial access: Pins and boards made are visible to the creator only; its sandbox
host is ``PINTEREST_API_BASE=https://api-sandbox.pinterest.com/v5``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from app.config import settings
from app.services import oauth_attempts
from app.services import publish_failure_codes as codes
from app.services.cloud_accounts import on_cloud
from app.services.cloud_link import choices as cloud_choices
from app.services.coded_http_error import CodedHTTPException
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://www.pinterest.com/oauth/"
#: The fewest scopes the work needs: the profile (user_accounts:read), the
#: boards to pick and make (boards:read, boards:write), Pins to make, delete and
#: read back with their numbers (pins:read, pins:write). ``POST /pins`` asks for
#: all four boards/pins scopes.
SCOPES = ("boards:read", "boards:write", "pins:read", "pins:write", "user_accounts:read")
STATE_PREFIX = "pinterest:state:"
TIMEOUT = 20.0
#: A board list's page (the API's most) and how many pages a picker reads.
BOARD_PAGE_SIZE = 250
BOARD_PAGES = 4
#: Pinterest's error ``code`` on a 403 from ``POST /pins`` while the app has
#: only Trial access ("Apps with Trial access may not create Pins in production").
TRIAL_ACCESS_CODE = 29
#: Pinterest's error ``code`` on a 400 from ``POST /pins`` to a board made while
#: the app ran on the sandbox API ("Cannot add non-sandbox pins on sandbox boards").
SANDBOX_BOARD_CODE = 15


def api_base() -> str:
    return settings.pinterest_api_base.rstrip("/")


def credentials() -> tuple[str, str]:
    """The app's (client id, secret), or 503 ``pinterest_not_configured``."""
    if not settings.pinterest_client_id or not settings.pinterest_client_secret:
        raise CodedHTTPException(503, detail="Pinterest connection is unavailable.", code="pinterest_not_configured")
    return settings.pinterest_client_id, settings.pinterest_client_secret


def auth_url(user_id) -> dict:
    client_id, _secret = credentials()
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(STATE_PREFIX, user_id, attempt)
    query = urlencode({"client_id": client_id, "redirect_uri": settings.pinterest_redirect_uri,
                       "response_type": "code", "scope": ",".join(SCOPES), "state": state})
    oauth_attempts.capture_started(attempt, platform="pinterest", distinct_id=user_id)
    return {"auth_url": f"{AUTHORIZE_URL}?{query}", "state": state}


def provider_code(response: httpx.Response):
    """Pinterest's numeric error ``code`` (for the logs and a refusal's fields)."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("code") if isinstance(body, dict) else None


def refresh_expiry(grant: dict) -> str | None:
    seconds = grant.get("refresh_token_expires_in")
    if not seconds:
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).isoformat()


async def token_request(client: httpx.AsyncClient, form: dict) -> httpx.Response:
    return await client.post(f"{api_base()}/oauth/token", data=form, auth=credentials())


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def expire_dead_grant(db, connection, token: str) -> None:
    """Mark ``connection`` expired after Pinterest refused ``token`` (a 401) —
    only while it is still the stored one: a grant refreshed meanwhile stays.
    Channels, the reconnect alert (``connection_auth_alerts``) and the next
    Schedule then see it, as for X, Threads and TikTok."""
    db.refresh(connection, with_for_update=True)
    if connection.access_token == token:
        connection.token_status = "expired"
    db.commit()


def refused(response: httpx.Response, *, what: str) -> CodedHTTPException:
    """Pinterest's refusal of a call as a terminal or retryable exception.

    401 → reconnect (the publisher's auth path); 429 → its rate; a 5xx or no
    answer → 502, retried; 403/404/400 → 422 (the grant is fine: the board is
    not the account's, gone, or the content was refused) — a 403 with code 29
    (the app's Trial access) its own ``pinterest_trial_access`` reason, a 400
    with code 15 (a sandbox-era board) ``pinterest_sandbox_board``."""
    status_code = response.status_code
    fields = {"provider_code": provider_code(response), "provider_status": status_code}
    logger.warning("Pinterest refused %s: %s %s", what, status_code, response.text[:300])
    if status_code == 401:
        return CodedHTTPException(401, detail="Pinterest no longer accepts this account's sign-in. Reconnect Pinterest.",
                                  code="pinterest_auth_failed", fields=fields)
    if status_code == 429:
        return CodedHTTPException(429, detail="Pinterest's rate limit was reached. Try again later.",
                                  code="pinterest_rate_limited", fields=fields)
    if status_code >= 500:
        return CodedHTTPException(502, detail="Pinterest could not complete this request. Postory tries again.",
                                  code="pinterest_unavailable", fields=fields)
    if status_code == 404:
        return CodedHTTPException(422, detail="Pinterest could not find this board or Pin.",
                                  code="pinterest_not_found", fields=fields)
    if status_code == 403 and fields["provider_code"] == TRIAL_ACCESS_CODE:
        exc = CodedHTTPException(422, detail=codes.MEDIA_REASON_TEXT[codes.PINTEREST_TRIAL_ACCESS],
                                 code="pinterest_trial_access", fields=fields)
        return codes.with_media_reason(exc, codes.PINTEREST_TRIAL_ACCESS)
    if status_code == 400 and fields["provider_code"] == SANDBOX_BOARD_CODE:
        exc = CodedHTTPException(422, detail=codes.MEDIA_REASON_TEXT[codes.PINTEREST_SANDBOX_BOARD],
                                 code="pinterest_sandbox_board", fields=fields)
        return codes.with_media_reason(exc, codes.PINTEREST_SANDBOX_BOARD)
    if status_code == 403:
        return CodedHTTPException(422, detail="Pinterest does not let this account do that on this board.",
                                  code="pinterest_forbidden", fields=fields)
    return CodedHTTPException(422, detail="Pinterest declined this request.", code="pinterest_declined", fields=fields)


async def profile(client: httpx.AsyncClient, token: str) -> dict:
    """``GET /user_account``: id, username, profile_image, follower and pin counts."""
    response = await client.get(f"{api_base()}/user_account", headers=bearer(token))
    if response.status_code != 200:
        raise refused(response, what="the profile read")
    return response.json()


def apply_profile(connection, body: dict) -> None:
    """The profile's name, picture, bio and counts onto the row."""
    from app.services.x_data.metric_days import record_followers

    now = datetime.now(timezone.utc)
    connection.platform_username = body.get("username") or connection.platform_username
    connection.platform_display_name = body.get("business_name") or body.get("username") or connection.platform_display_name
    connection.platform_avatar_url = body.get("profile_image") or connection.platform_avatar_url
    connection.bio = body.get("about") or None
    record_followers(connection, body.get("follower_count"), now, following=body.get("following_count"),
                     posts=body.get("pin_count"))
    meta = json.loads(connection.platform_auth_meta or "{}")
    meta.update(account_type=body.get("account_type"), monthly_views=body.get("monthly_views"),
                board_count=body.get("board_count"), website_url=body.get("website_url"))
    connection.platform_auth_meta = json.dumps(meta)
    connection.profile_refreshed_at = now


async def connect(db, user_id, state: str, code: str):
    """Exchange the code, read the profile, upsert the row (account id: the
    Pinterest user id; handle: its username)."""
    from app.services.connectors.meta_connect import upsert_connection

    consume_state(STATE_PREFIX, user_id, state)
    db.commit()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await token_request(client, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": settings.pinterest_redirect_uri,
        })
        try:
            grant = response.json()
        except ValueError:
            grant = {}
        if response.status_code != 200 or not grant.get("access_token"):
            logger.warning("Pinterest code exchange refused: %s %s", response.status_code, response.text[:300])
            raise CodedHTTPException(400, detail="Connect Pinterest again.", code="pinterest_exchange_failed",
                                     fields={"provider_code": provider_code(response)})
        scopes = [s for s in (grant.get("scope") or "").replace(" ", ",").split(",") if s]
        body = await profile(client, grant["access_token"])
    if not body.get("id"):
        raise CodedHTTPException(400, detail="Connect Pinterest again.", code="pinterest_exchange_failed")
    connection = upsert_connection(
        db, user_id, "pinterest", platform_user_id=str(body["id"]), username=body.get("username"),
        display_name=body.get("business_name") or body.get("username"), avatar_url=body.get("profile_image"),
        followers_count=body.get("follower_count"), access_token=grant["access_token"],
        refresh_token=grant.get("refresh_token"), expires_in=int(grant.get("expires_in") or 0) or None,
        granted=scopes or list(SCOPES),
        auth_meta={"refresh_expires_at": refresh_expiry(grant), "api_base": api_base()},
    )
    apply_profile(connection, body)
    db.commit()
    oauth_attempts.mark_exchanged()
    return connection


async def usable_token(db, connection) -> str:
    """The account's access token, refreshed when due; 401 (reconnect) when the
    grant is dead. No transaction stays open past this call."""
    from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh

    if not await ensure_pinterest_token_fresh(connection, db):
        raise CodedHTTPException(401, detail="Pinterest no longer accepts this account's sign-in. Reconnect Pinterest.",
                                 code="pinterest_auth_failed")
    token = connection.access_token
    db.commit()
    return token


def _board(item: dict) -> dict:
    return {"value": str(item["id"]), "label": item.get("name") or str(item["id"]),
            "detail": (item.get("privacy") or "").lower() or None}


async def list_boards(db, connection) -> list[dict]:
    """The account's boards (its own and group boards it may pin to), as choices."""
    if on_cloud(connection):
        return await asyncio.to_thread(cloud_choices.read, connection, "board_id")
    token = await usable_token(db, connection)
    boards: list[dict] = []
    bookmark = None
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for _page in range(BOARD_PAGES):
            params = {"page_size": BOARD_PAGE_SIZE, **({"bookmark": bookmark} if bookmark else {})}
            response = await client.get(f"{api_base()}/boards", headers=bearer(token), params=params)
            if response.status_code == 401:
                expire_dead_grant(db, connection, token)
            if response.status_code != 200:
                raise refused(response, what="the board list")
            body = response.json()
            boards.extend(_board(item) for item in body.get("items") or [] if item.get("id"))
            bookmark = body.get("bookmark")
            if not bookmark:
                break
    return boards


async def create_board(db, connection, name: str) -> dict:
    """A new public board on the account, as a choice."""
    if on_cloud(connection):
        return await asyncio.to_thread(cloud_choices.create, connection, "board_id", name)
    token = await usable_token(db, connection)
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(f"{api_base()}/boards", headers=bearer(token), json={"name": name})
    if response.status_code == 401:
        expire_dead_grant(db, connection, token)
    if response.status_code not in (200, 201):
        raise refused(response, what="the new board")
    return _board(response.json())
