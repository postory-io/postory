"""TikTok Login Kit and Display API. The scope response controls every optional profile field."""
from datetime import datetime, timedelta, timezone
import json
from urllib.parse import urlencode

import httpx

from app.config import settings
from app.services import oauth_attempts
from app.services import publish_failure_codes as codes
from app.services.coded_http_error import CodedHTTPException
from app.services.oauth_state import consume_state, issue_state

API = "https://open.tiktokapis.com/v2"
SCOPES = ("user.info.basic", "user.info.profile", "user.info.stats", "video.list", "video.publish", "video.upload")
PROFILE_FIELDS = {
    "user.info.basic": ("open_id", "display_name", "avatar_url"),
    "user.info.profile": ("username", "bio_description", "profile_deep_link", "profile_web_link"),
    "user.info.stats": ("follower_count", "following_count", "likes_count", "video_count"),
}


def credentials(*, sandbox: bool) -> dict:
    key = settings.tiktok_sandbox_client_key if sandbox else settings.tiktok_client_key
    secret = settings.tiktok_sandbox_client_secret if sandbox else settings.tiktok_client_secret
    if not key or not secret:
        raise CodedHTTPException(503, detail="TikTok connection is unavailable.", code="tiktok_not_configured")
    return {"client_key": key, "client_secret": secret}


def auth_url(user_id) -> dict:
    sandbox = settings.tiktok_use_sandbox
    key = credentials(sandbox=sandbox)["client_key"]
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state("tiktok:state:", user_id, {**attempt, "sandbox": sandbox})
    query = urlencode({"client_key": key, "scope": ",".join(SCOPES), "response_type": "code",
                       "state": state, "redirect_uri": settings.tiktok_redirect_uri})
    oauth_attempts.capture_started(attempt, platform="tiktok", distinct_id=user_id)
    return {"auth_url": "https://www.tiktok.com/v2/auth/authorize/?" + query, "state": state}


def provider_error(response):
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error.get("code") if isinstance(error, dict) else error


#: TikTok's fixed codes — an init refusal's ``error.code`` or a FAILED transfer's
#: ``fail_reason`` — by why it refused (the code, never its message).
TIKTOK_REASONS = {
    "spam_risk_too_many_posts": codes.TIKTOK_POSTING_LIMIT,
    "reached_active_user_cap": codes.TIKTOK_POSTING_LIMIT,
    "spam_risk_too_many_pending_share": codes.TIKTOK_POSTING_LIMIT,
    "spam_risk_user_banned_from_posting": codes.TIKTOK_ACCOUNT_BANNED,
    "privacy_level_option_mismatch": codes.TIKTOK_PRIVACY_CHANGED,
    "unaudited_client_can_only_post_to_private_accounts": codes.TIKTOK_PRIVATE_ACCOUNT_REQUIRED,
    "file_format_check_failed": codes.TIKTOK_FILE_FORMAT,
    "duration_check_failed": codes.TIKTOK_DURATION,
    "frame_rate_check_failed": codes.TIKTOK_FRAME_RATE,
    "picture_size_check_failed": codes.TIKTOK_PHOTO_SIZE,
    "video_pull_failed": codes.TIKTOK_MEDIA_DOWNLOAD,
    "photo_pull_failed": codes.TIKTOK_MEDIA_DOWNLOAD,
    "url_ownership_unverified": codes.TIKTOK_MEDIA_DOWNLOAD,
    "spam_risk_text": codes.TIKTOK_SPAM_TEXT,
    "spam_risk": codes.TIKTOK_SPAM_TEXT,
    "app_version_check_failed": codes.TIKTOK_APP_UPDATE,
    "publish_cancelled": codes.TIKTOK_CANCELLED,
}
#: The grant is gone: the user reconnects (the publisher's auth path).
AUTH_CODES = frozenset({"access_token_invalid", "scope_not_authorized", "auth_removed"})
#: TikTok's codes that say the stored grant itself is dead (an HTTP answer's
#: ``error.code`` or a FAILED transfer's ``fail_reason``): the connection is
#: marked expired, so Channels, the reconnect alert (``connection_auth_alerts``)
#: and the next Schedule see it, as for X and Threads.
DEAD_GRANT_CODES = frozenset({"access_token_invalid", "auth_removed"})
#: creator_info's refusals that mean this creator cannot post right now.
CREATOR_CANNOT_POST = frozenset({
    "spam_risk_too_many_posts", "spam_risk_user_banned_from_posting", "reached_active_user_cap",
})


def declined(code):
    """The terminal refusal for TikTok's fixed ``code``: auth → 401 (reconnect),
    its rate limit → 429, any other → 422 with the reason it maps to (None:
    unknown, the generic client error)."""
    fields = {"provider_code": code}
    if code in AUTH_CODES:
        return CodedHTTPException(401, detail="TikTok no longer accepts this account's sign-in. Reconnect TikTok.",
                                  code="tiktok_request_failed", fields=fields)
    if code == "rate_limit_exceeded":
        return CodedHTTPException(429, detail="TikTok's rate limit was reached. Try again later.",
                                  code="tiktok_request_failed", fields=fields)
    reason = TIKTOK_REASONS.get(code)
    exc = CodedHTTPException(422, detail=codes.MEDIA_REASON_TEXT.get(reason) or "TikTok declined this post.",
                             code="tiktok_declined", fields=fields)
    return codes.with_media_reason(exc, reason)


