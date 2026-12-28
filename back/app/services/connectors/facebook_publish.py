"""Publishing to a Facebook Page: text, a link, photos, one video or a reel,
and later parts as comments under part 1 (``thread_mode="comment"``).

Graph v25.0 (Meta's Pages API docs: https://developers.facebook.com/docs/pages-api/posts/):

* text / a link — ``POST /{page}/feed`` with ``message`` (and ``link``: the
  first URL of a text-only post; Facebook draws its preview);
* photos — each ``POST /{page}/photos`` with ``published=false``, then
  ``/feed`` with ``attached_media`` (alt text as ``alt_text_custom``);
* one video — ``POST /{page}/videos`` with ``file_url``;
* a reel — ``/{page}/video_reels`` ``upload_phase=start`` → the hosted-file
  upload to ``rupload.facebook.com`` → ``upload_phase=finish`` published;
* a comment — ``POST /{target}/comments`` (one photo as ``attachment_url``);
* a video's cover (the ``thumbnail_media_id`` setting) —
  ``POST /{video-id}/thumbnails`` with the picture as multipart ``source`` and
  ``is_preferred=true`` (https://developers.facebook.com/docs/graph-api/reference/video/thumbnails/,
  ≤10 MB; the reels guide links its "custom cover photo" there): a reel's
  between its upload and its finish, a video post's once ``/videos`` answered.
  ``/videos``' own ``thumb`` would need the video sent as multipart too; we
  send ``file_url``. The cover never risks the post: it goes outside the
  guarded send, and a refused one leaves the video without it (a warning).

**No duplicate on retry.** Graph takes no idempotency key, so the send keeps a
journal in Redis keyed by the part in flight — its delivery row and index
(``instagram_publish.part_in_flight``) and what it sends (``_journal_key``): the
unpublished photo ids and the reel's video id as soon as Facebook gives them
(reused, never uploaded twice), ``sent_at`` just before the call that
publishes, and the result once Facebook answers — a retry between that answer
and the publisher's checkpoint (``chain.record_part``) returns it, sending
nothing. A send whose answer never came (a timeout, a worker killed) leaves
``sent_at``; the retry first looks for what that call may have made — the
Page's own posts since then carrying our photo ids or our exact text, a comment
by the Page with our text that is no earlier part's, the reel's processing state — and returns that post
instead of sending again. Unknown is not absent: a lookup that fails is a
retryable 502, never a second send. A refusal clears the journal; so does a
success with no delivery row (a synchronous send: no retry to guard, and a
deliberate second publish of the same text must post).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.connectors.facebook_graph import (
    PERM_ENGAGEMENT,
    PERM_POSTS,
    raise_graph_error,
    require_page_token,
)
from app.services.networks.facebook import PROVIDER as FACEBOOK
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

JOURNAL_PREFIX = "fb:send:"
JOURNAL_TTL_SECONDS = 24 * 3600
#: How far before ``sent_at`` a found post may be dated (clock skew).
_LOOKBACK_SECONDS = 120
#: How long a video sent with a lost answer may stay unlisted before it is sent
#: again: Facebook lists a Page video only once it is processed (seen live 11-21,
#: a retry 10 s later missed it and posted it twice). The publisher retries at
#: +60 s and +5 min (a scheduled post later too), so the first retry waits and
#: the second looks again.
_VIDEO_SETTLE_SECONDS = 300
#: How long a reel's processing is watched before the part is returned (the
#: publish task's soft limit is 120 s; Facebook publishes it once processed).
_REEL_POLL_SECONDS = 60
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_URL_TRAILING = ".,;:!?)]}"


def first_link(text: str) -> str | None:
    match = _URL_RE.search(text or "")
    return match.group(0).rstrip(_URL_TRAILING) if match else None


def _journal_key(connection_id, *parts) -> str:
    digest = hashlib.sha256(json.dumps([str(connection_id), *parts], default=str).encode()).hexdigest()
    return f"{JOURNAL_PREFIX}{digest}"


class _Journal:
    """One send's facts in Redis. Redis down: the send goes on unjournaled (logged).
    ``durable``: keyed by a delivery row, so a success is kept for the retry."""

    def __init__(self, key: str, *, durable: bool = False) -> None:
        self.key = key
        self.durable = durable
        self.data: dict = {}
        try:
            from app.services.task_redis import get_redis

            raw = get_redis().get(key)
            self.data = json.loads(raw) if raw else {}
        except Exception:
            logger.error("Facebook send journal unreadable; a retry cannot dedupe", exc_info=True)

    def save(self, **values) -> None:
        self.data.update(values)
        try:
            from app.services.task_redis import get_redis

            get_redis().set(self.key, json.dumps(self.data), ex=JOURNAL_TTL_SECONDS)
        except Exception:
            logger.error("Facebook send journal not written; a retry cannot dedupe", exc_info=True)

    def clear(self) -> None:
        try:
            from app.services.task_redis import get_redis

            get_redis().delete(self.key)
        except Exception:
            logger.error("Facebook send journal not cleared", exc_info=True)

    def done(self, result: dict) -> dict:
        """The part went out: kept for a retry before the checkpoint, else cleared."""
        if self.durable:
            self.data = {}
            self.save(result=result)
        else:
            self.clear()
        return result


def _graph() -> str:
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    return FACEBOOK_GRAPH


def _absolute(url: str | None) -> str | None:
    if not url:
        return None
    return f"https://www.facebook.com{url}" if url.startswith("/") else url


def _created(value) -> float | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except (TypeError, ValueError):
        return None


def _target_ids(attachments) -> set[str]:
    """Every ``target.id`` in a post's attachments (photos nest as subattachments)."""
    found: set[str] = set()
    for item in (attachments or {}).get("data") or []:
        target = (item.get("target") or {}).get("id")
        if target:
            found.add(str(target))
        found |= _target_ids(item.get("subattachments"))
    return found


