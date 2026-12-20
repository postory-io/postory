"""Google Business Profile: OAuth, the location pick, local posts, delete, revoke.

The calls, as Google documents them (read 2026-11-24):

- consent: ``accounts.google.com/o/oauth2/v2/auth``, scope ``business.manage``,
  ``access_type=offline`` and ``prompt=consent`` (a refresh token every time);
  the code at ``oauth2.googleapis.com/token``; ``revoke`` there too.
- accounts: ``mybusinessaccountmanagement.googleapis.com/v1/accounts`` (20 a page);
- locations: ``mybusinessbusinessinformation.googleapis.com/v1/{account}/locations``,
  ``readMask`` required, 100 a page; a location's ``name`` is ``locations/{id}``;
- local posts (v4): ``mybusiness.googleapis.com/v4/{account}/{location}/localPosts``
  create and list; ``DELETE /v4/{post name}``.

One consent may reach several locations: one location connects at once, more
are held in a pick grant (``meta_connect.store_grant``: encrypted, 15 minutes)
for ``POST /google_business/select``. Google's revoke ends Postory's whole
access for that Google account, every refresh token of it, so each row keeps a
``consent`` key in ``platform_auth_meta`` — the Google account id (``sub`` of
the ID token ``openid`` brings), else the grant's own id — and a disconnect
revokes only once no row of that key is left; a dead grant marks them all.

Refusals are read from Google's ``error.status`` and the ``ErrorInfo``
``reason``, never its prose. Until Google grants the project the
Business Profile APIs, every call answers quota 0 (429 ``RESOURCE_EXHAUSTED``)
or 403 ``SERVICE_DISABLED``: ``google_business_api_unavailable``.

**No duplicate on retry.** ``localPosts.create`` takes no request id, so a send
with a delivery row keeps a journal in Redis (``instagram_publish.remember``):
``sent_at`` just before the create, the result once Google answers. A retry
with a result returns it; one with only ``sent_at`` (the answer was lost) lists
the location's posts first and returns the one with our text made since then;
a list that fails is a retryable 502, never a second post.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import google_oauth
from app.services.networks import deletion

logger = logging.getLogger(__name__)

PLATFORM = "google_business"
SCOPE = "https://www.googleapis.com/auth/business.manage"
AUTHORIZE_URL = google_oauth.AUTHORIZE_URL
TOKEN_URL = google_oauth.TOKEN_URL
REVOKE_URL = google_oauth.REVOKE_URL
ACCOUNTS_URL = "https://mybusinessaccountmanagement.googleapis.com/v1/accounts"
INFO_API = "https://mybusinessbusinessinformation.googleapis.com/v1"
POSTS_API = "https://mybusiness.googleapis.com/v4"
LOCATION_READ_MASK = "name,title,storefrontAddress,metadata"

STATE_PREFIX = "gbp:oauth:state:"
JOURNAL_PREFIX = "gbp:send:"
#: Listing stops here: 10 pages of accounts (200) and of each one's locations (1,000).
_MAX_PAGES = 10
#: How far before ``sent_at`` a found post may be dated (clock skew).
_LOOKBACK_SECONDS = 120

# The codes the routes answer (the front branches on these, never on detail).
NOT_CONFIGURED = "google_business_not_configured"
STATE_INVALID = "google_business_state_invalid"
EXCHANGE_FAILED = "google_business_exchange_failed"
PERMISSIONS_DECLINED = "google_business_permissions_declined"
API_UNAVAILABLE = "google_business_api_unavailable"
CANDIDATE_UNKNOWN = "google_business_candidate_unknown"
REQUEST_FAILED = "google_business_request_failed"
DECLINED = "google_business_declined"

#: ``ErrorInfo.reason`` values that say the project has no Business Profile
#: API access yet (not this account's fault): the API is off, or quota 0.
_API_OFF_REASONS = frozenset({"SERVICE_DISABLED", "API_DISABLED", "ACCESS_NOT_CONFIGURED", "RATE_LIMIT_EXCEEDED"})
#: Token answers that end a refresh token for good (RFC 6749 §5.2).
DEAD_GRANT_ERRORS = google_oauth.DEAD_GRANT_ERRORS


# --------------------------------------------------------------------------- #
# Client, consent, token
# --------------------------------------------------------------------------- #


def credentials() -> dict[str, str]:
    """Its own OAuth client, else the sign-in one; neither: 503."""
    client_id = settings.google_business_client_id or settings.google_oauth_client_id
    secret = settings.google_business_client_secret or settings.google_oauth_client_secret
    if not client_id or not secret:
        raise CodedHTTPException(503, detail="Connecting Google Business Profile is not set up yet.",
                                 code=NOT_CONFIGURED)
    return {"client_id": client_id, "client_secret": secret}


def _declined(missing: list[str]) -> CodedHTTPException:
    return CodedHTTPException(
        400, detail="Postory needs access to manage your Business Profile. Connect again and allow it.",
        code=PERMISSIONS_DECLINED, fields={"missing": missing},
    )


GOOGLE = google_oauth.GoogleConnect(
    platform=PLATFORM, scopes=(SCOPE,), credentials=credentials,
    redirect_uri=lambda: settings.google_business_redirect_uri, state_prefix=STATE_PREFIX,
    state_invalid=STATE_INVALID, exchange_failed=EXCHANGE_FAILED, declined=_declined,
)


def auth_url(user_id) -> dict:
    return GOOGLE.auth_url(user_id)


def _consume(user_id, state: str) -> None:
    GOOGLE.consume(user_id, state)


async def exchange_code(client: httpx.AsyncClient, code: str) -> dict:
    """The code's grant: ``access_token``, ``refresh_token``, ``expires_in``, ``scopes``, ``consent``."""
    return await GOOGLE.exchange_code(client, code)


