"""X media upload primitives."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import httpx
from fastapi import HTTPException, status

from app.services.x_connector_auth import CHUNK_SIZE, X_MEDIA_UPLOAD_URL

logger = logging.getLogger(__name__)

#: A video goes up in X's largest segments, a few at once, each read from R2 as
#: its turn comes. Held whole and sent one 4 MB segment after another, a
#: video of a few hundred MB takes minutes: the 512 MB a post may carry
#: (``networks/x.py``) could not end inside ``PUBLISH_SOFT_TIME_LIMIT``, and
#: its bytes alone took a quarter of the worker's memory.
VIDEO_SEGMENT_BYTES = 8 * 1024 * 1024  # X's cap for a multipart segment
VIDEO_SEGMENTS_AT_ONCE = 6
#: A segment X or the network dropped is sent again alone, not the whole file.
VIDEO_SEGMENT_ATTEMPTS = 3
#: How many times a finalized video or GIF is asked whether X is done with it.
STATUS_ROUNDS = 60
#: STATUS answers in a row (429 or 5xx) that say nothing before the upload is given up.
STATUS_MISSES = 3

ReadRange = Callable[[int, int], Awaitable[bytes]]

# Same sentence POST /2/tweets raises on a dead grant, so the user reads one
# message whether or not the post carried an attachment.
MEDIA_AUTH_DETAIL = "Account authorization expired. Please reconnect."


def _raise_if_media_auth_error(resp: httpx.Response, step: str) -> None:
    """Classify a 401/403 from a media endpoint as auth, not as a bad gateway.

    Every non-2xx used to become a 502, which the publisher treats as transient:
    a grant the user revoked at X burned three attempts and a full media
    re-download each time, then failed with "the post is still saved — fix it and
    republish" while the account still read as connected everywhere. On these
    endpoints both codes are about authorization and neither is fixed by
    retrying — 401 is a dead token, and X answers 403 when the grant lacks
    ``media.write`` (see X_OAUTH2_SCOPES).

    The two are NOT treated alike downstream, and this is the whole rule:
    ``x_connector_publish`` marks the connection ``expired`` on a 401 only. A
    403 raises this same reconnect-worded detail — so the post fails fast and
    the alert says reconnect — but deliberately leaves ``token_status``
    untouched, because X also answers 403 for refusals that have nothing to do
    with the grant, and marking would refuse every publish on an otherwise
    healthy account.

    The asymmetry is deliberate. ``media.write`` is in ``X_OAUTH2_SCOPES`` and
    X's OAuth2 consent is all-or-nothing, so every connection carries it: an
    OAuth2 media 403 is not a missing scope in practice. And where a 403 *is* a missing scope,
    "Please reconnect" is the correct advice — re-consent grants it. Do not
    "align" the two paths.
    """
    if resp.status_code not in (401, 403):
        return
    logger.error(
        "X media %s auth failure (status=%d): %s",
        step, resp.status_code, resp.text[:300],
    )
    raise HTTPException(status_code=resp.status_code, detail=MEDIA_AUTH_DETAIL)


# ─── Media upload ───────────────────────────────────────────────────


def _media_upload_id(body: dict) -> str | None:
    """Pull the media id out of a v2 /2/media/upload response (nested under
    ``data`` on v2; tolerate a flat shape too)."""
    data = body.get("data") or body
    mid = data.get("id") or data.get("media_id_string")
    if mid is None and data.get("media_id") is not None:
        mid = str(data["media_id"])
    return mid


def _media_processing_info(body: dict) -> dict | None:
    data = body.get("data") or body
    return data.get("processing_info")


async def _upload_media_to_x(
    client: httpx.AsyncClient, access_token: str,
    media_bytes: bytes, mime_type: str, media_category: str,
) -> str:
    """Upload bytes already in memory (an image, a GIF); returns X's media id."""
    async def read(offset: int, length: int) -> bytes:
        return media_bytes[offset : offset + length]

    return await _upload_ranges_to_x(
        client, access_token, read, len(media_bytes), mime_type, media_category,
        segment_bytes=CHUNK_SIZE, at_once=1, attempts=1,
    )