async def _call(client, method, url, *, db, connection, what, permission, **kwargs) -> dict:
    """One Graph write: its JSON on 200, else the mapped exception. A transport
    error propagates as it is: the outcome is unknown and the journal keeps it."""
    resp = await client.request(method, url, **kwargs)
    if resp.status_code != 200:
        raise_graph_error(db, connection, resp, what, permission=permission)
    try:
        return resp.json()
    except ValueError:
        return {}


async def _permalink(client, object_id: str, token: str) -> str | None:
    try:
        resp = await client.get(f"{_graph()}/{object_id}", params={"fields": "permalink_url", "access_token": token})
        if resp.status_code == 200:
            return _absolute(resp.json().get("permalink_url"))
    except Exception:
        logger.warning("Facebook permalink read failed for %s", object_id)
    return None


def _squash(text: str) -> str:
    return " ".join((text or "").split())


def _same_text(live: str, sent: str) -> bool:
    """Whether a live post's ``message`` is the text we sent: Facebook drops a
    link it renders as the card (seen live 11-21: the trailing URL was gone)."""
    link = first_link(sent)
    return _squash(live) in {_squash(sent), _squash(sent.replace(link, "")) if link else _squash(sent)}


def _unknown() -> HTTPException:
    logger.warning("Facebook: the lookup of an earlier send failed; retrying later, not sending twice")
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Facebook did not say whether the earlier send landed. Postory checks again before sending it twice.",
    )


async def _listed(client, url: str, params: dict) -> list:
    """A lookup's ``data``. Unknown is not absent: a failed read (an error answer,
    a transport error) is a retryable 502 with the journal kept, never a resend."""
    try:
        resp = await client.get(url, params=params)
        rows = (resp.json().get("data") or []) if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        rows = None
    if rows is None:
        raise _unknown()
    return rows


async def _find_post(client, page_id: str, token: str, since: float, text: str, photo_ids: list[str]) -> dict | None:
    """The Page's own post a lost ``/feed`` call made: our photos, else our text."""
    for post in await _listed(client, f"{_graph()}/{page_id}/published_posts", {
        "fields": "id,message,created_time,permalink_url,attachments{target{id},subattachments{target{id}}}",
        "since": int(since), "limit": 25, "access_token": token,
    }):
        created = _created(post.get("created_time"))
        if created is not None and created < since:
            continue
        ours = bool(photo_ids) and bool(set(photo_ids) & _target_ids(post.get("attachments")))
        if ours or (not photo_ids and _same_text(post.get("message") or "", text)):
            return {"post_id": post["id"], "permalink": _absolute(post.get("permalink_url"))}
    return None


async def _find_video(client, page_id: str, token: str, since: float, text: str) -> dict | None:
    for video in await _listed(client, f"{_graph()}/{page_id}/videos", {
        "fields": "id,description,created_time,permalink_url", "limit": 25, "access_token": token,
    }):
        created = _created(video.get("created_time"))
        if created is not None and created >= since and (video.get("description") or "") == text:
            return {"post_id": video["id"], "permalink": _absolute(video.get("permalink_url"))}
    return None