def consent_rows(db: Session, consent: str | None, user_id=None) -> list[SocialConnection]:
    """The rows of one Google account's consent (they share its fate at Google)."""
    return GOOGLE.consent_rows(db, consent, user_id)


# --------------------------------------------------------------------------- #
# Google's error answers
# --------------------------------------------------------------------------- #


def error_info(response: httpx.Response) -> tuple[str | None, str | None]:
    """``(error.status, ErrorInfo.reason)`` of a failed Google API answer."""
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(error, dict):
        return None, None
    reason = next((d.get("reason") for d in error.get("details") or []
                   if isinstance(d, dict) and str(d.get("@type", "")).endswith("google.rpc.ErrorInfo")), None)
    return error.get("status"), reason


def api_off(response: httpx.Response) -> bool:
    """Whether Google refused because the project lacks Business Profile API access."""
    status_name, reason = error_info(response)
    return reason in _API_OFF_REASONS or (response.status_code == 429 and status_name == "RESOURCE_EXHAUSTED")


def _api_unavailable() -> CodedHTTPException:
    return CodedHTTPException(
        503, detail="Google hasn't opened Business Profile access for Postory yet. Try again later.",
        code=API_UNAVAILABLE,
    )


def _refusal(response: httpx.Response, what: str) -> CodedHTTPException:
    """A failed call as the publisher reads it: 401/403 reconnect, 404 gone, 4xx
    terminal, 5xx retried. ``what``: the sentence the user reads."""
    status_name, reason = error_info(response)
    fields = {"provider_status": status_name, "provider_reason": reason, "http_status": response.status_code}
    if api_off(response):
        # Never retried, never "reconnect": the project waits on Google's grant.
        return CodedHTTPException(429 if response.status_code == 429 else 422,
                                  detail="Google hasn't opened Business Profile access for Postory yet.",
                                  code=API_UNAVAILABLE, fields=fields)
    if response.status_code == 401:
        return CodedHTTPException(401, detail="Google no longer accepts this sign-in. Reconnect Google Business Profile.",
                                  code=REQUEST_FAILED, fields=fields)
    if response.status_code == 403:
        return CodedHTTPException(403, detail="This Google account can no longer manage the location. Reconnect it.",
                                  code=REQUEST_FAILED, fields=fields)
    if response.status_code == 404:
        return CodedHTTPException(404, detail="Google no longer has this business location.",
                                  code=DECLINED, fields=fields)
    if response.status_code == 429:
        return CodedHTTPException(429, detail="Google's rate limit was reached. Try again later.",
                                  code=REQUEST_FAILED, fields=fields)
    if 400 <= response.status_code < 500:
        return CodedHTTPException(422, detail=what, code=DECLINED, fields=fields)
    return CodedHTTPException(502, detail="Google did not answer. Postory tries again.", code=REQUEST_FAILED,
                              fields=fields)


