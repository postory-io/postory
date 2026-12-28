"""Meta OAuth for Instagram (three ways) and Facebook Pages: authorize URL, state, token exchange, account listing.

One network ``instagram`` connects two ways (plan "…" 1):
``instagram_login`` (Instagram Login, graph.instagram.com, no Page needed) or
``facebook_login`` (Facebook Login; the account is the Instagram Business
account linked to a Page, its token the Page token, host graph.facebook.com).
Network ``facebook`` is Pages only, through the same Facebook dialog.

``unified_login`` stands in for ``instagram_login`` where the installation's Meta
app is too new to have it: Meta's dialog by a configuration (``instagram_config_id``)
signs in with Instagram or Facebook, no Page needed, and answers a system-user token
of the person's business portfolio (graph.facebook.com, the ``instagram_*`` permissions)
(https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started,
read 2026-12-28).

Both networks share one callback (``POST /api/accounts/meta/callback``): the
state names the network and the way, so it is consumed before any code is
spent — a local stack receives codes through the prod redirect URI, and a code
whose state this server never issued is refused untouched.

The flow on top (rows, the pick grant) is ``meta_connect.py``. Reference
(Graph v25.0): Meta's Facebook Login docs
(https://developers.facebook.com/docs/facebook-login/guides/advanced/manual-flow/)
and Instagram Login docs
(https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login).
"""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException

from app.config import settings
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors.meta_signed_request import META_CONNECT_NETWORKS
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

GRAPH_VERSION = "v25.0"
FACEBOOK_DIALOG_URL = f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth"
FACEBOOK_GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
INSTAGRAM_AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
INSTAGRAM_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
INSTAGRAM_GRAPH = "https://graph.instagram.com"

INSTAGRAM_LOGIN = "instagram_login"
FACEBOOK_LOGIN = "facebook_login"
UNIFIED_LOGIN = "unified_login"

# The minimum each tile asks (plan "…" 5; instagram_manage_contents lets a
# post made through Facebook Login be deleted, execution notes 2026-11-21).
INSTAGRAM_LOGIN_SCOPES: tuple[str, ...] = (
    "instagram_business_basic",
    "instagram_business_content_publish",
    "instagram_business_manage_comments",
    "instagram_business_manage_insights",
)
# What a post needs; the rest of a configuration's permissions show as each row's capabilities.
INSTAGRAM_UNIFIED_SCOPES: tuple[str, ...] = ("instagram_basic", "instagram_content_publish")
INSTAGRAM_FACEBOOK_SCOPES: tuple[str, ...] = (
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_comments",
    "instagram_manage_insights",
    "instagram_manage_contents",
    "pages_show_list",
    "pages_read_engagement",
    "business_management",
)
FACEBOOK_PAGE_SCOPES: tuple[str, ...] = (
    "pages_show_list",
    "pages_manage_posts",
    "pages_manage_engagement",
    "pages_read_engagement",
    "pages_read_user_content",
    "read_insights",
    "business_management",
)

META_STATE_PREFIX = "meta:oauth:state:"

#: Meta OAuth codes that end a token for good: 190 invalid/expired (the user
#: removed the app, changed their password, lost the Page role) and 102 session.
META_TERMINAL_OAUTH_CODES = (102, 190)

# Error codes the routes answer (the front branches on these, never on detail).
META_STATE_INVALID = "meta_state_invalid"
META_PERMISSIONS_DECLINED = "meta_permissions_declined"
META_NOT_PROFESSIONAL = "meta_not_professional"
META_EXCHANGE_FAILED = "meta_exchange_failed"
META_UNREACHABLE = "meta_unreachable"
META_NOT_CONFIGURED = "meta_not_configured"

_PAGE_FIELDS = "id,name,username,access_token,picture.type(large)"
_INSTAGRAM_FIELDS = "id,username,name,profile_picture_url,followers_count"
#: Listing pages stops here (100 a page): no account owns more.
_MAX_PAGES = 20


def scopes_for(network: str, variant: str) -> tuple[str, ...]:
    if network == "facebook":
        return FACEBOOK_PAGE_SCOPES
    return INSTAGRAM_LOGIN_SCOPES if variant == INSTAGRAM_LOGIN else INSTAGRAM_FACEBOOK_SCOPES


def instagram_login_way() -> str | None:
    """How "sign in with Instagram" runs on this installation: its Instagram Login app, else Unified Login by
    the Meta app's configuration; None with neither."""
    if settings.instagram_app_id and settings.instagram_app_secret:
        return INSTAGRAM_LOGIN
    if settings.meta_app_id and settings.meta_app_secret and settings.instagram_config_id:
        return UNIFIED_LOGIN
    return None