async def _find_comment(client, target: str, page_id: str, token: str, since: float, text: str,
                        exclude: frozenset[str] = frozenset()) -> dict | None:
    """The Page's comment with our text under ``target`` since ``since``, not
    one of ``exclude`` (an earlier part's). Every page back to ``since`` is
    read; two such comments are a retryable 502, never a guess."""
    from app.services.connectors.instagram_publish import window_rows

    found: dict[str, dict] = {}
    for comment, _at in await window_rows(client, f"{_graph()}/{target}/comments", {
        "fields": "id,message,from{id},created_time,permalink_url", "order": "reverse_chronological",
        "filter": "stream", "limit": 25, "access_token": token,
    }, since=since, field="created_time", unread=_unknown):
        if (comment.get("id") and str(comment["id"]) not in exclude
                and str((comment.get("from") or {}).get("id")) == str(page_id) and (comment.get("message") or "") == text):
            found[str(comment["id"])] = {"post_id": comment["id"], "permalink": _absolute(comment.get("permalink_url"))}
    if len(found) > 1:
        logger.warning("Facebook: %d unrecorded comments match a lost send under %s; not choosing one", len(found), target)
        raise _unknown()
    return next(iter(found.values()), None)


async def _send(journal: _Journal, find: Callable, send: Callable, *, settle_seconds: float = 0) -> dict:
    """The publishing call, guarded: a lost earlier call is looked up first;
    not found within ``settle_seconds`` of it, the part is retried later (502)
    rather than sent twice. (A stored result returns before any call:
    ``publish_to_facebook``.)"""
    sent_at = journal.data.get("sent_at")
    if sent_at:
        found = await find(float(sent_at) - _LOOKBACK_SECONDS)
        if found is not None:
            logger.info("Facebook: the earlier send landed as %s; not sending again", found["post_id"])
            return journal.done(found)
        if time.time() - float(sent_at) < settle_seconds:
            logger.warning("Facebook: an earlier send is not listed yet; retrying later, not sending twice")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Facebook may still be processing the video sent earlier. Postory checks again before sending it twice.",
            )
    journal.save(sent_at=time.time())
    try:
        result = await send()
    except HTTPException:
        journal.clear()  # Facebook answered: nothing was made
        raise
    return journal.done(result)