def expire_if_dead(db: Session, connection: SocialConnection, token: str, response: httpx.Response) -> None:
    """A 401 on the token the call sent: the row is marked expired (the reconnect
    alert reads it), unless a refresh replaced the token meanwhile."""
    if response.status_code != 401:
        return
    db.refresh(connection, with_for_update=True)
    if connection.access_token == token:
        connection.token_status = "expired"
    db.commit()


# --------------------------------------------------------------------------- #
# Accounts and locations
# --------------------------------------------------------------------------- #


async def _pages(client: httpx.AsyncClient, url: str, token: str, key: str, params: dict) -> list[dict]:
    out: list[dict] = []
    page_token = None
    for _ in range(_MAX_PAGES):
        query = {**params, **({"pageToken": page_token} if page_token else {})}
        response = await client.get(url, params=query, headers={"Authorization": f"Bearer {token}"})
        if not response.is_success:
            if api_off(response):
                raise _api_unavailable()
            status_name, reason = error_info(response)
            raise CodedHTTPException(502, detail="Google did not list your business locations. Try again.",
                                     code=REQUEST_FAILED, fields={"http_status": response.status_code,
                                                                  "provider_status": status_name,
                                                                  "provider_reason": reason})
        body = response.json()
        out.extend(body.get(key) or [])
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    return out


def address_line(address: dict | None) -> str | None:
    a = address or {}
    parts = [*(a.get("addressLines") or []), a.get("locality"), a.get("administrativeArea"), a.get("postalCode")]
    return ", ".join(p for p in parts if p) or None


async def list_locations(client: httpx.AsyncClient, token: str) -> list[dict]:
    """Every location the consent reaches, as a pick candidate (one per location)."""
    candidates: dict[str, dict] = {}
    for account in await _pages(client, ACCOUNTS_URL, token, "accounts", {"pageSize": 20}):
        account_name = account.get("name")
        if not account_name:
            continue
        for location in await _pages(client, f"{INFO_API}/{account_name}/locations", token, "locations",
                                     {"pageSize": 100, "readMask": LOCATION_READ_MASK}):
            name = location.get("name")
            if not name or name in candidates:
                continue
            metadata = location.get("metadata") or {}
            candidates[name] = {
                "id": name, "name": location.get("title") or name,
                "address": address_line(location.get("storefrontAddress")),
                "account": account_name, "account_name": account.get("accountName"),
                "maps_uri": metadata.get("mapsUri"), "place_id": metadata.get("placeId"),
            }
    return list(candidates.values())


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #


def _connect(db: Session, user_id, candidate: dict, grant: dict) -> SocialConnection:
    from app.services.connectors.meta_connect import upsert_connection

    return upsert_connection(
        db, user_id, PLATFORM,
        platform_user_id=candidate["id"], username=candidate["name"], display_name=candidate["name"],
        avatar_url=None, followers_count=None,
        access_token=grant["access_token"], refresh_token=grant["refresh_token"],
        expires_in=grant["expires_in"], granted=grant["scopes"],
        auth_meta={
            "consent": grant["consent"], "account": candidate["account"],
            "account_name": candidate.get("account_name"), "address": candidate.get("address"),
            "maps_uri": candidate.get("maps_uri"), "place_id": candidate.get("place_id"),
        },
    )


