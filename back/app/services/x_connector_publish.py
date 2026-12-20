"""Publish text and media to X."""

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.networks.x import PROVIDER as X
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code
from app.services.send_note import SendNote
from app.services.x_connector_auth import require_x_oauth2
from app.services.x_connector_media import _set_x_alt_text, _upload_image_to_x, _upload_video_to_x
from app.services.x_connector_send import earlier_post, find_landed, post_once

logger = logging.getLogger(__name__)

#: Files of one post uploaded at once: 20 photos one after another (3-4 calls
#: each) would not fit the publisher's ``PUBLISH_SOFT_TIME_LIMIT``; each file is
#: held in memory while it uploads, so not all 20 together.
UPLOADS_AT_ONCE = 5


def _require_downloaded(m, resp: httpx.Response, *accepted: int) -> None:
    """Never publish with attachments silently dropped: the connector must not
    truncate attachments. Abort loudly instead of posting bare text the user
    never intended."""
    if resp.status_code not in accepted:
        logger.error("Failed to download media %s from R2 (status %d)", m.id, resp.status_code)
        raise RuntimeError(f"Media {m.id} could not be downloaded from R2 (status {resp.status_code})")


async def _upload_one(client: httpx.AsyncClient, access_token: str, m) -> str:
    """One attachment from R2 to X, its alt text set; returns X's media id."""
    from app.services.r2_storage import generate_presigned_get_url

    url = generate_presigned_get_url(m.r2_key)
    mime = m.mime_type or "application/octet-stream"
    if m.media_type == "video":
        # Read range by range as it uploads: a video may be 512 MB. Its size is
        # R2's own (``confirm_upload`` reads it off the stored object).
        async def read(offset: int, length: int) -> bytes:
            resp = await client.get(url, headers={"Range": f"bytes={offset}-{offset + length - 1}"})
            _require_downloaded(m, resp, 206)
            return resp.content

        return await _upload_video_to_x(client, access_token, read, m.file_size, mime)
    dl_resp = await client.get(url)
    _require_downloaded(m, dl_resp, 200)
    media_bytes = dl_resp.content
    logger.info("Downloaded media %s from R2: %d bytes, type=%s", m.id, len(media_bytes), mime)
    mid = await _upload_image_to_x(client, access_token, media_bytes, mime)
    if m.alt_text:
        await _set_x_alt_text(client, access_token, mid, m.alt_text)
    return mid


async def _upload_all(client: httpx.AsyncClient, access_token: str, media_items: list) -> list[str]:
    """X's media ids in the post's order, ``UPLOADS_AT_ONCE`` files at a time.
    The first failure stops the rest and is raised: all of them or no post."""
    gate = asyncio.Semaphore(UPLOADS_AT_ONCE)

    async def one(m) -> str:
        async with gate:
            return await _upload_one(client, access_token, m)

    tasks = [asyncio.create_task(one(m)) for m in media_items]
    try:
        return list(await asyncio.gather(*tasks))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# ─── Publish ────────────────────────────────────────────────────────


