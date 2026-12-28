"""LinkedIn Personal: OAuth 2.0 connect (OIDC + ``w_member_social``) and publish.

Personal profiles only: one post, up to 3,000
characters, up to 20 images (2+ a ``multiImage`` post) or one video. LinkedIn
issues standard apps no refresh token, so an access token dies at its ``expires_in`` (60 days) and the user
reconnects (``token_refresh.ensure_linkedin_token_fresh``). Postory reads
nothing back from LinkedIn: no archive, analytics, import or voice corpus.
"""

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connection_processing_issue import clear_issue
from app.services import oauth_attempts
from app.services.oauth_state import consume_state, issue_state
from app.services.social_account_ownership import (
    claim_social_account,
    enforce_new_social_account_limit,
    translate_social_account_integrity_error,
)
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code
from app.services.send_note import SendNote

logger = logging.getLogger(__name__)

LINKEDIN_AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_POSTS_URL = "https://api.linkedin.com/rest/posts"
LINKEDIN_IMAGES_URL = "https://api.linkedin.com/rest/images"
LINKEDIN_VIDEOS_URL = "https://api.linkedin.com/rest/videos"
#: The Posts, Images and Videos request shapes are unchanged from 202603 to
#: 202611 (Microsoft Learn, posts-api ?view=li-lms-2026-11, read 2026-11-19);
#: a version is served for a year after its month.
LINKEDIN_API_VERSION = "202611"

SCOPES = "openid profile email w_member_social"

LINKEDIN_STATE_PREFIX = "linkedin:oauth:state:"


def _linkedin_headers(access_token: str) -> dict:
    """Standard headers for LinkedIn REST API calls."""
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }


def get_linkedin_auth_url(user_id: UUID | str) -> dict:
    """Generate LinkedIn OAuth authorization URL, bound to ``user_id``.

    The state used to live in a module-level dict that nothing ever read
    decorative, and wrong for a multi-worker deployment anyway. It
    is now the same Redis-backed, user-bound, single-use state every other
    connector uses, so re-enabling LinkedIn does not ship a CSRF hole on day one.
    """
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(LINKEDIN_STATE_PREFIX, user_id, attempt)

    params = {
        "response_type": "code",
        "client_id": settings.linkedin_client_id,
        "redirect_uri": settings.linkedin_redirect_uri,
        "state": state,
        "scope": SCOPES,
    }
    auth_url = f"{LINKEDIN_AUTH_URL}?{urlencode(params)}"
    oauth_attempts.capture_started(attempt, platform="linkedin", distinct_id=user_id)
    return {"auth_url": auth_url, "state": state}


async def exchange_linkedin_token(code: str) -> dict:
    """Exchange authorization code for tokens and fetch profile."""
    logger.info("LinkedIn token exchange: redirect_uri=%s", settings.linkedin_redirect_uri)
    async with httpx.AsyncClient(timeout=30.0) as client:
        # Exchange code for tokens
        token_resp = await client.post(
            LINKEDIN_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.linkedin_redirect_uri,
                "client_id": settings.linkedin_client_id,
                "client_secret": settings.linkedin_client_secret,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if token_resp.status_code != 200:
            logger.error(
                "LinkedIn token exchange failed (status=%d): %s",
                token_resp.status_code,
                token_resp.text,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange LinkedIn authorization code",
            )
        token_data = token_resp.json()
        access_token = token_data["access_token"]
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in", 5184000)  # default 60 days

        # Fetch profile via OIDC userinfo
        profile_resp = await client.get(
            LINKEDIN_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if profile_resp.status_code != 200:
            logger.error("LinkedIn userinfo fetch failed: %s", profile_resp.text)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to fetch LinkedIn profile",
            )
        profile = profile_resp.json()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": expires_in,
        "profile": profile,
    }