def public_candidates(db: Session, user_id, candidates: list[dict]) -> list[dict]:
    """Candidates without tokens, each flagged when this user already has it connected."""
    ids = [c["id"] for c in candidates]
    connected = {
        pid for (pid,) in db.query(SocialConnection.platform_user_id).filter(
            SocialConnection.user_id == user_id, SocialConnection.platform == PLATFORM,
            SocialConnection.platform_user_id.in_(ids),
        ).all()
    } if ids else set()
    db.commit()
    return [{"id": c["id"], "name": c["name"], "address": c.get("address"),
             "already_connected": c["id"] in connected} for c in candidates]


async def complete_callback(db: Session, user, code: str, state: str) -> dict:
    """``{status: connected, connections}`` or ``{status: select, grant_id, candidates}``."""
    from app.services.connectors.meta_connect import store_grant

    _consume(user.id, state)
    db.commit()  # no transaction open across Google's calls
    async with httpx.AsyncClient(timeout=20) as client:
        grant = await exchange_code(client, code)
        oauth_attempts.mark_exchanged()
        candidates = await list_locations(client, grant["access_token"])
    if len(candidates) == 1:
        return {"status": "connected", "connections": [_connect(db, user.id, candidates[0], grant)]}
    result: dict[str, Any] = {"status": "select", "grant_id": None,
                              "candidates": public_candidates(db, user.id, candidates)}
    if candidates:
        result["grant_id"] = store_grant(user.id, {
            "network": PLATFORM, **grant, "candidates": candidates, "attempt": oauth_attempts.current(),
        })
    return result


def select_candidates(db: Session, user, grant_id: str, ids: list[str]) -> tuple[list[SocialConnection], dict]:
    """Connect the picked locations; the grant is spent once all are connected."""
    from app.services.connectors.meta_connect import drop_grant, load_grant

    grant = load_grant(user.id, grant_id)
    if grant.get("network") != PLATFORM:
        raise CodedHTTPException(400, detail="This choice expired. Please connect again.", code=STATE_INVALID)
    by_id = {c["id"]: c for c in grant.get("candidates") or []}
    picked = list(dict.fromkeys(ids))
    unknown = [i for i in picked if i not in by_id]
    if unknown:
        raise CodedHTTPException(400, detail="That location is not in this choice. Please connect again.",
                                 code=CANDIDATE_UNKNOWN, fields={"ids": unknown})
    connections = [_connect(db, user.id, by_id[i], grant) for i in picked]
    drop_grant(grant_id)
    return connections, grant.get("attempt") or {}


def location_path(connection: SocialConnection) -> str:
    """The v4 parent of a location's posts: ``accounts/{a}/locations/{l}``."""
    meta = json.loads(connection.platform_auth_meta or "{}")
    return f"{meta.get('account')}/{connection.platform_user_id}"


# --------------------------------------------------------------------------- #
# A local post
# --------------------------------------------------------------------------- #

_TOPIC = {"update": "STANDARD", "event": "EVENT", "offer": "OFFER"}


def _date_time(value: str) -> tuple[dict, dict]:
    moment = datetime.strptime(value, "%Y-%m-%dT%H:%M")
    return ({"year": moment.year, "month": moment.month, "day": moment.day},
            {"hours": moment.hour, "minutes": moment.minute, "seconds": 0, "nanos": 0})