async def publish_to_facebook(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None = None,
    reply_to_id: str | None = None,
    media_ids: list[UUID] | None = None,
    post_type: str = "post",
    alt_texts: dict | None = None,
    finish_prepare: Callable[[], None] | None = None,
    cover_media_id: str | None = None,
) -> dict:
    """Publish one part to a Page: ``{"post_id", "permalink"}``.

    ``reply_to_id`` set: the part is a comment under that post (a later part
    or the first comment). ``post_type`` ``reel``: one video, as a reel.
    ``cover_media_id``: a library picture, the video's cover (:func:`_cover`);
    ignored on a part with no video.
    """
    text = text or ""
    if len(text) > FACEBOOK.text.limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text exceeds Facebook's 63,206 character limit",
        )
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "facebook",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Facebook Page connection found. Please connect the Page first.",
        )
    token = require_page_token(connection)
    page_id = connection.platform_user_id

    from app.services.publish.media_selection import load_publish_media
    from app.services.r2_storage import generate_presigned_get_url

    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    urls = {str(m.id): generate_presigned_get_url(m.r2_key) for m in media}
    videos = [m for m in media if m.media_type == "video"]
    photos = [m for m in media if m.media_type != "video"]
    if not text.strip() and not media:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")
    if videos and (photos or len(videos) > 1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Facebook post carries photos or one video, not both.",
        )
    if post_type == "reel" and not videos and not reply_to_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A Facebook reel needs one video.")
    if reply_to_id and (videos or len(photos) > 1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Facebook comment carries one photo at most.",
        )
    from app.services.connectors.instagram_publish import part_in_flight

    part, earlier = part_in_flight(db, connection.id, post_id=post_id, root_id=None if post_id else reply_to_id)
    cover_id = str(cover_media_id) if cover_media_id and videos and not reply_to_id else None

    # The setting's id, not its file, keys the send: a changed cover is a change, a deleted one is not.
    sent = [text, [str(m.id) for m in media], *([cover_id] if cover_id else [])]
    journal = _Journal(
        _journal_key(connection.id, part, reply_to_id, post_type, *sent) if part
        else _journal_key(connection.id, post_id, reply_to_id, post_type, *sent),
        durable=part is not None,
    )
    if journal.data.get("result"):
        logger.info("Facebook: part %s already went out as %s; not sending again", part, journal.data["result"]["post_id"])
        return journal.data["result"]
    cover = _cover(db, user_id, cover_id, journal, post_id)
    if finish_prepare is not None:
        finish_prepare()
    else:
        db.commit()  # no transaction stays open across the Graph calls
    graph = _graph()
    common = {"db": db, "connection": connection}
    async with httpx.AsyncClient(timeout=60.0) as client:
        if reply_to_id:
            body = {"message": text, **({"attachment_url": urls[str(photos[0].id)]} if photos else {})}

            async def comment() -> dict:
                data = await _call(client, "POST", f"{graph}/{reply_to_id}/comments", **common,
                                   what="Facebook refused the comment", permission=PERM_ENGAGEMENT,
                                   params={"access_token": token}, json=body)
                return {"post_id": data.get("id"), "permalink": await _permalink(client, data.get("id"), token)}

            return await _send(journal, lambda since: _find_comment(client, reply_to_id, page_id, token, since, text,
                                                                    earlier), comment)

        if videos and post_type == "reel":
            return await _reel(client, journal, common, page_id, token, text, urls[str(videos[0].id)], cover)

        if videos:
            async def video() -> dict:
                data = await _call(client, "POST", f"{graph}/{page_id}/videos", **common,
                                   what="Facebook refused the video", permission=PERM_POSTS,
                                   params={"access_token": token},
                                   json={"file_url": urls[str(videos[0].id)], "description": text, "published": True})
                vid = data.get("id")
                return {"post_id": vid, "permalink": await _permalink(client, vid, token)
                        or f"https://www.facebook.com/{page_id}/videos/{vid}"}

            result = await _send(journal, lambda since: _find_video(client, page_id, token, since, text), video,
                                 settle_seconds=_VIDEO_SETTLE_SECONDS)
            if cover is not None:  # the video is up: its cover can only fail alone
                await _set_cover(client, common, token, result["post_id"], cover)
            return result

        # Photos, unpublished, each uploaded once: the journal keeps their ids.
        uploaded: dict = dict(journal.data.get("photos") or {})
        for m in photos:
            if str(m.id) in uploaded:
                continue
            payload = {"url": urls[str(m.id)], "published": False}
            if m.alt_text and FACEBOOK.offers("alt_text"):
                payload["alt_text_custom"] = m.alt_text
            data = await _call(client, "POST", f"{graph}/{page_id}/photos", **common,
                               what="Facebook refused the photo", permission=PERM_POSTS,
                               params={"access_token": token}, json=payload)
            uploaded[str(m.id)] = data.get("id")
            journal.save(photos=uploaded)
        photo_ids = [uploaded[str(m.id)] for m in photos]
        feed: dict = {"message": text, "published": True}
        if photo_ids:
            feed["attached_media"] = [{"media_fbid": pid} for pid in photo_ids]
        elif first_link(text):
            feed["link"] = first_link(text)

        async def post() -> dict:
            data = await _call(client, "POST", f"{graph}/{page_id}/feed", **common,
                               what="Facebook refused the post", permission=PERM_POSTS,
                               params={"access_token": token}, json=feed)
            pid = data.get("id")
            return {"post_id": pid, "permalink": await _permalink(client, pid, token)}

        return await _send(journal, lambda since: _find_post(client, page_id, token, since, text, photo_ids), post)


def _cover(db: Session, user_id: UUID, asset_id: str | None, journal: _Journal, post_id):
    """The video's cover picture (the ``thumbnail_media_id`` setting), None when none is set.
    One that can no longer be the cover (``networks/cover_file``) refuses the delivery while
    nothing of it went out, as the preflight said; once something did (the journal holds a
    send), the delivery goes on without it, never stuck on a picture."""
    if not asset_id:
        return None
    from app.services.networks.cover_file import cover_asset, cover_problem
    from app.services.publish.media_selection import PublishMedia

    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "facebook")
    if problem is None:
        return PublishMedia(asset.id, asset.r2_key, asset.media_type, asset.mime_type, asset.file_size)
    code, message = problem
    if journal.data:
        logger.warning("Facebook delivery for post %s: its cover can't go (%s); going on without it", post_id, code)
        return None
    raise with_failure_code(HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
                            failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable"
                            else failure_codes.CLIENT_ERROR)