async def _append_segment(
    client: httpx.AsyncClient, auth: dict, media_id: str, segment: int, chunk: bytes, attempts: int,
) -> None:
    """One APPEND; a dropped connection or X's 5xx is tried again (X takes a
    failed segment again under the same ``segment_index``)."""
    for attempt in range(1, attempts + 1):
        try:
            resp = await client.post(
                f"{X_MEDIA_UPLOAD_URL}/{media_id}/append",
                data={"segment_index": str(segment)},
                files={"media": ("chunk", chunk, "application/octet-stream")},
                headers=auth,
            )
        except httpx.TransportError:
            if attempt == attempts:
                raise
        else:
            _raise_if_media_auth_error(resp, "APPEND")
            if resp.status_code in (200, 201, 202, 204):
                return
            if attempt == attempts or resp.status_code < 500:
                logger.warning("X media APPEND failed (seg %d, status=%d): %s", segment, resp.status_code, resp.text[:500])
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Failed to upload media chunk {segment} (X status {resp.status_code}: {resp.text[:500]})",
                )
        await asyncio.sleep(attempt)


async def _append_all(
    client: httpx.AsyncClient, auth: dict, media_id: str, read: ReadRange, total_bytes: int,
    *, segment_bytes: int, at_once: int, attempts: int,
) -> None:
    """Every segment, ``at_once`` in flight: no more than that is ever in memory.
    The first failure stops the rest and is raised."""
    segments = iter(enumerate(range(0, total_bytes, segment_bytes)))

    async def worker() -> None:
        for segment, offset in segments:
            chunk = await read(offset, min(segment_bytes, total_bytes - offset))
            await _append_segment(client, auth, media_id, segment, chunk, attempts)

    tasks = [asyncio.create_task(worker()) for _ in range(at_once)]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _upload_ranges_to_x(
    client: httpx.AsyncClient, access_token: str,
    read: ReadRange, total_bytes: int, mime_type: str, media_category: str,
    *, segment_bytes: int, at_once: int, attempts: int,
) -> str:
    """Chunked upload to the OAuth 2.0 v2 media endpoints.

    initialize → append (``segment_bytes`` each) → finalize → poll STATUS for video/gif.
    Bearer auth. Returns the media id string to attach to ``POST /2/tweets``, never
    while X still processes it: a post with unfinished media is refused for good.

    Each step is its own sub-endpoint. The older ``command=INIT|APPEND|FINALIZE``
    form fields on ``POST /2/media/upload`` are rejected — that path is now the
    single-shot upload, whose schema allows no ``command`` field.
    """
    auth = {"Authorization": f"Bearer {access_token}"}
    logger.info(
        "X media upload (v2): size=%d bytes, mime=%s, category=%s",
        total_bytes, mime_type, media_category,
    )

    # INIT
    init_resp = await client.post(
        f"{X_MEDIA_UPLOAD_URL}/initialize",
        json={
            "total_bytes": total_bytes,
            "media_type": mime_type,
            "media_category": media_category,
        },
        headers=auth,
    )
    _raise_if_media_auth_error(init_resp, "INIT")
    # A step's non-2xx is WARNING, not ERROR: the 502 raised below carries the
    # same status and body to the publisher, which logs the outcome by INFRA
    # The rule (a retried platform transient INFO, an exhausted one ERROR
    # with its stack). An ERROR here would page on the first attempt before the
    # retry's outcome is known (X can answer 503 on /2/media/upload/initialize for
    # a while); the exhausted attempt's ERROR and its failed row still alarm.
    if init_resp.status_code not in (200, 201, 202):
        logger.warning("X media INIT failed (status=%d): %s", init_resp.status_code, init_resp.text[:500])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to init media upload (X status {init_resp.status_code}: {init_resp.text[:500]})",
        )
    media_id = _media_upload_id(init_resp.json())
    if not media_id:
        logger.error("X media INIT returned no media id: %s", init_resp.text[:500])
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="X media upload returned no id")

    await _append_all(client, auth, media_id, read, total_bytes,
                      segment_bytes=segment_bytes, at_once=at_once, attempts=attempts)

    # FINALIZE
    final_resp = await client.post(
        f"{X_MEDIA_UPLOAD_URL}/{media_id}/finalize",
        headers=auth,
    )
    _raise_if_media_auth_error(final_resp, "FINALIZE")
    if final_resp.status_code not in (200, 201, 202):
        logger.warning("X media FINALIZE failed (status=%d): %s", final_resp.status_code, final_resp.text[:500])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to finalize media upload (X status {final_resp.status_code}: {final_resp.text[:500]})",
        )

    # Poll STATUS while X transcodes video/gif (images finalize instantly, no info).
    processing_info = _media_processing_info(final_resp.json())
    misses = 0
    for asked in range(STATUS_ROUNDS + 1):
        state = processing_info.get("state") if processing_info else "succeeded"
        if state == "succeeded":
            return media_id
        if state == "failed":
            error = (processing_info.get("error") or {}).get("message", "Unknown")
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"X media processing failed: {error}",
            )
        if asked == STATUS_ROUNDS:
            break
        await asyncio.sleep(processing_info.get("check_after_secs", 5))
        st_resp = await client.get(
            X_MEDIA_UPLOAD_URL,
            params={"command": "STATUS", "media_id": media_id},
            headers=auth,
        )
        if st_resp.status_code == 200:
            processing_info = _media_processing_info(st_resp.json())
            misses = 0
            continue
        _raise_if_media_auth_error(st_resp, "STATUS")
        misses += 1
        if (st_resp.status_code == 429 or st_resp.status_code >= 500) and misses < STATUS_MISSES:
            continue
        logger.warning("X media STATUS failed (status=%d): %s", st_resp.status_code, st_resp.text[:500])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to check media processing (X status {st_resp.status_code}: {st_resp.text[:500]})",
        )

    logger.warning("X media %s is still processing after %d checks", media_id, STATUS_ROUNDS)
    raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="X is still processing the media")