def local_post_body(text: str, options: Any, photo_url: str | None) -> dict:
    """The v4 ``LocalPost`` for ``options`` (``GoogleBusinessSettings``).

    ``languageCode`` is left out: Google detects it (every documented example
    sends a fixed ``en-US``, which would mislabel any other language)."""
    kind = options.post_type
    body: dict[str, Any] = {"summary": text, "topicType": _TOPIC[kind]}
    if photo_url:
        body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": photo_url}]
    if kind in ("event", "offer"):
        start_date, start_time = _date_time(options.event_start)
        end_date, end_time = _date_time(options.event_end)
        body["event"] = {"title": options.event_title, "schedule": {
            "startDate": start_date, "startTime": start_time, "endDate": end_date, "endTime": end_time}}
    if kind == "offer":
        offer = {"couponCode": options.offer_coupon_code, "redeemOnlineUrl": options.offer_redeem_url,
                 "termsConditions": options.offer_terms}
        if any(offer.values()):
            body["offer"] = {k: v for k, v in offer.items() if v}
    elif options.call_to_action != "NONE":
        # "This field should be left unset for Call CTA."
        action = {"actionType": options.call_to_action}
        if options.call_to_action != "CALL":
            action["url"] = options.call_to_action_url
        body["callToAction"] = action
    return body


def settings_problem(options: Any) -> str | None:
    """Why ``options`` cannot go out as a local post (an issue code), or None."""
    if options.post_type in ("event", "offer"):
        if not options.event_title:
            return "event_title_required"
        if not options.event_start or not options.event_end:
            return "event_schedule_required"
        if options.event_end <= options.event_start:  # one fixed-width format orders as text
            return "event_end_before_start"
    # The button shows on an update and an event (an offer ignores it); a link button needs its link.
    if options.post_type != "offer" and options.call_to_action not in ("NONE", "CALL") and not options.call_to_action_url:
        return "call_to_action_url_required"
    return None


SETTINGS_PROBLEM_TEXT = {
    "event_title_required": "Google Business Profile events and offers need a title.",
    "event_schedule_required": "Google Business Profile events and offers need a start and an end.",
    "event_end_before_start": "A Google Business Profile event or offer must end after it starts.",
    "call_to_action_url_required": "This Google Business Profile button needs a link.",
}