def redirect_uri_for(network: str) -> str:
    """Each network's own callback page (both Instagram ways share Instagram's)."""
    if network == "facebook":
        return settings.meta_redirect_uri_facebook
    return settings.meta_redirect_uri_instagram


def get_meta_auth_url(user_id: UUID | str, network: str, variant: str) -> dict:
    """The authorize URL for ``network`` (``instagram`` | ``facebook``) and way, bound to ``user_id``."""
    if network == "facebook":
        variant = FACEBOOK_LOGIN
    elif variant == INSTAGRAM_LOGIN:
        variant = instagram_login_way() or INSTAGRAM_LOGIN
    if not (settings.instagram_app_id if variant == INSTAGRAM_LOGIN else settings.meta_app_id):
        logger.error("Meta connect asked for %s/%s with no app id configured", network, variant)
        raise CodedHTTPException(
            503, detail="Connecting this network is not set up yet.", code=META_NOT_CONFIGURED
        )
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(
        META_STATE_PREFIX, user_id, {**attempt, "network": network, "variant": variant}
    )
    redirect_uri = redirect_uri_for(network)
    scopes = scopes_for(network, variant)
    if variant == INSTAGRAM_LOGIN:
        params = {
            "enable_fb_login": "0",
            "client_id": settings.instagram_app_id,
            "redirect_uri": redirect_uri,
            "scope": ",".join(scopes),
            "response_type": "code",
            "state": state,
        }
        url = f"{INSTAGRAM_AUTHORIZE_URL}?{urlencode(params)}"
    else:
        params = {
            "client_id": settings.meta_app_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
        }
        if variant == UNIFIED_LOGIN:
            params["config_id"] = settings.instagram_config_id
        elif settings.meta_login_config_id:
            # Facebook Login for Business: the configuration carries the permissions.
            params["config_id"] = settings.meta_login_config_id
            params["override_default_response_type"] = "true"
        else:
            params["scope"] = ",".join(scopes)
        url = f"{FACEBOOK_DIALOG_URL}?{urlencode(params)}"
    oauth_attempts.capture_started(attempt, platform=network, distinct_id=user_id)
    return {"auth_url": url, "state": state}


def consume_meta_state(user_id: UUID | str, state: str | None) -> dict:
    """Single-use consume of the state; ``{network, variant}``. 400 ``meta_state_invalid`` otherwise."""
    try:
        payload = consume_state(META_STATE_PREFIX, user_id, state)
    except HTTPException as exc:
        raise CodedHTTPException(
            400,
            detail="This connection link expired or was not started here. Please try connecting again.",
            code=META_STATE_INVALID,
        ) from exc
    network = payload.get("network")
    variant = payload.get("variant")
    if network not in META_CONNECT_NETWORKS or variant not in (INSTAGRAM_LOGIN, FACEBOOK_LOGIN, UNIFIED_LOGIN):
        raise CodedHTTPException(
            400,
            detail="This connection link expired or was not started here. Please try connecting again.",
            code=META_STATE_INVALID,
        )
    return {"network": network, "variant": variant}


def oauth_error_code(response: httpx.Response) -> int | None:
    """The Meta error code of a failed Graph response, if it names one."""
    if response.status_code == 200:
        return None
    try:
        code = (response.json().get("error") or {}).get("code")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, int) else None


def token_dead(response: httpx.Response) -> bool:
    """Whether a Graph answer proves the token it was called with is dead."""
    return oauth_error_code(response) in META_TERMINAL_OAUTH_CODES


def mark_token_dead(db, connection, *, error_code: int | None = None) -> None:
    """A Page or Instagram token Meta refused for good: ``token_status`` revoked.

    The connection-auth alert pass (``tasks/connection_auth_alerts.py``) reads
    that status and asks the owner to reconnect; nothing else changes.
    """
    connection.token_status = "revoked"
    db.commit()
    logger.warning(
        "Meta connection %s (%s) token is dead (OAuth code %s)",
        connection.id, connection.platform, error_code,
    )


def _exchange_failed() -> CodedHTTPException:
    oauth_attempts.note_failure(oauth_attempts.REASON_EXCHANGE_FAILED)
    return CodedHTTPException(
        400,
        detail="Meta did not accept this authorization. Please try connecting again.",
        code=META_EXCHANGE_FAILED,
    )


async def _request(client: httpx.AsyncClient, method: str, url: str, *, what: str, **kwargs) -> httpx.Response:
    """One Graph call, retrying a connection blip (the code is single-use)."""
    last_error: httpx.RequestError | None = None
    for attempt in range(3):
        if attempt:
            await asyncio.sleep(attempt)
        try:
            return await client.request(method, url, **kwargs)
        except httpx.RequestError as exc:
            last_error = exc
            logger.warning("%s network error (attempt %d/3): %r", what, attempt + 1, exc)
    logger.error("%s failed after 3 attempts: %r", what, last_error)
    raise CodedHTTPException(
        503, detail="Could not reach Meta. Please try connecting again.", code=META_UNREACHABLE
    )


