"""Publishing to Threads: text, image, video, carousel, reply chains, ghost posts.

``publish_to_threads`` reads ``_publish_to_threads`` from THIS module's
namespace at call time, so a test fakes it here
(``app.services.connectors.threads_publish``).
"""

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.networks.threads import PROVIDER as THREADS
from app.services.connectors.errors import (
    THREADS_API_BASE,
    _is_transient_threads_publish_error,
    _raise_threads_api_error,
    _raise_threads_write_error,
    _threads_oauth_error_code,
)
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code, with_media_reason

logger = logging.getLogger(__name__)


def _mark_threads_token_expired(db: Session, user_id: UUID, connection_id: UUID) -> None:
    """Record that Meta refused this grant, so every other surface agrees.

    Threads publish failures used to leave ``token_status='valid'``: the row
    failed with "reconnect your Threads account", the alert pointed at
    /accounts — and /accounts, the composer's save gate, the direct-publish gate
    and the reconnect campaign all still read the account as healthy, so the next
    queued post fired and failed the same way. X (x_connector_publish) and
    Bluesky (bluesky/core) have always flipped the flag here; Threads only did so
    from the analysis pipeline, which a future ``token_expires_at`` never reaches.
    """
    try:
        connection = (
            db.query(SocialConnection)
            .filter(
                SocialConnection.id == connection_id,
                SocialConnection.user_id == user_id,
            )
            .first()
        )
        if connection is None or connection.token_status == "expired":
            return
        connection.token_status = "expired"
        db.commit()
        logger.error(
            "Threads grant rejected on publish — marked connection %s expired",
            connection_id,
            extra={
                "failure_kind": "threads_publish_auth_failed",
                "connection_id": str(connection_id),
                "user_id": str(user_id),
                "platform": "threads",
            },
        )
    except Exception:
        db.rollback()
        logger.error(
            "Failed to mark Threads connection %s expired", connection_id, exc_info=True
        )


def _threads_container_error(body: dict, container_id, *, carousel: bool = False) -> HTTPException:
    """The terminal 422 for a container Threads answered ``status=ERROR``.

    Threads names why in ``error_message``, a fixed code (Meta: Threads API →
    Troubleshooting, "Media container status"); its video limits are Meta's
    Threads posts spec. The code picks the sentence (a provider's
    fixed code); an unknown or missing one keeps the generic sentence with the
    raw code. Each ``HTTPException`` stays literal so the server-strings scan
    sees its detail. The code is logged with the container id, so the reason
    for a failed media processing is kept.
    """
    raw = body.get("error_message")
    code = str(raw).strip()[:60] if raw else ""
    # INFO, not WARNING: app.services.connectors is in product analytics'
    # WARNING_WHITELIST, so a WARNING would file a new $exception per container id;
    # the publisher's own WARNING carries the reason, this line is for the container log.
    logger.info(
        "Threads container %s ERROR: error_message=%s",
        container_id, code or "<none>",
        extra={"container_id": str(container_id), "threads_error_code": code or None},
    )
    if code == "INVALID_DURATION":
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Threads rejected the video: it is longer than Threads allows (5 minutes max).",
        )
        return with_media_reason(exc, failure_codes.THREADS_VIDEO_TOO_LONG)
    if code == "FAILED_PROCESSING_VIDEO":
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Threads could not process the video. Threads needs an MP4 or MOV file with "
                "H.264 or HEVC video and AAC audio, the moov atom at the front (fast-start)."
            ),
        )
        return with_media_reason(exc, failure_codes.THREADS_VIDEO_FORMAT)
    if code in ("FAILED_PROCESSING_AUDIO", "INVALID_AUDIO_CHANNELS", "INVALID_AUDIO_CHANNEL_LAYOUT"):
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Threads could not process the video's audio. Threads needs AAC audio, "
                "mono or stereo, at most 48 kHz."
            ),
        )
        return with_media_reason(exc, failure_codes.THREADS_AUDIO_FORMAT)
    if code == "FAILED_DOWNLOADING_VIDEO":
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Threads could not download the video. Publish the post again; if it fails "
                "again, upload the file again."
            ),
        )
        return with_media_reason(exc, failure_codes.THREADS_VIDEO_DOWNLOAD)
    if code in ("INVALID_ASPEC_RATIO", "INVALID_ASPECT_RATIO"):
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Threads rejected the video's aspect ratio. Threads accepts up to 10:1 "
                "and recommends 9:16."
            ),
        )
        return with_media_reason(exc, failure_codes.THREADS_ASPECT_RATIO)
    if code == "INVALID_BIT_RATE":
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Threads rejected the video's bitrate. Threads allows at most 100 Mbps.",
        )
        return with_media_reason(exc, failure_codes.THREADS_BIT_RATE)
    if code == "INVALID_FRAME_RATE":
        exc = HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Threads rejected the video's frame rate. Threads needs 23-60 fps.",
        )
        return with_media_reason(exc, failure_codes.THREADS_FRAME_RATE)
    suffix = f" (Threads code: {code})" if code else ""
    if carousel:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Threads could not process this carousel{suffix}",
        )
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=f"Threads could not process this media{suffix}",
    )


