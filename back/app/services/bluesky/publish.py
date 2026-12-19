"""Bluesky media upload (blob/video) + post publishing (images XOR video, replies)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services.bluesky import facets, publish_auth
from app.services.bluesky.core import (
    _pds_req,
    _session_user,
    grapheme_len,
    post_url,
)
from app.services.bluesky.reply_parent import reply_parent
from app.services.media_image_size import TooLargeToSend
from app.services.networks.base import size_label
from app.services.networks.bluesky import PROVIDER as BLUESKY

logger = logging.getLogger(__name__)

# The blob upload moved to publish_auth (it needs the session to mark a refused
# grant expired, and publish.py is at the file-size limit). Kept as an alias
# because app/services/bluesky_connector.py re-exports this name.
_upload_blob = publish_auth.upload_blob

#: Bluesky's numbers are its provider's (``services/networks/bluesky.py``).
MAX_IMAGES = BLUESKY.media.max_images
# app.bsky.embed.images enforces a 1,000,000-byte-per-image limit at record
# creation. Larger images are recompressed to fit rather than dropped.
MAX_IMAGE_BYTES = 1_000_000
# Decoder allow-list for user-uploaded bytes — mirrors media.ALLOWED_IMAGE_TYPES.
# Media lands in R2 through a presigned URL with only a client-declared mime, so
# the bytes are untrusted; never let Pillow sniff its way into another decoder.
_ALLOWED_FORMATS = ["JPEG", "PNG", "WEBP", "GIF"]
_TOO_LARGE = (
    "One of your images is too large to send (over 40 megapixels). "
    "Replace it with a smaller one and try again."
)
# Video is uploaded through Bluesky's dedicated video service (not the PDS
# blob endpoint): service-auth token -> uploadVideo -> poll job -> embed blob.
# The service auth token's `aud` is the user's own PDS (the video service
# uploads the blob back to the PDS on the user's behalf), NOT the video host.
VIDEO_SERVICE = "https://video.bsky.app"
MAX_VIDEO_BYTES = BLUESKY.media.max_video_bytes


def oversized_video_bytes(db, post_id) -> int | None:
    """Size of the post's first over-limit video, or None when it's fine.

    Pre-flight counterpart to the byte check inside ``publish_to_bluesky``.
    That one only runs after the video has been downloaded from R2 at publish
    time — far too late for a scheduled post, where the 400 surfaces as a
    silent failed row hours later. Reads ``PostMedia.file_size``, which the
    upload route already persists, so no download is needed.
    """
    from app.models.post_media import PostMedia

    row = (
        db.query(PostMedia.file_size)
        .filter(
            PostMedia.post_id == post_id,
            PostMedia.media_type == "video",
            PostMedia.file_size > MAX_VIDEO_BYTES,
            PostMedia.unplaced.is_(False),
        )
        .order_by(PostMedia.file_size.desc())
        .first()
    )
    return int(row[0]) if row else None


def _prepare_image(raw: bytes, mime: str) -> tuple[bytes, str, int, int] | None:
    """Return (bytes, mime, width, height) for an ``app.bsky.embed.images`` item.

    Bluesky rejects image blobs over ``MAX_IMAGE_BYTES`` at record creation, so
    oversized images are re-encoded as JPEG (progressively downscaled + lowered
    quality) until they fit instead of being silently dropped. Returns ``None``
    only if the bytes are neither a decodable image nor already small enough.
    """
    from io import BytesIO

    from PIL import Image

    from app.services.media_image_size import open_to_send

    try:
        # Decode only the formats media upload accepts (ALLOWED_IMAGE_TYPES) —
        # the bytes come from R2 with a client-declared mime, so without this
        # Pillow would sniff and decode any format it knows from magic bytes.
        img = open_to_send(raw, _ALLOWED_FORMATS)
        img.load()
        width, height = img.size
    except TooLargeToSend:
        if len(raw) <= MAX_IMAGE_BYTES:
            return raw, mime, 0, 0
        raise
    except Exception:
        # Undecodable (unknown format) — accept as-is only if already under cap.
        return (raw, mime, 0, 0) if len(raw) <= MAX_IMAGE_BYTES else None

    if len(raw) <= MAX_IMAGE_BYTES:
        return raw, mime, width, height

    rgb = img.convert("RGB")
    data = raw
    w, h = width, height
    for scale in (1.0, 0.85, 0.7, 0.55, 0.4, 0.3):
        w = max(1, int(width * scale))
        h = max(1, int(height * scale))
        work = rgb if scale == 1.0 else rgb.resize((w, h), Image.LANCZOS)
        for quality in (85, 75, 65, 55, 45):
            buf = BytesIO()
            work.save(buf, format="JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) <= MAX_IMAGE_BYTES:
                return data, "image/jpeg", w, h
    # Smallest attempt still over cap — return it; record creation will reject
    # loudly rather than us posting a broken embed.
    return data, "image/jpeg", w, h


async def _get_service_auth(
    connection: SocialConnection, db: Session, aud: str, lxm: str,
    *, finish_prepare: Callable[[], None] | None = None,
) -> str | None:
    """Mint a short-lived service-auth JWT from the PDS for a downstream service.

    Used to authenticate to the Bluesky video service, which is a separate host
    from the user's PDS and expects a Bearer service token (not DPoP).
    """
    try:
        data = await _pds_req(
            connection,
            db,
            "GET",
            "/xrpc/com.atproto.server.getServiceAuth",
            params={"aud": aud, "lxm": lxm, "exp": int(time.time()) + 1800},
            **({"finish_prepare": finish_prepare} if finish_prepare else {}),
        )
    except HTTPException as exc:
        # _pds_req has already refreshed once and marked the connection expired
        # on a 401/403. Swallowing that into None turned a dead grant into the
        # generic "Failed to upload video" 502 the publisher retries twice.
        if exc.status_code in (401, 403):
            raise
        logger.error("Bluesky getServiceAuth failed: %s", exc.detail)
        return None
    except Exception:
        logger.error("Bluesky getServiceAuth failed", exc_info=True)
        return None
    return (data or {}).get("token")


async def _upload_video(
    connection: SocialConnection, db: Session, data: bytes, mime: str, name: str,
    *, finish_prepare: Callable[[], None] | None = None,
) -> dict | None:
    """Upload a video via Bluesky's video service and return the embed blob.

    Flow: service-auth token -> app.bsky.video.uploadVideo -> poll
    app.bsky.video.getJobStatus until the transcode completes and yields a blob.
    Returns ``None`` on any failure so the caller can surface a clear error.
    """
    import httpx
    from urllib.parse import urlparse

    pds_host = urlparse((_session_user(connection).get("pds_url") or "")).hostname
    did = connection.platform_user_id
    if not pds_host:
        logger.error("Bluesky video upload: missing PDS host; reconnect account")
        return None
    # aud = user's PDS; lxm = uploadBlob (the video service relays the blob there).
    token = await _get_service_auth(
        connection, db, f"did:web:{pds_host}", "com.atproto.repo.uploadBlob",
        **({"finish_prepare": finish_prepare} if finish_prepare else {}),
    )
    if not token:
        return None

    blob: dict | None = None
    # Stay comfortably inside the publish task's hard time limit (150s).
    deadline = time.monotonic() + 100

    def _job(payload: dict) -> dict:
        # uploadVideo returns the job fields at the top level; getJobStatus nests
        # them under "jobStatus". Accept either shape.
        return (payload or {}).get("jobStatus") or payload or {}

    async with httpx.AsyncClient(timeout=120.0) as client:
        up = await client.post(
            f"{VIDEO_SERVICE}/xrpc/app.bsky.video.uploadVideo",
            params={"did": did, "name": name},
            headers={"Authorization": f"Bearer {token}", "Content-Type": mime or "video/mp4"},
            content=data,
        )
        # 409 = this exact video was already uploaded; the body still carries the
        # job info (often already complete), so treat it as success.
        if up.status_code in publish_auth.UPLOAD_AUTH_STATUSES:
            # The service-auth JWT was minted seconds ago from a session the PDS
            # accepted, so the video service refusing it is an authorization
            # problem a retry cannot fix — and reconnecting is the only user
            # action that re-establishes the session it derives from.
            publish_auth.raise_upload_auth_error(
                connection,
                db,
                what="uploadVideo",
                status_code=up.status_code,
                body=up.text,
            )
        if up.status_code not in (200, 201, 409):
            logger.error(
                "Bluesky uploadVideo failed: %s %s", up.status_code, up.text[:300]
            )
            return None
        job = _job(up.json())
        job_id = job.get("jobId")
        state = job.get("state")
        blob = job.get("blob")

        # getJobStatus is a public endpoint (no auth needed).
        while blob is None and job_id and time.monotonic() < deadline:
            if state == "JOB_STATE_FAILED":
                logger.error(
                    "Bluesky video job failed: %s",
                    job.get("error") or job.get("message"),
                )
                return None
            await asyncio.sleep(2)
            st = await client.get(
                f"{VIDEO_SERVICE}/xrpc/app.bsky.video.getJobStatus",
                params={"jobId": job_id},
            )
            if st.status_code != 200:
                logger.warning(
                    "Bluesky getJobStatus %s: %s", st.status_code, st.text[:200]
                )
                continue
            job = _job(st.json())
            state = job.get("state")
            blob = job.get("blob")

    if blob is None:
        logger.error("Bluesky video not ready before timeout (state=%s)", state)
    return blob


async def publish_to_bluesky(
    db: Session,
    user_id: UUID,
    text: str,
    connection_id: UUID,
    post_id: UUID | None = None,
    topic_tag: str | None = None,
    reply_to: str | None = None,
    media_ids: list[UUID] | None = None,
    finish_prepare: Callable[[], None] | None = None,
    gates: dict | None = None,
    alt_texts: dict | None = None,
    **_kwargs,
) -> dict:
    """Publish a post (images or video + reply threads). reply_to is parent AT URI.

    ``gates`` (``BlueskySettings`` fields) asks for a threadgate / postgate:
    the post and its gates then go in one ``applyWrites`` under one rkey
    (``networks/bluesky_gates``). The provider passes it on the first part only.
    """
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty")
    if grapheme_len(text) > BLUESKY.text.limit:
        raise HTTPException(
            status_code=400,
            detail=f"Text exceeds Bluesky {BLUESKY.text.limit}-character limit",
        )

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "bluesky",
        )
        .first()
    )
    if not connection:
        raise HTTPException(status_code=404, detail="No Bluesky connection found.")
    if not connection.access_token:
        raise HTTPException(status_code=400, detail="Please reconnect Bluesky.")
    if connection.token_status and connection.token_status != "valid":
        raise HTTPException(
            status_code=403, detail="Account authorization expired. Please reconnect."
        )

    from app.services.token_refresh import (
        BlueskyTokenRefreshTransient,
        ensure_bluesky_token_fresh,
    )

    try:
        token_ok = await ensure_bluesky_token_fresh(connection, db)
    except BlueskyTokenRefreshTransient:
        raise HTTPException(
            status_code=503,
            detail=(
                "Could not refresh Bluesky authorization right now. "
                "Please try again shortly."
            ),
        )
    if not token_ok:
        raise HTTPException(
            status_code=403, detail="Account authorization expired. Please reconnect."
        )

    image_embeds: list[dict] = []
    video_blob: dict | None = None
    from app.services.publish.media_selection import load_publish_media

    media_items = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    did = connection.platform_user_id
    handle = connection.platform_username or did
    boundary = {"finish_prepare": finish_prepare} if finish_prepare else {}
    if finish_prepare is not None:
        finish_prepare()

    if media_items:
        import httpx
        from app.services.r2_storage import generate_presigned_get_url

        videos = [m for m in media_items if m.media_type == "video"]
        images = [m for m in media_items if m.media_type != "video"]

        async with httpx.AsyncClient(timeout=120.0) as client:
            if videos:
                # A Bluesky post carries a single embed: images XOR one video.
                # When both are attached, publish the video and drop the images.
                if images:
                    logger.info(
                        "Bluesky post has video + images; publishing video only "
                        "(embeds cannot mix)"
                    )
                m = videos[0]
                if len(videos) > 1:
                    logger.info("Bluesky allows one video per post; using the first")
                dl = await client.get(generate_presigned_get_url(m.r2_key))
                if dl.status_code != 200:
                    raise HTTPException(
                        status_code=502, detail="Could not fetch video for publishing"
                    )
                raw = dl.content
                if len(raw) > MAX_VIDEO_BYTES:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Video exceeds Bluesky {size_label(MAX_VIDEO_BYTES)} limit",
                    )
                video_blob = await _upload_video(
                    connection, db, raw, m.mime_type or "video/mp4", str(m.id), **boundary,
                )
                if not video_blob:
                    raise HTTPException(
                        status_code=502, detail="Failed to upload video to Bluesky"
                    )
            else:
                # Publishing runs in a Celery worker, so there is no request
                # context to infer the owner from — carry it explicitly or the
                # event says "an image failed" without saying whose.
                err_ctx = {
                    "failure_kind": "bluesky_media_abort",
                    "platform": "bluesky",
                    "user_id": str(user_id),
                    "post_id": str(post_id) if post_id else None,
                }
                for m in images[:MAX_IMAGES]:
                    dl = await client.get(generate_presigned_get_url(m.r2_key))
                    if dl.status_code != 200:
                        # Never publish with attachments silently dropped — a
                        # Bluesky post cannot be edited, so a text-only post is
                        # unrecoverable. Log first: the event names the
                        # media id and status, the exception can't.
                        logger.error(
                            "Bluesky: media %s could not be downloaded from R2 "
                            "(status %d) — aborting publish",
                            m.id,
                            dl.status_code,
                            extra=err_ctx,
                        )
                        raise HTTPException(
                            status_code=502, detail="Could not fetch image for publishing"
                        )
                    try:
                        prepared = _prepare_image(dl.content, m.mime_type or "image/jpeg")
                    except TooLargeToSend:
                        logger.error("Bluesky: image %s too large to send — aborting publish", m.id, extra=err_ctx)
                        raise HTTPException(status_code=400, detail=_TOO_LARGE) from None
                    if not prepared:
                        # Undecodable AND over the cap — a retry can never fix
                        # it, so 400 (permanent) rather than 502.
                        logger.error(
                            "Bluesky: undecodable image %s — aborting publish",
                            m.id,
                            extra=err_ctx,
                        )
                        raise HTTPException(
                            status_code=400,
                            detail="Bluesky couldn't read one of your images. "
                            "Remove or replace it and try again.",
                        )
                    data, mime, w, h = prepared
                    blob = await publish_auth.upload_blob(connection, db, data, mime, **boundary)
                    if not blob:
                        # upload_blob already logged the root cause at ERROR.
                        raise HTTPException(
                            status_code=502, detail="Failed to upload image to Bluesky"
                        )
                    item = {"alt": m.alt_text or "", "image": blob}
                    if w and h:
                        item["aspectRatio"] = {"width": w, "height": h}
                    image_embeds.append(item)
        db.commit()

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    record: dict = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": now,
    }
    post_facets = await facets.build_facets(text)
    if post_facets:
        record["facets"] = post_facets
    if video_blob:
        record["embed"] = {
            "$type": "app.bsky.embed.video",
            "video": video_blob,
        }
    elif image_embeds:
        record["embed"] = {
            "$type": "app.bsky.embed.images",
            "images": image_embeds,
        }

    if reply_to:
        parent_uri = reply_to
        parent_rec = await reply_parent(connection, db, parent_uri, boundary)
        parent_cid = parent_rec.get("cid")
        if not parent_cid:
            raise HTTPException(status_code=502, detail="Could not resolve reply parent")
        parent_value = parent_rec.get("value") or {}
        if parent_value.get("reply") and parent_value["reply"].get("root"):
            root = parent_value["reply"]["root"]
            root_uri, root_cid = root["uri"], root["cid"]
        else:
            root_uri, root_cid = parent_uri, parent_cid
        record["reply"] = {
            "root": {"uri": root_uri, "cid": root_cid},
            "parent": {"uri": parent_uri, "cid": parent_cid},
        }

    from app.services.networks.bluesky_gates import apply_writes_body

    batch = apply_writes_body(did, record, gates, is_root=not reply_to)
    if batch is not None:
        written = await _pds_req(
            connection, db, "POST", "/xrpc/com.atproto.repo.applyWrites", body=batch, **boundary,
        )
        result = ((written or {}).get("results") or [{}])[0]
    else:
        result = await _pds_req(
            connection, db, "POST", "/xrpc/com.atproto.repo.createRecord",
            body={"repo": did, "collection": "app.bsky.feed.post", "record": record},
            **boundary,
        )
    db.commit()
    uri = result.get("uri") or ""
    permalink = post_url(handle, uri) if uri else None
    return {
        "id": uri,
        "uri": uri,
        "cid": result.get("cid"),
        "permalink": permalink,
        "thread_id": uri,
        "tweet_id": uri,
    }