async def _upload_image_to_x(
    client: httpx.AsyncClient, access_token: str, image_bytes: bytes, mime_type: str,
) -> str:
    """Upload an image via the v2 chunked endpoint. Returns the media id."""
    category = "tweet_gif" if (mime_type or "").endswith("gif") else "tweet_image"
    return await _upload_media_to_x(client, access_token, image_bytes, mime_type, category)


async def _upload_video_to_x(
    client: httpx.AsyncClient, access_token: str, read: ReadRange, total_bytes: int, mime_type: str,
) -> str:
    """Upload a video read range by range, never held whole. Returns the media id."""
    return await _upload_ranges_to_x(
        client, access_token, read, total_bytes, mime_type, "tweet_video",
        segment_bytes=VIDEO_SEGMENT_BYTES, at_once=VIDEO_SEGMENTS_AT_ONCE, attempts=VIDEO_SEGMENT_ATTEMPTS,
    )


#: Alt text on an uploaded image or GIF (v2: ``{"id", "metadata": {"alt_text":
#: {"text"}}}``, text up to 1000 characters).
X_MEDIA_METADATA_URL = "https://api.x.com/2/media/metadata"


async def _set_x_alt_text(
    client: httpx.AsyncClient, access_token: str, media_id: str, alt_text: str,
) -> None:
    """Attach alt text to an uploaded media id before the tweet names it.

    A dead grant raises like every other media step. Any other refusal is
    logged and the post goes out without the alt: it is a description of the
    image, and a published tweet cannot be edited to add it later anyway, so
    failing the whole post over it would cost more than it saves.
    """
    resp = await client.post(
        X_MEDIA_METADATA_URL,
        json={"id": media_id, "metadata": {"alt_text": {"text": alt_text}}},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    _raise_if_media_auth_error(resp, "METADATA")
    if resp.status_code not in (200, 201, 204):
        logger.error(
            "X media metadata failed (status=%d): %s",
            resp.status_code, resp.text[:300],
            extra={"failure_kind": "x_media_alt_text"},
        )