async def _set_cover(client, common: dict, token: str, video_id: str, cover) -> bool:
    """``POST /{video-id}/thumbnails``: the picture as ``source``, preferred. True once
    Facebook took it; a refusal or a read that fails is a warning, never the part's failure."""
    import io

    from app.services.r2_storage import download_fileobj

    try:
        buffer = io.BytesIO()
        await asyncio.to_thread(download_fileobj, cover.r2_key, buffer)
        name = "cover.png" if cover.mime_type == "image/png" else "cover.jpg"
        await _call(client, "POST", f"{_graph()}/{video_id}/thumbnails", **common,
                    what="Facebook refused the video's cover", permission=PERM_ENGAGEMENT,
                    params={"access_token": token}, data={"is_preferred": "true"},
                    files={"source": (name, buffer.getvalue(), cover.mime_type or "image/jpeg")})
        return True
    except Exception as exc:  # the video is up: it goes out without the cover
        logger.warning("Facebook: video %s went out without its cover (%s)", video_id,
                       getattr(exc, "detail", None) or type(exc).__name__)
        return False


async def _reel_state(client, video_id: str, token: str) -> dict | None:
    """The reel's ``status``; None when Facebook did not answer."""
    try:
        resp = await client.get(f"{_graph()}/{video_id}", params={"fields": "status", "access_token": token})
        return (resp.json().get("status") or {}) if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def _phase(state: dict, name: str) -> str | None:
    return (state.get(name) or {}).get("status")


def _reel_pending(video_id: str) -> HTTPException:
    """Not confirmed published: retried later with ``video_id`` kept, never sent again."""
    logger.warning("Facebook: reel %s is not confirmed published yet; checking again later", video_id)
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Facebook is still publishing the reel. Postory checks again before sending it twice.",
    )


def _reel_result(video_id: str) -> dict:
    return {"post_id": video_id, "permalink": f"https://www.facebook.com/reel/{video_id}"}


def _reel_failed(state: dict) -> bool:
    return state.get("video_status") == "error" or _phase(state, "processing_phase") == "error"


async def _reel(client, journal: _Journal, common: dict, page_id: str, token: str, text: str, url: str,
                cover=None) -> dict:
    """A reel: start → hosted-file upload → its cover, if any → finish, then watch its processing.
    The first attempt succeeds only once ``publishing_phase`` is complete;
    until then a retryable 502 keeps the video id. A retry of a reel already
    finished returns it as published unless Facebook reports an error:
    processing can outlast every retry, and Facebook publishes it after.
    https://developers.facebook.com/docs/video-api/guides/reels-publishing"""
    from app.services.connectors.meta_oauth import GRAPH_VERSION

    graph = _graph()
    video_id = journal.data.get("video_id")
    state: dict = {}
    if video_id:
        state = await _reel_state(client, video_id, token)
        if state is None:
            raise _reel_pending(video_id)  # unknown is not unsent
    if video_id and (journal.data.get("finished") or _phase(state, "publishing_phase") in ("complete", "in_progress")):
        logger.info("Facebook: reel %s was already finished; not sending again", video_id)
        if _reel_failed(state):
            journal.clear()
            raise _reel_error()
        if _phase(state, "publishing_phase") != "complete":
            logger.warning("Facebook: reel %s is finished and still processing (%s); returned as published",
                           video_id, _phase(state, "processing_phase"))
        return journal.done(_reel_result(video_id))
    if not video_id:
        data = await _call(client, "POST", f"{graph}/{page_id}/video_reels", **common,
                           what="Facebook refused the reel", permission=PERM_POSTS,
                           params={"access_token": token}, json={"upload_phase": "start"})
        video_id = data.get("video_id")
        journal.save(video_id=video_id)
    if _phase(state, "uploading_phase") != "complete":
        await _call(client, "POST", f"https://rupload.facebook.com/video-upload/{GRAPH_VERSION}/{video_id}",
                    **common, what="Facebook refused the reel's video", permission=PERM_POSTS,
                    headers={"Authorization": f"OAuth {token}", "file_url": url})
    if cover is not None and not journal.data.get("cover"):  # before finish: the reel goes live with it
        if await _set_cover(client, common, token, video_id, cover):
            journal.save(cover=True)
    await _call(client, "POST", f"{graph}/{page_id}/video_reels", **common,
                what="Facebook refused the reel", permission=PERM_POSTS,
                params={"access_token": token, "upload_phase": "finish", "video_id": video_id,
                        "video_state": "PUBLISHED", "description": text})
    journal.save(finished=True)
    deadline = time.monotonic() + _REEL_POLL_SECONDS
    while time.monotonic() < deadline:
        state = await _reel_state(client, video_id, token) or {}
        if _reel_failed(state):
            journal.clear()
            raise _reel_error()
        if _phase(state, "publishing_phase") == "complete":
            return journal.done(_reel_result(video_id))
        await asyncio.sleep(5)
    raise _reel_pending(video_id)


def _reel_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Facebook could not process the reel's video. Reels need an MP4 of 3-90 seconds, 9:16.",
    )