def _created(value: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _result(post: dict) -> dict:
    return {"post_id": post.get("name"), "permalink": post.get("searchUrl")}


async def _find_sent(client: httpx.AsyncClient, parent: str, token: str, since: float, text: str) -> dict | None:
    """The location's post a lost create made: our text, made since ``since``.
    Unknown is not absent: a failed list is a retryable 502."""
    try:
        response = await client.get(f"{POSTS_API}/{parent}/localPosts", params={"pageSize": 100},
                                    headers={"Authorization": f"Bearer {token}"})
        posts = (response.json().get("localPosts") or []) if response.is_success else None
    except (httpx.HTTPError, ValueError):
        posts = None
    if posts is None:
        logger.warning("Google Business Profile: the lookup of an earlier send failed; not sending twice")
        raise HTTPException(502, detail="Google did not say whether the earlier send landed. "
                                        "Postory checks again before sending it twice.")
    for post in posts:
        created = _created(post.get("createTime"))
        if (post.get("summary") or "") == text and (created is None or created >= since):
            return _result(post)
    return None


async def publish_local_post(db: Session, req: Any, options: Any) -> dict:
    """Publish ``req`` (part 1; there are no others) as one local post:
    ``{"post_id": <post name>, "permalink": <searchUrl>}``."""
    from app.services.connection_token_preflight import require_fresh_connection_token
    from app.services.connectors.instagram_publish import content_digest, part_in_flight, recall, remember
    from app.services.networks.google_business import PROVIDER
    from app.services.publish.media_selection import load_publish_media
    from app.services.r2_storage import generate_presigned_get_url

    if not req.is_root:
        raise HTTPException(400, detail="A Google Business Profile post is one part; it takes no replies.")
    text = req.text or ""
    if len(text) > PROVIDER.text.limit:
        raise HTTPException(400, detail="Text exceeds Google Business Profile's 1,500 character limit")
    if not text.strip():
        raise HTTPException(400, detail="A Google Business Profile post needs text.")
    problem = settings_problem(options)
    if problem:
        raise CodedHTTPException(400, detail=SETTINGS_PROBLEM_TEXT[problem], code=problem)
    connection = db.query(SocialConnection).filter(
        SocialConnection.id == req.connection_id, SocialConnection.user_id == req.user_id,
        SocialConnection.platform == PLATFORM,
    ).first()
    if connection is None:
        raise HTTPException(404, detail="No Google Business Profile location connected. Connect it first.")
    await require_fresh_connection_token(db, connection, action="Google Business Profile post")
    media = load_publish_media(db, req.user_id, post_id=req.post_id, **req.media_kwargs())
    if any(m.media_type == "video" for m in media) or len(media) > 1:
        raise HTTPException(400, detail="A Google Business Profile post carries one photo, no video.")
    photo_url = generate_presigned_get_url(media[0].r2_key) if media else None
    token, parent = connection.access_token, location_path(connection)
    part, _earlier = part_in_flight(db, connection.id, post_id=req.post_id)
    if part is not None:
        part = f"{part}:{content_digest(text=text, options=options, media=[m.id for m in media])}"
    if req.finish_prepare is not None:
        req.finish_prepare()
    else:
        db.commit()  # no transaction stays open across Google's calls

    journal = recall(part, JOURNAL_PREFIX)
    if journal.get("result"):
        logger.info("Google Business Profile: part %s already went out as %s", part, journal["result"]["post_id"])
        return journal["result"]
    body = local_post_body(text, options, photo_url)
    async with httpx.AsyncClient(timeout=30) as client:
        if journal.get("sent_at"):
            found = await _find_sent(client, parent, token, float(journal["sent_at"]) - _LOOKBACK_SECONDS, text)
            if found is not None:
                remember(part, {"result": found}, JOURNAL_PREFIX)
                return found
        remember(part, {"sent_at": time.time()}, JOURNAL_PREFIX)
        response = await client.post(f"{POSTS_API}/{parent}/localPosts", json=body,
                                     headers={"Authorization": f"Bearer {token}"})
    if not response.is_success:
        remember(part, {}, JOURNAL_PREFIX)  # Google answered: nothing was made
        expire_if_dead(db, connection, token, response)
        raise _refusal(response, "Google Business Profile refused the post.")
    result = _result(response.json())
    remember(part, {"result": result}, JOURNAL_PREFIX)
    return result


async def delete_local_post(db: Session, connection: SocialConnection, post_name: str) -> str:
    """``DELETE /v4/{post name}``: ``deletion.DELETED`` or ``ALREADY_GONE``, else ``DeleteFailed``."""
    from app.services.connection_token_preflight import require_fresh_connection_token

    try:
        await require_fresh_connection_token(db, connection, action="delete")
    except HTTPException as exc:
        code = deletion.PLATFORM_ERROR if exc.status_code >= 500 else deletion.AUTH
        raise deletion.DeleteFailed(code, "Google Business Profile authorization expired") from exc
    token = connection.access_token
    db.commit()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.delete(f"{POSTS_API}/{post_name}", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Google unreachable: {type(exc).__name__}") from exc
    if response.is_success:
        return deletion.DELETED
    if response.status_code == 404:
        return deletion.ALREADY_GONE
    if response.status_code == 401:
        expire_if_dead(db, connection, token, response)
        raise deletion.DeleteFailed(deletion.AUTH, "Google answered 401")
    if response.status_code == 429 and not api_off(response):
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "Google answered 429")
    if response.status_code == 403 and not api_off(response):
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "Google answered 403")
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Google answered {response.status_code}")


# --------------------------------------------------------------------------- #
# Revoke (connector_revoke)
# --------------------------------------------------------------------------- #


def revoke_if_last(platform_auth_meta: str | None, refresh_token: str | None, timeout: float) -> None:
    """Revoke a deleted row's token once no row of the same Google account's
    consent is left (``google_oauth.GoogleConnect.revoke_if_last``)."""
    GOOGLE.revoke_if_last(platform_auth_meta, refresh_token, timeout)
