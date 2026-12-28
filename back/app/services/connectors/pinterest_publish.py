"""Publishing a Pin and deleting one (Pinterest API v5).

* An image Pin — ``POST /pins`` with ``media_source`` ``image_url`` (a presigned
  link to the file, which Pinterest fetches); 2-5 images — ``multiple_image_urls``
  (a carousel Pin);
* a video Pin — ``POST /media`` (``media_type=video``) registers the upload,
  the file goes to its ``upload_url`` with its ``upload_parameters`` (an S3 form
  POST), ``GET /media/{id}`` is watched until ``succeeded``, then ``POST /pins``
  with ``video_id``. Its cover: the picture the user set
  (``thumbnail_media_id``, a library file) as ``cover_image_url``, a presigned
  link Pinterest fetches; else the frame they picked as
  ``cover_image_key_frame_time`` (whole seconds; 0, the first frame, by default);
* the Pin carries ``board_id`` (the user's pick), ``title`` (≤ 100), ``link``
  (the destination, ≤ 2048), ``description`` (the post's text) and ``alt_text``
  (an image Pin's alt text, ≤ 500);
* ``DELETE /pins/{id}``: 204, a 404 is already gone.

**No duplicate on retry.** Pinterest takes no idempotency key, so the send
keeps a journal in Redis keyed by the part in flight (its delivery row and
index, ``instagram_publish.part_in_flight``) and what it sends: the video's
``media_id`` once registered (never uploaded twice), ``sent_at`` just before
``POST /pins``, and the result once Pinterest answers — a retry before the
publisher's checkpoint returns it, sending nothing. A create whose answer never
came leaves ``sent_at``: the retry first reads the account's newest Pins
(``GET /pins``) for one on our board, made since then, with our description and
title, and returns it. Pinterest makes a Pin synchronously, so one not listed
was not made; a lookup that fails is a retryable 502, never a second create.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import pinterest
from app.services.networks.deletion import ALREADY_GONE, DELETED, DeleteFailed
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

JOURNAL_PREFIX = "pin:send:"
JOURNAL_TTL_SECONDS = 24 * 3600
#: How far before ``sent_at`` a found Pin may be dated (clock skew).
_LOOKBACK_SECONDS = 120
#: How long a video's processing is watched before the part is retried later
#: with its ``media_id`` kept (the publish task's soft limit is 120 s).
_VIDEO_POLL_SECONDS = 60
_VIDEO_POLL_EVERY = 5


def pin_url(pin_id: str) -> str:
    return f"https://www.pinterest.com/pin/{pin_id}/"


class _Journal:
    """One send's facts in Redis. Redis down: the send goes on unjournaled (logged).
    ``durable``: keyed by a delivery row, so a success is kept for the retry."""

    def __init__(self, key: str, *, durable: bool) -> None:
        self.key = key
        self.durable = durable
        self.data: dict = {}
        try:
            from app.services.task_redis import get_redis

            raw = get_redis().get(key)
            self.data = json.loads(raw) if raw else {}
        except Exception:
            logger.error("Pinterest send journal unreadable; a retry cannot dedupe", exc_info=True)

    def save(self, **values) -> None:
        self.data.update(values)
        try:
            from app.services.task_redis import get_redis

            get_redis().set(self.key, json.dumps(self.data), ex=JOURNAL_TTL_SECONDS)
        except Exception:
            logger.error("Pinterest send journal not written; a retry cannot dedupe", exc_info=True)

    def forget_upload(self) -> None:
        """The registered video is dead: the next try registers a new one. ``sent_at`` stays."""
        for name in ("media_id", "upload_url", "upload_parameters", "uploaded"):
            self.data.pop(name, None)
        self.save()

    def clear(self) -> None:
        try:
            from app.services.task_redis import get_redis

            get_redis().delete(self.key)
        except Exception:
            logger.error("Pinterest send journal not cleared", exc_info=True)

    def done(self, result: dict) -> dict:
        if self.durable:
            self.data = {}
            self.save(result=result)
        else:
            self.clear()
        return result


def _journal_key(*parts) -> str:
    digest = hashlib.sha256(json.dumps([str(p) for p in parts]).encode()).hexdigest()
    return f"{JOURNAL_PREFIX}{digest}"


def _created(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _unknown() -> HTTPException:
    logger.warning("Pinterest: the lookup of an earlier send failed; retrying later, not sending twice")
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Pinterest did not say whether the earlier Pin was made. Postory checks again before sending it twice.",
    )


async def _find_pin(client, token: str, since: float, pin: dict) -> dict | None:
    """The account's Pin a lost ``POST /pins`` made: on our board, since then,
    with our description and title."""
    try:
        response = await client.get(f"{pinterest.api_base()}/pins", headers=pinterest.bearer(token),
                                    params={"page_size": 25})
        rows = (response.json().get("items") or []) if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        rows = None
    if rows is None:
        raise _unknown()
    for row in rows:
        created = _created(row.get("created_at"))
        if created is not None and created < since:
            continue
        if (str(row.get("board_id")) == str(pin["board_id"])
                and (row.get("description") or "") == (pin.get("description") or "")
                and (row.get("title") or "") == (pin.get("title") or "")):
            return {"post_id": str(row["id"]), "permalink": pin_url(str(row["id"]))}
    return None


async def _upload_video(client, db, connection, token: str, journal: _Journal, r2_key: str) -> str:
    """Register the video once (its ``media_id`` journaled) and send the file;
    an upload already sent is not sent again."""
    from app.services.r2_storage import download_fileobj

    media_id = journal.data.get("media_id")
    if media_id and journal.data.get("uploaded"):
        return media_id
    base = pinterest.api_base()
    if not media_id:
        response = await client.post(f"{base}/media", headers=pinterest.bearer(token), json={"media_type": "video"})
        if response.status_code == 401:
            pinterest.expire_dead_grant(db, connection, token)
        if response.status_code not in (200, 201):
            raise pinterest.refused(response, what="the video upload")
        body = response.json()
        media_id = str(body["media_id"])
        journal.save(media_id=media_id, upload_url=body.get("upload_url"),
                     upload_parameters=body.get("upload_parameters") or {})
    with tempfile.TemporaryFile() as handle:
        await asyncio.to_thread(download_fileobj, r2_key, handle)
        handle.seek(0)
        form = {k: str(v) for k, v in (journal.data.get("upload_parameters") or {}).items() if k}
        upload = await client.post(journal.data["upload_url"], data=form, files={"file": handle}, timeout=600.0)
    if upload.status_code >= 300:
        logger.warning("Pinterest video upload refused: %s %s", upload.status_code, upload.text[:300])
        journal.forget_upload()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Pinterest did not take the video file. Postory tries again.")
    journal.save(uploaded=True)
    return media_id


async def _video_ready(client, token: str, media_id: str, journal: _Journal) -> None:
    """Wait for ``succeeded``; ``failed`` is terminal, still processing a 502 (retried, media kept)."""
    deadline = time.monotonic() + _VIDEO_POLL_SECONDS
    while True:
        try:
            response = await client.get(f"{pinterest.api_base()}/media/{media_id}", headers=pinterest.bearer(token))
            state = response.json().get("status") if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            state = None
        if state == "succeeded":
            return
        if state == "failed":
            journal.forget_upload()
            raise CodedHTTPException(422, detail="Pinterest could not process the video. Pins take MP4, MOV or M4V "
                                     "videos of 4 seconds to 15 minutes.", code="pinterest_video_failed")
        if time.monotonic() >= deadline:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Pinterest is still processing the video. Postory checks again shortly.")
        await asyncio.sleep(_VIDEO_POLL_EVERY)


def _frame_seconds(cover_frame_ms: int | None) -> int:
    """The picked frame in Pinterest's whole seconds, the nearest one (past the end: its last frame)."""
    return max(0, (int(cover_frame_ms or 0) + 500) // 1000)


def _cover(db: Session, user_id: UUID, asset_id: str, journal: _Journal):
    """A video Pin's cover picture (the ``thumbnail_media_id`` setting) as its library file.
    One that can no longer be the cover (``networks/cover_file``) refuses the delivery while
    no Pin was sent for it, as the preflight said; once one may have been (``sent_at``, a
    ``result``), the
    delivery goes on without it — never stuck on a picture, never a second Pin."""
    from app.services.networks.cover_file import cover_asset, cover_problem

    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "pinterest")
    if problem is None:
        return asset
    code, message = problem
    if journal.data.get("sent_at") or journal.data.get("result"):
        logger.warning("Pinterest: the cover of a Pin already sent can't go (%s); going on without it", code)
        return None
    raise with_failure_code(HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
                            failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable" else failure_codes.CLIENT_ERROR)


async def publish_to_pinterest(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None = None,
    media_ids: list[UUID] | None = None,
    board_id: str | None = None,
    title: str | None = None,
    link: str | None = None,
    alt_texts: dict | None = None,
    finish_prepare: Callable[[], None] | None = None,
    cover_media_id: str | None = None,
    cover_frame_ms: int = 0,
) -> dict:
    """Publish one Pin: ``{"post_id", "permalink"}``. ``cover_media_id`` (a library
    file's id) and ``cover_frame_ms``: a video Pin's cover, the picture over the frame."""
    from app.services.networks.pinterest import PROVIDER as PINTEREST
    from app.services.publish.media_selection import load_publish_media
    from app.services.r2_storage import generate_presigned_get_url

    text = text or ""
    if len(text) > PINTEREST.text.limit:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Text exceeds Pinterest's 500 character description limit")
    if not board_id:
        raise CodedHTTPException(422, detail="Choose a Pinterest board for this Pin.", code="pinterest_board_required")
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id,
                SocialConnection.platform == "pinterest")
        .first()
    )
    if not connection:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="No Pinterest connection found. Please connect Pinterest first.")
    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    videos = [m for m in media if m.media_type == "video"]
    images = [m for m in media if m.media_type != "video"]
    if not media:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A Pin needs an image or a video.")
    if videos and (images or len(videos) > 1):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="A Pin carries 1-5 images or one video, not both.")
    if len(images) > PINTEREST.media.max_images:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A Pin carries at most 5 images.")

    from app.services.connectors.instagram_publish import part_in_flight

    part, _earlier = part_in_flight(db, connection.id, post_id=post_id)
    cover_id = (cover_media_id or None) if videos else None
    frame = _frame_seconds(cover_frame_ms) if videos and not cover_id else 0
    sent = [board_id, title, link, text, [str(m.id) for m in media]]
    if cover_id:  # a changed cover is a change; a Pin without one keys as it always did
        sent.append(["cover", str(cover_id)])
    elif frame:
        sent.append(["frame", frame])
    journal = _Journal(_journal_key(connection.id, part or post_id, *sent), durable=part is not None)
    cover = _cover(db, user_id, cover_id, journal) if cover_id else None
    cover_key = cover.r2_key if cover is not None else None
    if finish_prepare is not None:
        finish_prepare()
    else:
        db.commit()  # no transaction stays open across the Pinterest calls
    token = await pinterest.usable_token(db, connection)  # refreshes when due; commits

    if journal.data.get("result"):
        logger.info("Pinterest: part %s already went out as %s; not sending again", part, journal.data["result"]["post_id"])
        return journal.data["result"]

    pin: dict = {"board_id": board_id}
    if text:
        pin["description"] = text
    if title:
        pin["title"] = title
    if link:
        pin["link"] = link
    async with httpx.AsyncClient(timeout=60.0) as client:
        if videos:
            media_id = await _upload_video(client, db, connection, token, journal, videos[0].r2_key)
            await _video_ready(client, token, media_id, journal)
            pin["media_source"] = {"source_type": "video_id", "media_id": media_id}
            if cover_key:  # Pinterest's schema names no rule between the two: only one is ever sent
                pin["media_source"]["cover_image_url"] = generate_presigned_get_url(cover_key)
            else:
                pin["media_source"]["cover_image_key_frame_time"] = frame
        elif len(images) == 1:
            pin["media_source"] = {"source_type": "image_url", "url": generate_presigned_get_url(images[0].r2_key)}
            if images[0].alt_text:
                pin["alt_text"] = images[0].alt_text[:PINTEREST.media.alt_text_max]
        else:
            pin["media_source"] = {"source_type": "multiple_image_urls",
                                   "items": [{"url": generate_presigned_get_url(m.r2_key)} for m in images]}

        sent_at = journal.data.get("sent_at")
        if sent_at:
            found = await _find_pin(client, token, float(sent_at) - _LOOKBACK_SECONDS, pin)
            if found is not None:
                logger.info("Pinterest: the earlier create landed as %s; not sending again", found["post_id"])
                return journal.done(found)
        journal.save(sent_at=time.time())
        response = await client.post(f"{pinterest.api_base()}/pins", headers=pinterest.bearer(token), json=pin)
        if response.status_code >= 500:
            raise pinterest.refused(response, what="the Pin")  # unknown outcome: sent_at kept, looked up first
        if response.status_code not in (200, 201):
            journal.clear()  # Pinterest answered: nothing was made
            if response.status_code == 401:
                pinterest.expire_dead_grant(db, connection, token)
            raise pinterest.refused(response, what="the Pin")
        pin_id = str(response.json()["id"])
    return journal.done({"post_id": pin_id, "permalink": pin_url(pin_id)})