def _json(response: httpx.Response, what: str) -> dict:
    if response.status_code != 200:
        logger.error(
            "%s failed (status=%d, meta code=%s)", what, response.status_code, oauth_error_code(response)
        )
        raise _exchange_failed()
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        logger.error("%s answered no JSON object", what)
        raise _exchange_failed()
    return body


def _permission_list(value) -> list[str]:
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    if isinstance(value, list):
        return [str(p) for p in value if p]
    return []


def missing_scopes(granted: list[str], required: tuple[str, ...]) -> list[str]:
    have = set(granted)
    return [scope for scope in required if scope not in have]


def refuse_declined(missing: list[str]) -> None:
    if missing:
        oauth_attempts.note_failure(oauth_attempts.REASON_REFUSED)
        raise CodedHTTPException(
            400,
            detail="Some permissions Postory needs were not allowed. Please connect again and allow them all.",
            code=META_PERMISSIONS_DECLINED,
            fields={"missing": missing},
        )


async def exchange_instagram_login(code: str) -> dict:
    """Instagram Login: code → short token → 60-day token → profile.

    Returns ``{access_token, expires_in, granted, profile}``; ``profile`` holds
    ``id`` (app-scoped, what Meta's deauthorize names) and ``user_id`` (the
    Instagram account id, the row's ``platform_user_id`` both ways).
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        short = _json(
            await _request(
                client, "POST", INSTAGRAM_TOKEN_URL, what="Instagram token exchange",
                data={
                    "client_id": settings.instagram_app_id,
                    "client_secret": settings.instagram_app_secret,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri_for("instagram"),
                    "code": code,
                },
            ),
            "Instagram token exchange",
        )
        # Answered flat, or wrapped in ``data: [ … ]``.
        if isinstance(short.get("data"), list) and short["data"]:
            short = short["data"][0]
        short_token = short.get("access_token")
        if not short_token:
            raise _exchange_failed()
        granted = _permission_list(short.get("permissions"))
        if granted:
            refuse_declined(missing_scopes(granted, INSTAGRAM_LOGIN_SCOPES))

        long = _json(
            await _request(
                client, "GET", f"{INSTAGRAM_GRAPH}/access_token", what="Instagram long-lived exchange",
                params={
                    "grant_type": "ig_exchange_token",
                    "client_secret": settings.instagram_app_secret,
                    "access_token": short_token,
                },
            ),
            "Instagram long-lived exchange",
        )
        access_token = long.get("access_token")
        if not access_token:
            raise _exchange_failed()
        profile = _json(
            await _request(
                client, "GET", f"{INSTAGRAM_GRAPH}/{GRAPH_VERSION}/me", what="Instagram profile",
                params={
                    "fields": "id,user_id,username,name,profile_picture_url,account_type,followers_count",
                    "access_token": access_token,
                },
            ),
            "Instagram profile",
        )
    if not profile.get("user_id") and not profile.get("id"):
        raise _exchange_failed()
    oauth_attempts.mark_exchanged()
    return {
        "access_token": access_token,
        "expires_in": int(long.get("expires_in") or 5184000),
        "granted": granted or list(INSTAGRAM_LOGIN_SCOPES),
        "profile": profile,
    }


async def exchange_unified_login(code: str) -> dict:
    """Unified Login: code → system-user token → what it grants → the accounts shared.

    Returns ``{access_token, expires_in, granted, meta_user_id, accounts}``: one token for every account,
    ``expires_in`` None where the configuration's token never expires."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        token = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/oauth/access_token", what="Instagram unified token exchange",
                params={
                    "client_id": settings.meta_app_id,
                    "client_secret": settings.meta_app_secret,
                    "redirect_uri": redirect_uri_for("instagram"),
                    "code": code,
                },
            ),
            "Instagram unified token exchange",
        ).get("access_token")
        if not token:
            raise _exchange_failed()
        facts = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/debug_token", what="Instagram unified token facts",
                params={"input_token": token, "access_token": f"{settings.meta_app_id}|{settings.meta_app_secret}"},
            ),
            "Instagram unified token facts",
        ).get("data") or {}
        granted = _permission_list(facts.get("scopes"))
        refuse_declined(missing_scopes(granted, INSTAGRAM_UNIFIED_SCOPES))
        accounts = await _paginate(
            client, f"{FACEBOOK_GRAPH}/me/assigned_instagram_accounts",
            {"fields": _INSTAGRAM_FIELDS, "limit": 100, "access_token": token}, "Instagram shared accounts",
        )
    oauth_attempts.mark_exchanged()
    expires_at = facts.get("expires_at") or 0
    return {
        "access_token": token,
        "expires_in": max(1, int(expires_at - time.time())) if expires_at else None,
        "granted": granted,
        "meta_user_id": facts.get("user_id"),
        "accounts": accounts,
    }