async def connect_linkedin(
    db: Session,
    user_id: UUID,
    code: str,
    state: str | None = None,
) -> SocialConnection:
    """Complete LinkedIn OAuth flow and create/update connection."""
    consume_state(LINKEDIN_STATE_PREFIX, user_id, state)
    data = await exchange_linkedin_token(code)
    oauth_attempts.mark_exchanged()
    profile = data["profile"]
    member_id = profile.get("sub", "")
    refreshed_at = datetime.now(timezone.utc)

    existing, ownership_exempt = claim_social_account(
        db,
        user_id=user_id,
        platform="linkedin",
        platform_user_id=member_id,
    )
    if existing:
        existing.access_token = data["access_token"]
        existing.refresh_token = data["refresh_token"]
        existing.token_expires_at = refreshed_at + timedelta(
            seconds=data["expires_in"]
        )
        existing.token_refreshed_at = refreshed_at
        existing.token_status = "valid"
        existing.platform_user_id = member_id
        existing.platform_username = profile.get("name", "")
        existing.platform_avatar_url = profile.get("picture")
        existing.ownership_exempt = ownership_exempt
        existing.processing_status = "completed"
        clear_issue(existing)
        db.commit()
        db.refresh(existing)
        existing.is_reconnect = True  # transient; consumed by route handler for analytics
        return existing

    # Net-new account: enforce the plan-based social-account cap. Reconnect-safe
    # (the existing-row branch above already returned), and the check itself
    # double-guards by (user_id, platform_user_id). Raises LimitExceeded (429),
    # releasing the ownership lock first (see db_locks.py).
    enforce_new_social_account_limit(
        db, user_id=user_id, platform="linkedin", platform_user_id=member_id
    )

    connection = SocialConnection(
        user_id=user_id,
        platform="linkedin",
        platform_user_id=member_id,
        ownership_exempt=ownership_exempt,
        platform_username=profile.get("name", ""),
        platform_avatar_url=profile.get("picture"),
        bio=None,
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        token_expires_at=refreshed_at + timedelta(seconds=data["expires_in"]),
        token_refreshed_at=refreshed_at,
        token_status="valid",
        processing_status="completed",
        processing_error=None,
    )
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        translate_social_account_integrity_error(exc, platform="linkedin")
    db.refresh(connection)
    connection.is_reconnect = False  # transient; consumed by route handler for analytics
    return connection


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------


#: Little text's reserved characters (shares/little-text-format, ?view=li-lms-2026-11):
#: "All reserved characters need to be escaped with a backslash, even if those
#: characters are not used in one of the supported elements or templates" — an
#: unescaped one cuts the post's text there with no error.
_LITTLE_TEXT_RESERVED = re.compile(r"[\\|{}@\[\]()<>*_~]|#(?!\w)")


def linkedin_little_text(text: str) -> str:
    """``text`` as Posts API ``commentary``: every reserved character escaped.

    A ``#`` directly before a word character stays bare, so ``#word`` is still a
    hashtag (the HashtagElement); ``#`` alone or before a space is escaped.
    """
    return _LITTLE_TEXT_RESERVED.sub(lambda m: "\\" + m.group(0), text)


def linkedin_post_content(media: list[tuple[str, str | None]]) -> dict | None:
    """A post's ``content`` from its uploaded assets, in order: ``(URN, alt)``.

    None for a text-only post; one asset (an image or the video) is
    ``content.media``; 2–20 images are ``content.multiImage.images[]`` (Posts
    API, multiimage-post-api ?view=li-lms-2026-11). An alt is sent only when held.
    """
    def entry(urn: str, alt: str | None) -> dict:
        alt = (alt or "").strip()
        return {"id": urn, "altText": alt} if alt else {"id": urn}

    if not media:
        return None
    if len(media) == 1:
        return {"media": {"title": "Media", **entry(*media[0])}}
    return {"multiImage": {"images": [entry(urn, alt) for urn, alt in media]}}