async def delete_from_pinterest(db: Session, account, platform_post_id: str) -> str:
    """``DELETE /pins/{id}``: ``DELETED``, ``ALREADY_GONE`` on 404, else
    ``DeleteFailed`` with its code (the status Pinterest answered, never its words)."""
    from app.services.networks import deletion

    try:
        token = await pinterest.usable_token(db, account)
    except HTTPException as exc:
        code = deletion.AUTH if exc.status_code == 401 else deletion.PLATFORM_ERROR
        raise DeleteFailed(code, "Pinterest authorization unusable") from exc
    async with httpx.AsyncClient(timeout=pinterest.TIMEOUT) as client:
        try:
            response = await client.delete(f"{pinterest.api_base()}/pins/{platform_post_id}",
                                           headers=pinterest.bearer(token))
        except httpx.HTTPError as exc:
            raise DeleteFailed(deletion.PLATFORM_ERROR, f"Pinterest unreachable: {type(exc).__name__}") from exc
    if response.status_code in (200, 204):
        return DELETED
    if response.status_code == 404:
        return ALREADY_GONE
    if response.status_code == 401:
        pinterest.expire_dead_grant(db, account, token)
        raise DeleteFailed(deletion.AUTH, "Pinterest refused the token")
    if response.status_code == 429:
        raise DeleteFailed(deletion.RATE_LIMITED, "Pinterest rate limit")
    if response.status_code == 403:
        raise DeleteFailed(deletion.FORBIDDEN, "Pinterest forbade the delete")
    raise DeleteFailed(deletion.PLATFORM_ERROR, f"Pinterest answered {response.status_code}")