async def publish_to_x(
    db: Session, user_id: UUID, text: str, connection_id: UUID,
    post_id: UUID | None = None, topic_tag: str | None = None,
    community_id: str | None = None,
    share_with_followers: bool = True,
    reply_to: str | None = None,
    media_ids: list[UUID] | None = None,
    reply_settings: str | None = None,
    before_send: Callable[[], None] | None = None,
    finish_prepare: Callable[[], None] | None = None,
    alt_texts: dict | None = None,
) -> dict:
    """Publish a tweet to X (text, image, or video).

    When ``reply_to`` is set, the tweet is posted as a reply to that tweet id —
    this is how thread parts 2..N are chained to the previous part.

    When ``media_ids`` is provided, exactly those PostMedia rows are uploaded
    (this is how each thread part carries its own media). When ``media_ids`` is
    None, all of the post's uploaded media are used (single-post behavior).

    ``reply_settings`` (who may reply: ``following | mentionedUsers |
    subscribers | verified``, https://docs.x.com/x-api/posts/create-post) is
    sent as given; None leaves X's default, everyone. The provider passes it
    on the root tweet only.

    A post whose answer from X was lost is looked up before it is sent again
    (``x_connector_send``).
    """
    text = text or ""
    if len(text) > X.text.premium_limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Text exceeds 25000 character limit",
        )
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "x",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No X connection found. Please connect X first.",
        )
    # Legacy OAuth 1.0a connections must reconnect via OAuth 2.0 first.
    require_x_oauth2(connection)
    if not connection.access_token:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No access token available. Please reconnect X.",
            ), failure_codes.AUTH)
    if connection.token_status and connection.token_status != "valid":
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account authorization expired. Please reconnect.",
            ), failure_codes.AUTH)
    # Refresh the ~2h access token if it's near expiry (single-use rotation,
    # per-connection locked). Picks up the fresh token for the read below.
    from app.services.token_refresh import ensure_x_token_fresh, XTokenRefreshTransient
    try:
        token_ok = await ensure_x_token_fresh(connection, db)
    except XTokenRefreshTransient:
        # Couldn't reach X to refresh a lapsed token — the connection is very
        # likely fine. Surface a retryable 503 (not a 403) so the scheduled-post
        # worker retries instead of failing the post + telling the user to
        # reconnect a healthy account.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not refresh X authorization right now. Please try again shortly.",
        )
    if not token_ok:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account authorization expired. Please reconnect.",
            ), failure_codes.AUTH)

    access_token = connection.access_token
    username = connection.platform_username or ""
    account_id = connection.platform_user_id

    from app.services.publish.media_selection import load_publish_media

    media_items = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    # X takes a post of media alone (POST /2/tweets: ``text`` is optional with
    # ``media``); words or media, one of them.
    if not text.strip() and not media_items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")

    # Keep this check at the connector boundary as the final authority. Routes
    # preflight earlier for better UX/all-or-nothing batches, but legacy callers
    # and workers must never be able to make the connector truncate attachments.
    from app.services.publish_media_preflight import validate_x_media_items

    validate_x_media_items(media_items)

    # The task/legacy operation owns this boundary. All send inputs above are
    # plain values, including media snapshots; commit expiry cannot reopen a
    # transaction during downloads/uploads. X token rotation's deliberate
    # single-use row lock has already finished in ensure_x_token_fresh.
    if finish_prepare is not None:
        finish_prepare()

    note = SendNote("x", connection_id, text, reply_to, community_id, [str(m.id) for m in media_items])

    async def landed() -> str | None:
        found = await find_landed(
            db, connection_id=connection_id, account_id=account_id, token=access_token,
            since=note.sent_at, text=text, reply_to=reply_to, has_media=bool(media_items),
        )
        if finish_prepare is not None:
            finish_prepare()  # the lookup read our delivery rows
        return found

    def live(tweet_id: str | None) -> dict:
        return {"tweet_id": tweet_id, "permalink": f"https://x.com/{username}/status/{tweet_id}" if tweet_id else None}

    earlier = await earlier_post(note, landed)
    if earlier is not None:
        return live(earlier)

    # Upload media to X
    media_ids: list[str] = []
    if media_items:
        try:
            async with httpx.AsyncClient(timeout=120.0) as upload_client:
                media_ids = await _upload_all(upload_client, access_token, media_items)
        except HTTPException as exc:
            # A 401 from a media endpoint means the same thing as a 401 from POST
            # /2/tweets: the grant is gone. Mark the connection so /accounts, the
            # composer gate, the schedule cards and the reconnect campaign all
            # agree with what the publisher hit — a text-only post on this
            # connection already took the auth branch, a post with an image did
            # not.
            #
            # A 403 is NOT written off. It usually is a missing media.write
            # scope, but X answers 403 for several other refusals too, and
            # marking the token expired now costs the whole account: every
            # publish on it is refused at the connector boundary and the
            # scheduler's dead-connection pass fails every other due row with a
            # reconnect alert. The 403 still propagates as an auth error, so this
            # post fails fast (no retry storm) and the alert says "reconnect",
            # while a healthy account keeps its queue — and "reconnect" is also
            # the right advice for the missing-scope case, because re-consent
            # grants media.write. That scope is in X_OAUTH2_SCOPES and X's
            # consent is all-or-nothing, so an OAuth2 media 403 is not a missing
            # scope in practice: do not align the branches.
            if exc.status_code == 401:
                _mark_token_expired(db, user_id, connection_id)
            raise

    # Post the tweet
    async with httpx.AsyncClient(timeout=30.0) as client:
        tweet_body: dict = {"text": text} if text.strip() else {}
        if reply_to:
            tweet_body["reply"] = {"in_reply_to_tweet_id": reply_to}
        if community_id:
            tweet_body["community_id"] = community_id
            # When posting to a community, share_with_followers cross-posts
            # the tweet to the author's own profile as well. Only valid when
            # community_id is set.
            if share_with_followers:
                tweet_body["share_with_followers"] = True
        if media_ids:
            tweet_body["media"] = {"media_ids": media_ids}
        if reply_settings:
            tweet_body["reply_settings"] = reply_settings
        # Media upload/token refresh may take minutes: recheck authority at send.
        if before_send is not None:
            before_send()
            # Authorization reads may open another transaction after upload.
            if finish_prepare is not None:
                finish_prepare()
        resp = await post_once(client, tweet_body, access_token, note=note, landed=landed)
        if isinstance(resp, str):
            logger.info("X: the send whose answer was lost landed as %s", resp)
            return live(resp)
        if resp.status_code == 401:
            # Only a 401 means the user token itself is dead (revoked). 403 is
            # app-level (duplicate content, caps, permissions) — flagging on it
            # falsely killed healthy connections.
            logger.error("X tweet publish auth failed: %s", resp.text)
            _mark_token_expired(db, user_id, connection_id)
            raise with_failure_code(HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account authorization expired. Please reconnect.",
                ), failure_codes.AUTH)
        if resp.status_code == 403:
            # WARNING, not ERROR: X refusing the write is a decision about the
            # account, not a backend fault, and at ERROR this line filed a second
            # Product analytics Error Tracking issue for every rejection the publisher had
            # already reported. The module is on the product analytics warning whitelist so
            # the raw body still reaches product analytics — it is the only place the real
            # reason survives once container logs rotate.
            logger.warning("X tweet publish forbidden (403): %s", resp.text)
            try:
                x_detail = resp.json().get("detail") or resp.json().get("title") or ""
            except Exception:
                x_detail = ""
            # 400, not 502: the publisher retries 5xx as transient but fails 4xx
            # terminally, and nothing X 403s on is fixed by retrying a minute
            # later — suspended/restricted account, missing scope, duplicate
            # content and the daily cap are all permanent inside the retry
            # window. A 502 here burned 3 attempts (~6 min, media re-uploaded
            # each time) before showing the user the same message. Still not
            # 401/403 on our side: that is the "reconnect your account" branch,
            # and a reconnect does not un-suspend an account.
            # X's 403 body carries no code that tells a restricted account from
            # duplicate content or the daily cap (``type`` is ``about:blank``),
            # so its own words pass through and no code here reads them.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"X rejected the post: {x_detail}" if x_detail else "X rejected the post (403)",
            )
        if resp.status_code == 400:
            # X refused the request itself (a ``reply_settings`` the account may
            # not use, a parameter it rejects): terminal like the 403 above, and
            # a retry sends the same body. Was a 502, retried twice for nothing.
            logger.warning("X tweet publish refused (400): %s", resp.text)
            try:
                body = resp.json()
                errors = body.get("errors") or []
                x_detail = (errors[0].get("message") if errors and isinstance(errors[0], dict) else None) \
                    or body.get("detail") or body.get("title") or ""
            except Exception:
                x_detail = ""
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"X rejected the post: {x_detail}" if x_detail else "X rejected the post (400)",
            )
        if resp.status_code not in (200, 201):
            logger.error("X tweet publish failed: %s", resp.text)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to publish tweet to X",
            )
        return live(resp.json().get("data", {}).get("id"))


def _mark_token_expired(db: Session, user_id: UUID, connection_id: UUID) -> None:
    """Re-read only after a provider refusal; the send held plain credentials."""
    connection = db.query(SocialConnection).filter(
        SocialConnection.id == connection_id, SocialConnection.user_id == user_id,
    ).first()
    if connection is not None and connection.token_status != "expired":
        connection.token_status = "expired"
        db.commit()
