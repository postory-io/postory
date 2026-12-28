"""Publish one part to Mastodon, and delete one.

A part is a status (``POST /api/v1/statuses``): its text, up to the server's
attachments, its visibility and content warning (``MastodonSettings``, on every
part), and ``in_reply_to_id`` for a thread's later parts (the reply chain).

Media go up first (``POST /api/v2/media``, the alt text as ``description``, and
on part 1's first video the user's cover picture as ``thumbnail``);
the server answers 202 while it still processes a video, GIF or audio file, and
the status waits until each attachment has its ``url`` (``GET /api/v1/media/:id``).

**No duplicate on retry.** A scheduled part carries an ``Idempotency-Key``
built from its delivery row and index (``instagram_publish.part_in_flight``)
and what it sends: Mastodon answers a repeat of the key (within an hour) with
the status the first call made, never a second one. The attachments a part
uploaded are remembered in Redis under the same part, so a retry after a
timeout posts the ones already processed. A synchronous send (no delivery row)
carries no key: a deliberate second publish of the same text must post.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.mastodon import api, instance
from app.services.networks import deletion
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

#: Mastodon's longest alt text (``MediaAttachment::MAX_DESCRIPTION_LENGTH``).
ALT_TEXT_MAX = 1500
MEMORY_PREFIX = "mastodon:media:"
MEMORY_TTL_SECONDS = 6 * 3600
#: How long a part waits for the server to process its media (the publish
#: task's soft limit is 120 s; past it a retryable 502 keeps what went up).
PROCESS_WAIT_SECONDS = 75
POLL_SECONDS = 2
UPLOAD_TIMEOUT_SECONDS = 110.0


def _remember(key: str | None, uploaded: dict[str, str]) -> None:
    if key is None:
        return
    try:
        from app.services.task_redis import get_redis

        get_redis().set(MEMORY_PREFIX + key, json.dumps(uploaded), ex=MEMORY_TTL_SECONDS)
    except Exception:
        logger.error("Mastodon media memory not written for %s", key, exc_info=True)


def _recall(key: str | None) -> dict[str, str]:
    if key is None:
        return {}
    try:
        from app.services.task_redis import get_redis

        raw = get_redis().get(MEMORY_PREFIX + key)
        return json.loads(raw) if raw else {}
    except Exception:
        logger.error("Mastodon media memory unreadable for %s", key, exc_info=True)
        return {}


def idempotency_key(part: str, text: str, media_ids: list[str], reply_to: str | None, settings: dict) -> str:
    """One key per part and what it sends: the same part sent again is the same status."""
    raw = json.dumps([part, text, media_ids, reply_to, settings], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _connection(db: Session, user_id, connection_id) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id,
                SocialConnection.platform == "mastodon")
        .first()
    )
    if connection is None:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Mastodon connection found. Please connect Mastodon first.",
        ), failure_codes.CONNECTION_MISSING)
    return connection


async def _download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(url)
    if response.status_code != 200:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not fetch media for publishing")
    return response.content


async def _wait_processed(http, db, connection, token, media_id: str, uploaded: dict[str, str],
                          part_key: str | None) -> None:
    """Return once the server has the attachment's ``url``; 502 (retried) past the wait. One the server
    could not process (422) is forgotten, so the next try uploads it again."""
    deadline = time.monotonic() + PROCESS_WAIT_SECONDS
    while True:
        try:
            response = await http.get(f"/api/v1/media/{media_id}", headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError:
            raise api.unreachable("Mastodon media check") from None
        if response.status_code == 200:
            if response.json().get("url"):
                return
        elif response.status_code != 206:  # 206: still processing
            if response.status_code == 422:
                _remember(part_key, {k: v for k, v in uploaded.items() if v != media_id})
            api.raise_for(db, connection, token, response, "Mastodon refused the media")
        if time.monotonic() > deadline:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Mastodon is still processing the media. Postory tries again shortly.",
            )
        await asyncio.sleep(POLL_SECONDS)


def _slot(item_id, cover_id: str | None = None) -> str:
    """An attachment's name in the part's memory: a video sent with a cover keeps it in
    its name, so another cover is another upload."""
    return f"{item_id}+cover:{cover_id}" if cover_id else str(item_id)


def _cover(db: Session, user_id, asset_id: str, video_id: str, part_key: str | None):
    """The first video's cover (the ``thumbnail_media_id`` setting) as a media item to
    upload with it; None when that video already went up (a retry: it took its cover then).
    One that can no longer be the cover (``networks/cover_file``) refuses the part before
    any upload, as the preflight said."""
    from app.services.networks.cover_file import cover_asset, cover_problem
    from app.services.publish.media_selection import PublishMedia

    if _slot(video_id, asset_id) in _recall(part_key):
        return None
    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "mastodon")
    if problem is not None:
        code, message = problem
        raise with_failure_code(HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
                                failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable"
                                else failure_codes.CLIENT_ERROR)
    return PublishMedia(asset.id, asset.r2_key, asset.media_type, asset.mime_type, asset.file_size)


async def _upload(http, db, connection, token, media, part_key: str | None, cover=None,
                  cover_id: str | None = None) -> list[str]:
    """Each attachment uploaded once (remembered per part), in order, processed; the
    first video with ``cover`` as its ``thumbnail``."""
    from app.services.r2_storage import generate_presigned_get_url

    uploaded = _recall(part_key)
    first_video = next((str(m.id) for m in media if m.media_type == "video"), None)
    slots = [_slot(m.id, cover_id if str(m.id) == first_video else None) for m in media]
    for item, slot in zip(media, slots):
        if slot in uploaded:
            continue
        raw = await _download(generate_presigned_get_url(item.r2_key))
        data = {"description": item.alt_text[:ALT_TEXT_MAX]} if item.alt_text else {}
        files = {"file": (f"{item.id}", raw, item.mime_type or "application/octet-stream")}
        if cover is not None and str(item.id) == first_video:
            files["thumbnail"] = (f"{cover.id}", await _download(generate_presigned_get_url(cover.r2_key)),
                                  cover.mime_type or "image/jpeg")
        try:
            response = await http.post(
                "/api/v2/media", headers={"Authorization": f"Bearer {token}"}, data=data,
                files=files, timeout=UPLOAD_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError:
            raise api.unreachable("Mastodon media upload") from None
        if response.status_code not in (200, 202):
            api.raise_for(db, connection, token, response, "Mastodon refused the media")
        uploaded[slot] = str(response.json()["id"])
        _remember(part_key, uploaded)
    ids = [uploaded[slot] for slot in slots]
    for media_id in ids:
        await _wait_processed(http, db, connection, token, media_id, uploaded, part_key)
    return ids


async def publish_to_mastodon(
    db: Session, *, user_id: UUID, connection_id: UUID, text: str, post_id: UUID | None,
    delivery_post_id: UUID | str | None, reply_to: str | None, media_ids: list[UUID] | None,
    visibility: str, spoiler_text: str | None,
    alt_texts: dict | None = None, finish_prepare: Callable[[], None] | None = None,
    cover_media_id: str | None = None,
) -> dict:
    """Publish one status: ``{"post_id", "permalink"}``. ``post_id`` (part 1
    only) lends its media when ``media_ids`` is None; ``delivery_post_id`` (every
    part) finds the delivery row the part belongs to. ``cover_media_id`` (part 1
    only) is the first video's cover picture."""
    from app.services.connectors.instagram_publish import part_in_flight
    from app.services.mastodon.rules import media_cap
    from app.services.networks.mastodon import PROVIDER
    from app.services.post_length import grapheme_length, post_length
    from app.services.publish.media_selection import load_publish_media

    text = text or ""
    connection = _connection(db, user_id, connection_id)
    token = api.require_token(connection)
    host = api.host_of(connection)
    limit = PROVIDER.text.publish_limit(connection)
    if post_length("mastodon", text, connection) + grapheme_length(spoiler_text or "") > limit:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Text exceeds this Mastodon server's {limit} character limit",
        ), failure_codes.CLIENT_ERROR)
    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    if not text.strip() and not media:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")
    if len(media) > media_cap(connection) or (len(media) > 1 and any(
            m.media_type in ("video", "audio") or m.mime_type == "image/gif" for m in media)):
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Mastodon post takes images, or one video, GIF or audio file alone.",
        ), failure_codes.CLIENT_ERROR)
    part, _earlier = part_in_flight(db, connection.id, post_id=delivery_post_id)
    video = next((str(m.id) for m in media if m.media_type == "video"), None)
    cover_id = cover_media_id if video is not None and cover_media_id else None
    cover = _cover(db, user_id, cover_id, video, part) if cover_id else None
    if finish_prepare is not None:
        finish_prepare()
    else:
        db.commit()  # no transaction stays open across the server calls

    body: dict = {"status": text, "visibility": visibility}
    if spoiler_text:
        body["spoiler_text"] = spoiler_text
    if reply_to:
        body["in_reply_to_id"] = reply_to
    headers = {"Authorization": f"Bearer {token}"}
    async with instance.client(host) as http:
        if media:
            body["media_ids"] = await _upload(http, db, connection, token, media, part, cover, cover_id)
        if part is not None:
            headers["Idempotency-Key"] = idempotency_key(
                part, text, [str(m.id) for m in media], reply_to,
                {"visibility": visibility, "spoiler_text": spoiler_text,
                 **({"cover": cover_id} if cover_id else {})},
            )
        try:
            response = await http.post("/api/v1/statuses", headers=headers, json=body)
        except httpx.HTTPError:
            raise api.unreachable("Mastodon post") from None
        if response.status_code != 200:
            api.raise_for(db, connection, token, response, "Mastodon refused the post")
    status_body = response.json()
    return {"post_id": str(status_body["id"]), "permalink": _web_address(status_body.get("url"), status_body.get("uri"))}