async def publish_to_threads(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None = None,
    topic_tag: str | None = None,
    reply_to_id: str | None = None,
    media_ids: list[UUID] | None = None,
    is_ghost: bool = False,
    finish_prepare: Callable[[], None] | None = None,
    reply_control: str | None = None,
    alt_texts: dict | None = None,
) -> dict:
    """Publish a post to Threads, flipping token_status when Meta refuses the grant.

    Thin wrapper: only ``_check_threads_oauth_error`` raises 401 on this path
    (Meta code 190 "invalid/expired token" or 102 "invalid session"), and that is
    exactly the case where the connection must be marked expired before the
    publisher fails the row.
    """
    try:
        return await _publish_to_threads(
            db=db,
            user_id=user_id,
            text=text,
            connection_id=connection_id,
            post_id=post_id,
            topic_tag=topic_tag,
            reply_to_id=reply_to_id,
            media_ids=media_ids,
            is_ghost=is_ghost,
            finish_prepare=finish_prepare,
            reply_control=reply_control,
            alt_texts=alt_texts,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            _mark_threads_token_expired(db, user_id, connection_id)
        raise


async def _publish_to_threads(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None = None,
    topic_tag: str | None = None,
    reply_to_id: str | None = None,
    media_ids: list[UUID] | None = None,
    is_ghost: bool = False,
    finish_prepare: Callable[[], None] | None = None,
    reply_control: str | None = None,
    alt_texts: dict | None = None,
) -> dict:
    """Publish a post to Threads (text, image, video, or carousel).

    When ``reply_to_id`` is set, the post is created as a reply to that thread
    id — this is how thread parts 2..N are chained to the previous part.

    When ``media_ids`` is provided, exactly those PostMedia rows are used (each
    thread part's own media); when None, all of the post's uploaded media are
    used (single-post behavior).

    ``reply_control`` (who may reply: ``accounts_you_follow | mentioned_only |
    parent_post_author_only | followers_only``,
    https://developers.facebook.com/docs/threads/reply-management) goes on the
    post's container; None leaves Meta's default, everyone. The provider
    passes it on the thread's root only.
    """
    if not text or not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text cannot be empty",
        )
    if len(text) > THREADS.text.limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text exceeds 500 character limit",
        )

    if is_ghost:
        # Ghost posts are a single standalone text post — they can't be replies
        # or thread parts, and Meta's docs say to never send a topic_tag.
        if reply_to_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ghost posts cannot be replies or part of a thread",
            )
        topic_tag = None  # docs: text spoilers only — never send a topic tag for ghost

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "threads",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Threads connection found. Please connect Threads first.",
        )
    if not connection.access_token:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No access token available. Please reconnect Threads.",
            ), failure_codes.AUTH)

    # Lazy-refresh inline if the token is within the 7-day pre-expiry window.
    # Returns False only when the connection is unrecoverable — at that point
    # the token_status flag has already been updated, so the UI banner kicks in.
    from app.services.token_refresh import ensure_threads_token_fresh

    if not await ensure_threads_token_fresh(connection, db, finish_prepare=finish_prepare):
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account authorization expired. Please reconnect.",
            ), failure_codes.AUTH)

    from app.services.publish.media_selection import load_publish_media

    media_items = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)

    # Generate presigned GET URLs for media (r2.dev public URLs are blocked by Meta)
    from app.services.r2_storage import generate_presigned_get_url

    media_urls: dict[str, str] = {}
    for m in media_items:
        media_urls[str(m.id)] = generate_presigned_get_url(m.r2_key)

    if is_ghost and media_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ghost posts are text-only (no image, video, or carousel)",
        )

    threads_user_id = connection.platform_user_id
    access_token = connection.access_token
    handle = connection.platform_username
    if finish_prepare is not None:
        finish_prepare()
    # Threads refuses a video whose moov sits after its mdat (FAILED_PROCESSING_VIDEO):
    # one the upload's remux left as uploaded is made fast-start before Threads
    # fetches it — same key, so the URLs above stay good.
    from app.services.media_video import ensure_faststart

    for m in media_items:
        if m.media_type == "video":
            await asyncio.to_thread(ensure_faststart, m.id, m.r2_key)
    # What the post's own container carries beside its media (never a carousel item).
    post_fields = {
        key: value for key, value in (
            ("topic_tag", topic_tag), ("reply_to_id", reply_to_id), ("reply_control", reply_control),
        ) if value
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        if not media_items:
            # Text-only post
            container_data = {
                "media_type": "TEXT",
                "text": text,
                "access_token": access_token,
                **post_fields,
            }
            if is_ghost:
                # Ghost posts auto-archive 24h after publishing. Only valid on
                # the text-only container (enforced above); never on media.
                container_data["is_ghost_post"] = "true"
            create_response = await client.post(
                f"{THREADS_API_BASE}/{threads_user_id}/threads",
                data=container_data,
            )
            if create_response.status_code != 200:
                await _raise_threads_write_error(
                    client, create_response, "Failed to create Threads post",
                    threads_user_id=threads_user_id, access_token=access_token,
                    handle=handle,
                )
            creation_id = create_response.json().get("id")

        elif len(media_items) == 1:
            # Single media post
            m = media_items[0]
            url = media_urls[str(m.id)]
            if m.media_type == "image":
                container_data = {
                    "media_type": "IMAGE",
                    "image_url": url,
                    "text": text,
                    "access_token": access_token,
                }
            else:
                container_data = {
                    "media_type": "VIDEO",
                    "video_url": url,
                    "text": text,
                    "access_token": access_token,
                }
            if m.alt_text:
                container_data["alt_text"] = m.alt_text
            container_data.update(post_fields)
            create_response = await client.post(
                f"{THREADS_API_BASE}/{threads_user_id}/threads",
                data=container_data,
            )
            if create_response.status_code != 200:
                await _raise_threads_write_error(
                    client, create_response, "Failed to create Threads media post",
                    threads_user_id=threads_user_id, access_token=access_token,
                    handle=handle,
                )
            creation_id = create_response.json().get("id")

            # Poll until container is ready (required for all media types)
            for _ in range(30):
                await asyncio.sleep(2)
                status_resp = await client.get(
                    f"{THREADS_API_BASE}/{creation_id}",
                    params={"fields": "status,error_message", "access_token": access_token},
                )
                if status_resp.status_code == 200:
                    body = status_resp.json()
                    s = body.get("status")
                    if s == "FINISHED":
                        break
                    if s == "ERROR":
                        raise _threads_container_error(body, creation_id)

        else:
            # Carousel (multiple media)
            item_ids = []
            for m in media_items:
                url = media_urls[str(m.id)]
                item_data = {"is_carousel_item": "true", "access_token": access_token}
                if m.media_type == "image":
                    item_data["media_type"] = "IMAGE"
                    item_data["image_url"] = url
                else:
                    item_data["media_type"] = "VIDEO"
                    item_data["video_url"] = url
                if m.alt_text:
                    item_data["alt_text"] = m.alt_text

                item_resp = await client.post(
                    f"{THREADS_API_BASE}/{threads_user_id}/threads",
                    data=item_data,
                )
                if item_resp.status_code != 200:
                    await _raise_threads_write_error(
                        client, item_resp, "Failed to create carousel item",
                        threads_user_id=threads_user_id, access_token=access_token,
                        handle=handle,
                    )
                item_ids.append(item_resp.json().get("id"))

            # Poll every child together until ready: one sleep a round, the
            # pending ones fetched at once, so the wait is the slowest child's,
            # not the sum of all (polling each child in turn, a
            # 10-20 slide carousel with video passed the 120 s publish limit).
            # A child still pending after 30 rounds falls through to the parent
            # create, as each one did before.
            pending = list(item_ids)
            for _ in range(30):
                if not pending:
                    break
                await asyncio.sleep(2)
                responses = await asyncio.gather(
                    *(
                        client.get(
                            f"{THREADS_API_BASE}/{child_id}",
                            params={"fields": "status,error_message", "access_token": access_token},
                        )
                        for child_id in pending
                    ),
                    return_exceptions=True,
                )
                for resp in responses:
                    if isinstance(resp, BaseException):
                        raise resp
                still_pending = []
                for child_id, st_resp in zip(pending, responses):
                    if st_resp.status_code == 200:
                        body = st_resp.json()
                        s = body.get("status")
                        if s == "FINISHED":
                            continue
                        if s == "ERROR":
                            raise _threads_container_error(body, child_id)
                    still_pending.append(child_id)
                pending = still_pending

            # Create carousel container
            carousel_data = {
                "media_type": "CAROUSEL",
                "children": ",".join(item_ids),
                "text": text,
                "access_token": access_token,
                **post_fields,
            }
            carousel_resp = await client.post(
                f"{THREADS_API_BASE}/{threads_user_id}/threads",
                data=carousel_data,
            )
            if carousel_resp.status_code != 200:
                await _raise_threads_write_error(
                    client, carousel_resp, "Failed to create carousel post",
                    threads_user_id=threads_user_id, access_token=access_token,
                    handle=handle,
                )
            creation_id = carousel_resp.json().get("id")

            # Poll carousel container until ready
            for _ in range(30):
                await asyncio.sleep(2)
                status_resp = await client.get(
                    f"{THREADS_API_BASE}/{creation_id}",
                    params={"fields": "status,error_message", "access_token": access_token},
                )
                if status_resp.status_code == 200:
                    body = status_resp.json()
                    s = body.get("status")
                    if s == "FINISHED":
                        break
                    if s == "ERROR":
                        raise _threads_container_error(body, creation_id, carousel=True)

        # Publish the container. Retry transient failures (code 24 "media
        # not found" right after container creation) with backoff before
        # treating them as real errors.
        for attempt in range(4):
            if attempt:
                await asyncio.sleep(2 * attempt)  # 2s, 4s, 6s
            publish_response = await client.post(
                f"{THREADS_API_BASE}/{threads_user_id}/threads_publish",
                data={
                    "creation_id": creation_id,
                    "access_token": access_token,
                },
            )
            if publish_response.status_code == 200:
                break
            if not _is_transient_threads_publish_error(publish_response):
                break
            # INFO, not WARNING: code 24 on attempt 1 is Meta's norm (the
            # container is not yet visible) and the retry handles it; a real
            # failure raises below as "Failed to publish Threads post".
            logger.info(
                "Threads publish transient error (attempt %d/4): %s",
                attempt + 1, publish_response.text,
            )
        if publish_response.status_code != 200 and _threads_oauth_error_code(publish_response) == 24:
            # Code 24 through all four attempts is still the container not yet
            # visible: the 502 below is retried by the publisher, and the next
            # attempt makes a fresh container that publishes. INFO, as the
            # code-2 branches: the publisher's exhausted ERROR stays the alarm.
            _raise_threads_api_error(
                publish_response, "Failed to publish Threads post", logging.INFO
            )
        if publish_response.status_code != 200:
            await _raise_threads_write_error(
                client, publish_response, "Failed to publish Threads post",
                threads_user_id=threads_user_id, access_token=access_token,
                handle=handle,
            )
        thread_id = publish_response.json().get("id")

        # Fetch permalink
        permalink = None
        try:
            meta_response = await client.get(
                f"{THREADS_API_BASE}/{thread_id}",
                params={
                    "fields": "permalink",
                    "access_token": access_token,
                },
            )
            if meta_response.status_code == 200:
                permalink = meta_response.json().get("permalink")
        except Exception:
            logger.warning("Failed to fetch permalink for thread %s", thread_id)

        return {"thread_id": thread_id, "permalink": permalink}