def _is_duplicate(response: httpx.Response) -> bool:
    """Whether LinkedIn refused a post it already has: a 422 whose
    ``errorDetails.inputErrors[].code`` is ``DUPLICATE_POST`` (seen live 12-20).
    The URN its message names is no post of the member: it changes on each call."""
    if response.status_code != 422:
        return False
    try:
        errors = response.json()["errorDetails"]["inputErrors"]
        return any(error.get("code") == "DUPLICATE_POST" for error in errors)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _cover(db: Session, user_id: UUID, asset_id: str | None):
    """The video's cover (the ``thumbnail_media_id`` setting): the user's library
    file, None when none is set. Asked for only while this delivery's media are
    still to upload, before any call to LinkedIn: one that can no longer be the
    cover (``networks/cover_file``) refuses the delivery, as the preflight said.
    A lost send's retry reuses its noted assets and never asks, so it never
    sticks on a picture or posts twice."""
    if not asset_id:
        return None
    from app.services.networks.cover_file import cover_asset, cover_problem

    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "linkedin")
    if problem is not None:
        code, message = problem
        raise with_failure_code(
            HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
            failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable" else failure_codes.CLIENT_ERROR,
        )
    return asset


async def publish_to_linkedin(
    db: Session,
    user_id: UUID,
    text: str,
    connection_id: UUID,
    post_id: UUID | None = None,
    topic_tag: str | None = None,
    media_ids: list[UUID] | None = None,
    finish_prepare: Callable[[], None] | None = None,
    alt_texts: dict | None = None,
    cover_media_id: str | None = None,
) -> dict:
    """Publish one post to a LinkedIn personal profile: text, up to 20 images or one video.

    ``media_ids`` are the part's attachments in order (``None``: the post's
    own media, ``[]``: text only); each is uploaded in that order
    (``publish_media_preflight`` refuses more than 20 images, a second video
    or a mix before a send gets here). ``alt_texts`` is a confirmed delivery's
    frozen alt (``PartRequest.alt_texts``); None sends each image's live alt.
    ``cover_media_id`` (``LinkedInSettings.thumbnail_media_id``): the video's
    cover picture, a library file (:func:`_cover`); a photo post ignores it.

    **No duplicate on retry.** The app may not read the member's posts, but
    LinkedIn refuses an equal one. So a send is noted with its uploaded assets
    (``send_note``), and after a lost answer the same body goes again: either it
    is posted now, or the refusal says the first call posted it. LinkedIn does
    not give that post's address, so it is recorded without a link.
    """
    if not text or not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty"
        )
    from app.services.networks.linkedin import PROVIDER as LINKEDIN
    from app.services.post_length import post_length

    limit = LINKEDIN.text.limit
    if post_length(LINKEDIN.platform, text) > limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Text exceeds {limit} character limit for LinkedIn",
        )

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "linkedin",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No LinkedIn connection found. Please connect LinkedIn first.",
        )
    if not connection.access_token:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No access token available. Please reconnect LinkedIn.",
            ), failure_codes.AUTH)
    if connection.token_status and connection.token_status != "valid":
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account authorization expired. Please reconnect.",
            ), failure_codes.AUTH)

    from app.services.token_refresh import ensure_linkedin_token_fresh

    # No refresh token for a standard app: past its 60 days the token is dead
    # (marked expired here, so every surface asks for a reconnect).
    if not await ensure_linkedin_token_fresh(connection, db):
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account authorization expired. Please reconnect.",
            ), failure_codes.AUTH)

    access_token = connection.access_token
    member_id = connection.platform_user_id or ""

    from app.services.publish.media_selection import load_publish_media

    media_items = load_publish_media(
        db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts,
    )
    if finish_prepare is not None:
        finish_prepare()

    # Upload each attachment to LinkedIn, in order: (asset URN, alt text or None).
    note = SendNote("linkedin", connection_id, text, [str(m.id) for m in media_items])
    lost_before = note.sent_at is not None
    uploaded: list[tuple[str, str | None]] = [(urn, alt) for urn, alt in note.data.get("assets") or []]
    if media_items and not uploaded:
        # Deferred: linkedin_media imports this module's URLs and headers.
        from app.services.linkedin_media import (
            _upload_image_to_linkedin,
            _upload_video_to_linkedin,
        )
        from app.services.r2_storage import generate_presigned_get_url

        has_video = any(m.media_type == "video" for m in media_items)
        cover = _cover(db, user_id, cover_media_id) if has_video else None
        async with httpx.AsyncClient(timeout=120.0) as upload_client:
            cover_bytes = None
            if cover is not None:
                cover_resp = await upload_client.get(generate_presigned_get_url(cover.r2_key))
                if cover_resp.status_code != 200:
                    logger.error("LinkedIn publish: cover %s download from R2 failed (status %d)",
                                 cover.id, cover_resp.status_code)
                    raise with_failure_code(HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Could not read the video's cover. Please try again.",
                    ), failure_codes.INTERNAL_ERROR)
                cover_bytes = cover_resp.content
            for m in media_items:
                presigned_url = generate_presigned_get_url(m.r2_key)
                dl_resp = await upload_client.get(presigned_url)
                if dl_resp.status_code != 200:
                    # Never post the text without the images or video the user chose.
                    logger.error(
                        "LinkedIn publish: media %s download from R2 failed (status %d)",
                        m.id,
                        dl_resp.status_code,
                    )
                    # A 5xx so the publisher retries it; out of retries it is
                    # ours (internal_error), never "LinkedIn didn't respond".
                    raise with_failure_code(HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Could not read the post's media. Please try again.",
                    ), failure_codes.INTERNAL_ERROR)
                media_bytes = dl_resp.content
                if m.media_type == "video":
                    urn = await _upload_video_to_linkedin(
                        upload_client, access_token, member_id, media_bytes, cover_bytes,
                    )
                    uploaded.append((urn, None))
                else:
                    urn = await _upload_image_to_linkedin(
                        upload_client, access_token, member_id, media_bytes,
                    )
                    uploaded.append((urn, m.alt_text))

    # Build post body
    post_body: dict = {
        "author": f"urn:li:person:{member_id}",
        "commentary": linkedin_little_text(text),
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    content = linkedin_post_content(uploaded)
    if content:
        post_body["content"] = content

    # Post to LinkedIn
    note.write(assets=uploaded)
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(
                LINKEDIN_POSTS_URL,
                headers=_linkedin_headers(access_token),
                json=post_body,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            if not lost_before:
                note.clear()  # never reached LinkedIn
            raise
        if resp.status_code < 500:
            note.clear()  # answered for certain; after a 5xx the post may be there
        if lost_before and _is_duplicate(resp):
            logger.info("LinkedIn: the earlier send landed; not sending again")
            return {"post_id": "", "permalink": None}

        if resp.status_code in (401, 403):
            logger.error("LinkedIn publish auth failed: %s", resp.text)
            connection.token_status = "expired"
            db.commit()
            raise with_failure_code(HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account authorization expired. Please reconnect.",
                ), failure_codes.AUTH)
        if resp.status_code not in (200, 201):
            logger.error(
                "LinkedIn publish failed (status=%d): %s",
                resp.status_code,
                resp.text,
            )
            # Use 400 for client errors (won't be retried), 502 for server errors
            error_status = status.HTTP_400_BAD_REQUEST if resp.status_code < 500 else status.HTTP_502_BAD_GATEWAY
            # The error body is not always JSON (proxy/gateway HTML on a 5xx),
            # so never let parsing it turn a clean 502 into a JSONDecodeError.
            try:
                body = resp.json()
                message = body.get("message", resp.text) if isinstance(body, dict) else resp.text
            except Exception:
                message = resp.text
            raise HTTPException(
                status_code=error_status,
                detail=f"LinkedIn publish failed: {str(message)[:200]}",
            )

        post_urn = resp.headers.get("x-restli-id", "")
        permalink = (
            f"https://www.linkedin.com/feed/update/{post_urn}" if post_urn else None
        )
        return {"post_id": post_urn, "permalink": permalink}