def _web_address(*values: object) -> str | None:
    """The first https address: the post's link is opened by the app, and the server that names it is anyone's."""
    return next((v for v in values if isinstance(v, str) and v.lower().startswith("https://")), None)


async def delete_from_mastodon(db: Session, connection: SocialConnection, status_id: str) -> str:
    """``DELETE /api/v1/statuses/:id``: ``deletion.DELETED`` or ``ALREADY_GONE``,
    else ``deletion.DeleteFailed`` with its code."""
    if not connection.access_token or connection.token_status not in (None, "valid"):
        raise deletion.DeleteFailed(deletion.AUTH, "Mastodon authorization is gone")
    token = connection.access_token
    host = api.host_of(connection)
    db.commit()  # never hold a transaction across the call
    try:
        async with instance.client(host) as http:
            response = await http.delete(f"/api/v1/statuses/{status_id}",
                                         headers={"Authorization": f"Bearer {token}"})
    except HTTPException as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, str(exc.detail)) from exc
    except httpx.HTTPError as exc:
        raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Mastodon unreachable: {type(exc).__name__}") from exc
    code = response.status_code
    if code == 200:
        return deletion.DELETED
    if code == 404:
        return deletion.ALREADY_GONE
    if code == 401:
        api.mark_revoked(db, connection, token)
        raise deletion.DeleteFailed(deletion.AUTH, "Mastodon answered 401")
    if code == 429:
        raise deletion.DeleteFailed(deletion.RATE_LIMITED, "Mastodon answered 429")
    if code == 403:
        raise deletion.DeleteFailed(deletion.FORBIDDEN, "Mastodon answered 403")
    raise deletion.DeleteFailed(deletion.PLATFORM_ERROR, f"Mastodon answered {code}")