def refusal(response):
    """TikTok's explicit refusal — a 4xx naming its error code — as a terminal
    exception, or None (a 5xx or an answer with no code is ambiguous)."""
    code = provider_error(response)
    if 400 <= response.status_code < 500 and isinstance(code, str) and code and code != "ok":
        return declined(code)
    return None


def expire_dead_grant(db, connection, token, code):
    """Mark ``connection`` expired when TikTok's ``code`` says its grant is dead —
    only while ``token`` (the one the call sent) is still the stored one: a grant
    refreshed meanwhile stays valid. Every TikTok call that sends the stored
    token passes its answer's code here (``creator_info``, the publish init, the
    status poll), so no call site lets the connection die unseen."""
    if code not in DEAD_GRANT_CODES:
        return
    db.refresh(connection, with_for_update=True)
    if connection.access_token == token:
        connection.token_status = "expired"
    db.commit()


def checked_data(response):
    code = provider_error(response)
    if not response.is_success or code != "ok":
        status = 401 if code == "access_token_invalid" else 403 if code == "scope_not_authorized" else 502
        raise CodedHTTPException(status, detail="TikTok could not complete this request.",
                                 code="tiktok_request_failed", fields={"provider_code": code})
    return response.json()["data"]


def profile_fields(scopes):
    return ",".join(field for scope, fields in PROFILE_FIELDS.items() if scope in scopes for field in fields)


async def profile(client, token, scopes):
    fields = profile_fields(scopes)
    if not fields:
        return {}
    response = await client.get(f"{API}/user/info/", headers={"Authorization": f"Bearer {token}"},
                                params={"fields": fields})
    return checked_data(response)["user"]


async def creator_info(db, connection):
    from app.services.connection_token_preflight import require_fresh_connection_token

    await require_fresh_connection_token(db, connection, action="TikTok preview")
    if "video.publish" not in (connection.granted_scopes or "").split():
        raise CodedHTTPException(403, detail="Reconnect TikTok to enable direct publishing.", code="tiktok_publish_scope_missing")
    token = connection.access_token
    db.commit()
    async with httpx.AsyncClient(timeout=15) as client:
        result = await client.post(f"{API}/post/publish/creator_info/query/",
                                   headers={"Authorization": f"Bearer {token}"}, json={})
    code = provider_error(result)
    expire_dead_grant(db, connection, token, code)
    if code in CREATOR_CANNOT_POST and not result.is_success:
        # 409, not 403: the grant is fine, so the publisher must not read it as auth.
        exc = CodedHTTPException(409, detail="TikTok isn't letting this account post right now. Try again later.",
                                 code="tiktok_creator_cannot_post", fields={"provider_code": code})
        raise codes.with_media_reason(exc, TIKTOK_REASONS[code])
    return checked_data(result)


def apply_profile(connection, body):
    from app.services.x_data.metric_days import record_followers

    now = datetime.now(timezone.utc)
    for field, col in (("display_name", "platform_display_name"), ("username", "platform_username"),
                       ("avatar_url", "platform_avatar_url"), ("bio_description", "bio")):
        setattr(connection, col, body.get(field))
    record_followers(connection, body.get("follower_count"), now, following=body.get("following_count"),
                     posts=body.get("video_count"))
    meta = json.loads(connection.platform_auth_meta or "{}")
    meta.update(profile_deep_link=body.get("profile_deep_link"), profile_web_link=body.get("profile_web_link"),
                likes_count=body.get("likes_count"))
    connection.platform_auth_meta = json.dumps(meta)
    connection.profile_refreshed_at = now


def refresh_expiry(grant):
    return (datetime.now(timezone.utc) + timedelta(seconds=int(grant["refresh_expires_in"]))).isoformat()


async def connect(db, user_id, state, code):
    from app.services.connectors.meta_connect import upsert_connection

    sandbox = consume_state("tiktok:state:", user_id, state)["sandbox"]
    if sandbox != settings.tiktok_use_sandbox:
        raise CodedHTTPException(400, detail="Start a new TikTok connection.", code="tiktok_app_changed")
    db.commit()
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(f"{API}/oauth/token/", data={
            **credentials(sandbox=sandbox), "grant_type": "authorization_code", "code": code,
            "redirect_uri": settings.tiktok_redirect_uri})
        grant = response.json()
        if not response.is_success or grant.get("error") or not grant.get("open_id"):
            raise CodedHTTPException(400, detail="Connect TikTok again.", code="tiktok_exchange_failed")
        scopes = [s for s in grant["scope"].split(",") if s]
        body = await profile(client, grant["access_token"], scopes)
    if body.get("open_id", grant["open_id"]) != grant["open_id"]:
        raise CodedHTTPException(400, detail="Connect TikTok again.", code="tiktok_account_mismatch")
    connection = upsert_connection(
        db, user_id, "tiktok", platform_user_id=grant["open_id"], username=body.get("username"),
        display_name=body.get("display_name"), avatar_url=body.get("avatar_url"),
        followers_count=body.get("follower_count"), access_token=grant["access_token"],
        refresh_token=grant["refresh_token"], expires_in=int(grant["expires_in"]), granted=scopes,
        auth_meta={"sandbox": sandbox, "refresh_expires_at": refresh_expiry(grant)})
    apply_profile(connection, body)
    db.commit()
    oauth_attempts.mark_exchanged()
    return connection