async def exchange_facebook_login(code: str, network: str, variant: str) -> dict:
    """Facebook Login: code → short user token → long-lived user token → granted permissions.

    Refuses ``meta_permissions_declined`` naming each required permission not
    granted. Returns ``{user_token, granted, meta_user_id}``.
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        short = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/oauth/access_token", what="Facebook token exchange",
                params={
                    "client_id": settings.meta_app_id,
                    "client_secret": settings.meta_app_secret,
                    "redirect_uri": redirect_uri_for(network),
                    "code": code,
                },
            ),
            "Facebook token exchange",
        )
        if not short.get("access_token"):
            raise _exchange_failed()
        long = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/oauth/access_token", what="Facebook long-lived exchange",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": settings.meta_app_id,
                    "client_secret": settings.meta_app_secret,
                    "fb_exchange_token": short["access_token"],
                },
            ),
            "Facebook long-lived exchange",
        )
        user_token = long.get("access_token")
        if not user_token:
            raise _exchange_failed()
        permissions = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/me/permissions", what="Facebook permissions",
                params={"access_token": user_token},
            ),
            "Facebook permissions",
        )
        me = _json(
            await _request(
                client, "GET", f"{FACEBOOK_GRAPH}/me", what="Facebook profile",
                params={"fields": "id", "access_token": user_token},
            ),
            "Facebook profile",
        )
    oauth_attempts.mark_exchanged()
    granted = [
        row.get("permission")
        for row in permissions.get("data") or []
        if isinstance(row, dict) and row.get("status") == "granted" and row.get("permission")
    ]
    refuse_declined(missing_scopes(granted, scopes_for(network, variant)))
    return {"user_token": user_token, "granted": granted, "meta_user_id": me.get("id")}


def _page(raw: dict) -> dict:
    picture = ((raw.get("picture") or {}).get("data") or {}).get("url")
    return {
        "id": str(raw["id"]),
        "name": raw.get("name"),
        "username": raw.get("username"),
        "picture_url": picture,
        "access_token": raw.get("access_token"),
        "instagram": raw.get("instagram_business_account"),
    }


async def _paginate(client: httpx.AsyncClient, url: str, params: dict | None, what: str) -> list[dict]:
    rows: list[dict] = []
    for _ in range(_MAX_PAGES):
        response = await _request(client, "GET", url, what=what, params=params)
        if response.status_code != 200:
            logger.warning("%s failed (status=%d, meta code=%s)", what, response.status_code, oauth_error_code(response))
            break
        try:
            body = response.json()
        except ValueError:
            break
        if not isinstance(body, dict):
            break
        rows.extend(r for r in body.get("data") or [] if isinstance(r, dict) and r.get("id"))
        nxt = (body.get("paging") or {}).get("next")
        # The next page link carries the token itself; follow only Meta's own host.
        if not isinstance(nxt, str) or not nxt.startswith("https://graph.facebook.com/"):
            break
        url, params = nxt, None
    return rows


async def list_pages(user_token: str, *, with_instagram: bool) -> list[dict]:
    """Every Page the user granted: ``/me/accounts`` plus their businesses' owned and client Pages.

    One entry per Page id; a Page listed through a business where the user has
    no role comes without a Page token, and a listing that has one wins.
    """
    fields = _PAGE_FIELDS + (f",instagram_business_account{{{_INSTAGRAM_FIELDS}}}" if with_instagram else "")
    pages: dict[str, dict] = {}

    def add(raw: dict) -> None:
        page = _page(raw)
        held = pages.get(page["id"])
        if held is None or (not held["access_token"] and page["access_token"]):
            pages[page["id"]] = page

    async with httpx.AsyncClient(timeout=15.0) as client:
        for raw in await _paginate(
            client, f"{FACEBOOK_GRAPH}/me/accounts",
            {"fields": fields, "limit": 100, "access_token": user_token}, "Facebook /me/accounts",
        ):
            add(raw)
        businesses = await _paginate(
            client, f"{FACEBOOK_GRAPH}/me/businesses",
            {"fields": "id", "limit": 100, "access_token": user_token}, "Facebook /me/businesses",
        )
        for business in businesses:
            for edge in ("owned_pages", "client_pages"):
                for raw in await _paginate(
                    client, f"{FACEBOOK_GRAPH}/{business['id']}/{edge}",
                    {"fields": fields, "limit": 100, "access_token": user_token}, f"Facebook business {edge}",
                ):
                    add(raw)
    return list(pages.values())
