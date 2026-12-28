"""A YouTube video: the resumable ``videos.insert`` from R2 over several publish runs.

YouTube takes no file by URL, a publish task lives 120 s and a video may be
gigabytes, so the upload spans runs (``services/publish/async_delivery``; plan
decisions 5–8). The checkpoint is the delivery row's
``confirmed_settings["youtube_state"]``:

* ``session_uri``, ``size``, ``started_at`` — the resumable session, created
  once and written before its first byte. YouTube lists the video in Studio
  ("Processing will begin shortly") from the session on, before any byte
  (proven 2026-11-25), and ``youtube.upload`` cannot delete it: from here the
  delivery is committed (``YouTubeProvider.transfer_committed``) — a cancel is
  only recorded and the upload runs to its end; before it, a cancel ends the
  delivery cleanly. A session that expired (404/410) is started again only
  while completion is excluded (no 200/201 was ever seen and the last byte was
  never sent, ``final_sent``) — the user gets their video, and
  ``unfinished_copies`` counts the stuck copy each lost session leaves in
  Studio; otherwise the delivery stops for the owner to check the channel,
  never risking a second video.
* ``offset`` — the bytes YouTube confirmed (its ``Range`` on a 308). A run asks
  YouTube first (``Content-Range: bytes */size``), never trusts this number,
  then sends 8 MB chunks read from R2 (``r2_storage.read_range``; the video is
  never held whole) for about 90 s and answers pending.
* ``video_id`` — from the 200/201 that ends the upload (or a status query after
  it: proven 2026-11-25, the same id). From then on nothing is uploaded again.
* processing is polled (``videos.list``), then the cover goes up
  (``thumbnails.set``); a refused cover (a channel without verification) is a
  ``note``, not a failed post. The cover is the account's
  ``thumbnail_media_id`` setting (a library file, :func:`_cover`), else a
  photo beside the video in the post's media (posts made before the setting).
* ``wait``/``wait_until`` — YouTube's daily upload quota (``quotaExceeded``,
  until midnight Pacific) or the channel's own limit (``uploadLimitExceeded``,
  24 h) parks the delivery instead of failing it.

Errors are read from YouTube's ``error.errors[0].reason``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import anyio
import httpx
from fastapi import HTTPException
from sqlalchemy import select

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as codes
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import youtube
from app.services.publish import async_delivery

logger = logging.getLogger(__name__)

PLATFORM = "youtube"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
VIDEOS_URL = youtube.VIDEOS_URL
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
#: A chunk is a multiple of 256 KiB (YouTube's rule for every chunk but the last).
CHUNK_BYTES = 32 * 256 * 1024
#: No new chunk starts after this many seconds of a run; none runs past the cut.
RUN_SECONDS, CUT_SECONDS = 90, 100
NEXT_RUN_SECONDS = 2
PROCESSING_POLL_SECONDS = 20
#: A video still processing this long after its upload is completed without its cover.
PROCESSING_GIVE_UP_SECONDS = 6 * 3600
#: A channel without verification uploads up to 15 minutes (``longUploadsStatus``).
LONG_VIDEO_SECONDS = 15 * 60
CHANNEL_LIMIT_SECONDS = 24 * 3600
#: Pauses for the channel's own limit before the delivery fails with it.
CHANNEL_LIMIT_PAUSES = 3
THUMBNAIL_ATTEMPTS = 3
PACIFIC = ZoneInfo("America/Los_Angeles")
#: The run's clock (a module name, so a test can move time).
_clock = time.monotonic


class _Pending(Exception):
    """End this run pending: ``retry_in`` seconds, and the wait to record, if any."""

    def __init__(self, retry_in: int, wait: str | None = None):
        super().__init__(retry_in)
        self.retry_in, self.wait = max(1, int(retry_in)), wait


def refused(reason_code: str, detail: str) -> HTTPException:
    """A terminal refusal: ``client_error`` with its YouTube media reason."""
    return codes.with_media_reason(codes.with_failure_code(
        HTTPException(status_code=422, detail=detail), codes.CLIENT_ERROR), reason_code)


def _reconnect() -> CodedHTTPException:
    return CodedHTTPException(401, detail="YouTube no longer accepts this sign-in. Reconnect YouTube.",
                              code=youtube.REQUEST_FAILED)


def seconds_to_quota_reset(now: datetime | None = None) -> int:
    """Until YouTube's quota day starts again: midnight in California, plus a minute."""
    local = (now or datetime.now(timezone.utc)).astimezone(PACIFIC)
    reset = (local + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
    return int((reset - local).total_seconds())


def _row_ref(req) -> tuple[type, str]:
    if req.settings.get("scheduled_delivery_id"):
        return ScheduledPost, req.settings["scheduled_delivery_id"]
    if req.settings.get("publish_task_id"):
        return PublishTask, req.settings["publish_task_id"]
    raise HTTPException(409, detail="A YouTube upload needs its delivery in Postory. Publish it again.")


def result(video_id: str) -> dict:
    from app.services.networks.youtube import PROVIDER

    return {"post_id": video_id, "permalink": PROVIDER.post_url(video_id)}


def snippet_body(options, description: str) -> dict:
    """``videos.insert``'s resource: snippet, status and the paid-placement declaration
    (always sent: YouTube has no default for it since 2026-11-16). ``containsSyntheticMedia``
    is left out: Postory does not know it."""
    snippet = {"title": options.title, "description": description, "categoryId": options.category_id}
    if options.tags:
        snippet["tags"] = list(options.tags)
    return {
        "snippet": snippet,
        "status": {"privacyStatus": options.privacy_status, "selfDeclaredMadeForKids": options.made_for_kids},
        "paidProductPlacementDetails": {"hasPaidProductPlacement": options.has_paid_product_placement},
    }


class Upload:
    """One run of one delivery's upload. Holds no transaction across a call."""

    def __init__(self, db, model, row_id, connection: SocialConnection, started: float):
        self.db, self.model, self.row_id, self.conn, self.started = db, model, row_id, connection, started
        self.conn_id = connection.id  # read now: a deleted connection cannot be reloaded later
        self.token = connection.access_token
        self.refreshed = False

    # ------------------------------------------------------------- the row

    def row(self):
        """The delivery row, locked. Gone (a Disconnect cascaded it away) or no longer
        this channel's (a direct delivery's account is set null): the run ends here
        and writes nothing to it."""
        row = async_delivery.locked(self.db, self.model, self.row_id)
        if row is None or str(row.social_connection_id) != str(self.conn_id):
            self.db.commit()
            raise self._gone()
        return row

    def _gone(self) -> _Pending:
        """Disconnected mid-run: it ends pending and records nothing, so the Disconnect's
        outcome stands (row gone, or failed ``connection_missing``); the wait says ``stale``."""
        logger.info("YouTube delivery %s: its channel was disconnected; nothing recorded", self.row_id)
        return _Pending(1)

    def _connection(self) -> None:
        """The channel's row re-read ``FOR UPDATE`` into ``conn``; gone: the run ends."""
        self.conn = async_delivery.locked(self.db, SocialConnection, self.conn_id)
        if self.conn is None:
            self.db.commit()
            raise self._gone()

    def state(self) -> dict:
        state = async_delivery.state(self.row(), PLATFORM)
        self.db.commit()
        return state

    def mark(self, phase: str, **fields) -> dict:
        row = self.row()
        # A grant Google ended (``youtube_data.forget_revoked``): no video id or link is stored again.
        status = self.db.execute(select(SocialConnection.token_status)
                                 .where(SocialConnection.id == self.conn_id)).scalar_one_or_none()
        if status in (None, "revoked"):  # revoked: reconnect, and the kept state resumes the upload
            self.db.commit()
            raise self._gone() if status is None else _reconnect()
        async_delivery.mark(self.db, row, PLATFORM, phase, **fields)
        return async_delivery.state(row, PLATFORM)

    def moved_on(self) -> bool:
        """The row is no longer this run's to send (a reaper or another path ended it).
        A cancel is not: once the session exists the upload runs to its end."""
        status = self.db.execute(select(self.model.status).where(self.model.id == self.row_id)).scalar_one_or_none()
        self.db.commit()
        return status != "publishing"  # None: a Disconnect deleted it

    def cancelled_before_session(self, state: dict) -> bool:
        """The owner cancelled while no session was made yet: none is made now
        (the path's next entry ends the delivery, ``async_delivery.cancel_abandons``)."""
        if state.get("started_at"):
            return False
        row = self.row()
        if row.cancel_requested_at is None:
            self.db.commit()
            return False
        async_delivery.mark(self.db, row, PLATFORM, state.get("phase") or "waiting")  # started: the path ends it
        return True

    # ------------------------------------------------------------ the calls

    async def call(self, client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
        """One YouTube call. A 401 refreshes the token once and tries again; a
        second 401 marks the grant expired (the reconnect alert reads it)."""
        timeout = kwargs.pop("deadline", None)
        while True:
            headers = {**kwargs.get("headers", {}), "Authorization": f"Bearer {self.token}"}
            request = client.request(method, url, **{**kwargs, "headers": headers})
            try:
                response = await (asyncio.wait_for(request, timeout) if timeout else request)
            except (httpx.TransportError, asyncio.TimeoutError) as exc:
                logger.info("YouTube %s did not answer (%s); the next run asks again", method, type(exc).__name__)
                raise _Pending(NEXT_RUN_SECONDS * 5) from None
            if response.status_code != 401:
                return response
            if self.refreshed or not await self._refresh():
                self._expire()
                raise _reconnect()
            self.refreshed = True

    async def _refresh(self) -> bool:
        from app.services.token_refresh_youtube import ensure_youtube_token_fresh

        self._connection()
        if self.conn.access_token != self.token:  # refreshed meanwhile
            self.token = self.conn.access_token
            self.db.commit()
            return True
        self.conn.token_expires_at = datetime.now(timezone.utc)  # due: refresh now
        self.db.commit()
        try:
            usable = await ensure_youtube_token_fresh(self.conn, self.db)
        except HTTPException:
            raise _Pending(30) from None
        self.token = self.conn.access_token
        return usable

    def _expire(self) -> None:
        self._connection()
        # A grant Google ended is ``revoked`` (its token cleared): it stays so, for its removal (``youtube_data``).
        if self.conn.access_token == self.token and self.conn.token_status != "revoked":
            self.conn.token_status = "expired"
        self.db.commit()

    def refusal(self, response: httpx.Response, state: dict) -> Exception:
        """A failed answer as this delivery reads it: a wait (pending) or a refusal."""
        reason = youtube._reason(response)
        status = response.status_code
        logger.warning("YouTube refused %s: %s %s", self.row_id, status, reason)
        if reason == "quotaExceeded":
            return _Pending(seconds_to_quota_reset(), wait="daily_limit")
        if reason == "uploadLimitExceeded":
            if int(state.get("limit_pauses") or 0) >= CHANNEL_LIMIT_PAUSES:
                return refused(codes.YOUTUBE_UPLOAD_LIMIT, "This channel reached YouTube's upload limit.")
            return _Pending(CHANNEL_LIMIT_SECONDS, wait="account_limit")
        if reason == "youtubeSignupRequired":
            return refused(codes.YOUTUBE_NO_CHANNEL, "This Google account has no YouTube channel.")
        if status == 429 or reason in {"rateLimitExceeded", "userRateLimitExceeded"}:
            return _Pending(60)
        if status >= 500:
            return _Pending(NEXT_RUN_SECONDS * 5)
        if status == 403:
            return CodedHTTPException(403, detail="YouTube no longer lets this sign-in upload. Reconnect YouTube.",
                                      code=youtube.REQUEST_FAILED, fields={"provider_reason": reason})
        return CodedHTTPException(422, detail="YouTube refused the video.", code="youtube_refused",
                                  fields={"provider_reason": reason, "http_status": status})

    # ----------------------------------------------------------- the upload

    async def start_session(self, client, options, description: str, video) -> dict:
        response = await self.call(
            client, "POST", UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status,paidProductPlacementDetails",
                    "notifySubscribers": "true" if options.notify_subscribers else "false"},
            headers={"X-Upload-Content-Length": str(video.file_size),
                     "X-Upload-Content-Type": video.mime_type or "video/mp4"},
            json=snippet_body(options, description),
        )
        session = response.headers.get("Location") if response.is_success else None
        if not session:
            raise self.refusal(response, self.state()) if not response.is_success else _Pending(NEXT_RUN_SECONDS * 5)
        # Written before the first byte, under the row lock.
        return self.mark("uploading", session_uri=session, size=video.file_size, offset=0, final_sent=False,
                         started_at=self.state().get("started_at") or time.time())

    async def confirmed(self, client, state: dict) -> dict:
        """Ask YouTube how far the session got. 200/201: the video exists."""
        response = await self.call(client, "PUT", state["session_uri"],
                                   headers={"Content-Length": "0", "Content-Range": f"bytes */{state['size']}"})
        return await self.read_answer(client, response, state)

    async def read_answer(self, client, response: httpx.Response, state: dict) -> dict:
        status = response.status_code
        if status in (200, 201):
            video_id = (response.json() or {}).get("id")
            if not video_id:
                raise _Pending(NEXT_RUN_SECONDS * 5)
            logger.info("YouTube delivery %s: uploaded", self.row_id)
            return self.mark("processing", video_id=video_id, offset=state["size"], uploaded_at=time.time())
        if status == 308:
            end = (response.headers.get("Range") or "").rpartition("-")[2]
            # Completion is excluded again: a 308 is an unfinished session.
            return self.mark("uploading", offset=int(end) + 1 if end.isdigit() else 0, final_sent=False)
        if status in (404, 410):
            if state.get("final_sent") or int(state.get("offset") or 0) >= int(state["size"]):
                logger.error("YouTube delivery %s: session gone after its last byte; not uploading twice",
                             self.row_id)
                raise refused(codes.YOUTUBE_UPLOAD_UNCONFIRMED,
                              "YouTube did not confirm the upload. Check your channel before you retry.")
            logger.info("YouTube delivery %s: session expired before its last byte; starting a new one",
                        self.row_id)
            return self.drop_session(state)
        raise self.refusal(response, state)

    def drop_session(self, state: dict) -> dict:
        """A session that can no longer finish: a new one is made, and the copy it
        left in YouTube Studio (unfinished, never deletable by us) is counted."""
        copies = int(self.state().get("unfinished_copies") or 0) + 1
        return self.mark("uploading", session_uri=None, offset=0, final_sent=False, unfinished_copies=copies)

    async def send_chunks(self, client, state: dict, video) -> dict:
        from app.services.r2_storage import read_range

        size, longest = int(state["size"]), 0.0
        while not state.get("video_id"):
            elapsed = _clock() - self.started
            if elapsed + longest * 1.5 > RUN_SECONDS or self.moved_on():
                raise _Pending(NEXT_RUN_SECONDS)
            start = int(state["offset"])
            length = min(CHUNK_BYTES, size - start)
            if start + length >= size:
                # The last byte completes the video: from here no session is made again.
                row = self.row()
                if row.status != "publishing":
                    self.db.commit()
                    raise _Pending(1)
                async_delivery.mark(self.db, row, PLATFORM, "finalizing", final_sent=True)
            data = await anyio.to_thread.run_sync(read_range, video.r2_key, start, length)
            began = _clock()
            response = await self.call(
                client, "PUT", state["session_uri"], content=data,
                headers={"Content-Length": str(len(data)), "Content-Range": f"bytes {start}-{start + len(data) - 1}/{size}"},
                deadline=max(5.0, CUT_SECONDS - (began - self.started)),
            )
            longest = max(longest, _clock() - began)
            del data
            state = await self.read_answer(client, response, {**state, "final_sent": start + length >= size})
            if not state.get("session_uri"):
                return state  # expired before the last byte: a new session
        return state

    # ------------------------------------------------------ after the upload

    async def processed(self, client, state: dict) -> bool:
        """Whether YouTube finished processing; a failed or rejected video ends the delivery."""
        response = await self.call(client, "GET", VIDEOS_URL,
                                   params={"part": "processingDetails,status", "id": state["video_id"],
                                           "fields": "items(status/uploadStatus,processingDetails/processingStatus)"})
        if not response.is_success:
            raise self.refusal(response, state)
        items = (response.json() or {}).get("items") or []
        if not items:
            raise _Pending(PROCESSING_POLL_SECONDS)  # not listed yet
        status, details = items[0].get("status") or {}, items[0].get("processingDetails") or {}
        upload, processing = status.get("uploadStatus"), details.get("processingStatus")
        if upload == "rejected":
            logger.warning("YouTube delivery %s: video rejected", self.row_id)
            raise refused(codes.YOUTUBE_REJECTED, "YouTube rejected the video.")
        if upload in {"failed", "deleted"} or processing in {"failed", "terminated"}:
            logger.warning("YouTube delivery %s: video not processed (%s %s)", self.row_id, upload, processing)
            raise refused(codes.YOUTUBE_PROCESSING_FAILED, "YouTube could not process the video.")
        if processing == "succeeded" or upload == "processed":
            return True
        if time.time() - float(state.get("uploaded_at") or time.time()) > PROCESSING_GIVE_UP_SECONDS:
            self.mark("processing", note="processing_unconfirmed")
            return False
        raise _Pending(PROCESSING_POLL_SECONDS)

    async def set_cover(self, client, state: dict, cover) -> None:
        from app.services.r2_storage import read_range

        data = await anyio.to_thread.run_sync(read_range, cover.r2_key, 0, int(cover.file_size))
        try:
            response = await self.call(client, "POST", THUMBNAIL_URL, content=data,
                                       params={"videoId": state["video_id"], "uploadType": "media"},
                                       headers={"Content-Type": cover.mime_type or "image/jpeg"})
        except _Pending:
            response = None
        if response is not None and response.is_success:
            self.mark("processing", thumbnail="set")
            return
        attempts = int(state.get("thumbnail_attempts") or 0) + 1
        transient = response is None or response.status_code == 429 or response.status_code >= 500
        if transient and attempts < THUMBNAIL_ATTEMPTS:
            self.mark("processing", thumbnail_attempts=attempts)
            raise _Pending(PROCESSING_POLL_SECONDS)
        reason = youtube._reason(response) if response is not None else None
        # The video is live: a refused cover (an unverified channel) is a note, not a failure.
        self.mark("processing", thumbnail="refused", note="thumbnail_refused", thumbnail_reason=reason)
        # Own covers and long videos open with the same phone verification: a channel without it is
        # refused by design and its owner is told, so only a refusal it does not explain is a WARNING.
        expected = reason == "forbidden" and await self.unverified(client)
        logger.log(logging.INFO if expected else logging.WARNING,
                   "YouTube delivery %s: cover refused (%s)", self.row_id, reason)

    async def unverified(self, client) -> bool:
        """Whether YouTube says this channel has no phone verification; False when it does not say."""
        try:
            return not await long_uploads_allowed(client, self)
        except (_Pending, HTTPException):  # the video is out: this read never ends or repeats the delivery
            return False


async def long_uploads_allowed(client: httpx.AsyncClient, run: Upload) -> bool:
    response = await run.call(client, "GET", youtube.CHANNELS_URL,
                              params={"part": "status", "mine": "true", "fields": "items/status/longUploadsStatus"})
    if not response.is_success:
        raise run.refusal(response, {})
    items = (response.json() or {}).get("items") or []
    return bool(items) and (items[0].get("status") or {}).get("longUploadsStatus") == "allowed"


def _cover(db, req, options, legacy, state: dict):
    """The file that goes up as the cover: the setting's library file (the
    user's own, read with their id: another user's id is no file), else the
    legacy photo in the post's media. A setting whose file can no longer be the
    cover refuses the delivery before its upload; once the video exists it is
    completed without a cover instead."""
    from app.services.publish.media_selection import PublishMedia
    from app.services.networks.cover_file import cover_asset, cover_problem

    asset_id = getattr(options, "thumbnail_media_id", None)
    if not asset_id:
        return legacy
    asset = cover_asset(db, req.user_id, asset_id)
    problem = cover_problem(asset, "youtube")
    if problem is None:
        return PublishMedia(asset.id, asset.r2_key, asset.media_type, asset.mime_type, asset.file_size)
    code, message = problem
    if state.get("video_id"):
        logger.warning("YouTube delivery for post %s: its cover can't go up (%s); completing without it",
                       req.post_id, code)
        return None
    db.commit()
    raise codes.with_failure_code(HTTPException(status_code=400, detail=message),
                                  codes.MEDIA_UNAVAILABLE if code == "cover_unavailable" else codes.CLIENT_ERROR)


async def publish_video(db, req, options) -> dict:
    """One run of the delivery ``req`` names: ``{"post_id", "permalink"}`` once the
    video is up, processed and its cover set, else ``async_delivery.pending``."""
    from app.models.post_media import PostMedia
    from app.services.connection_token_preflight import require_fresh_connection_token
    from app.services.networks.youtube import PROVIDER
    from app.services.publish.media_selection import load_publish_media

    started = _clock()
    if not req.is_root:
        raise HTTPException(400, detail="A YouTube video is one part; it takes no replies.")
    model, row_id = _row_ref(req)
    row = async_delivery.locked(db, model, row_id)
    if (row is None or str(row.user_id) != str(req.user_id) or str(row.post_id) != str(req.post_id)
            or str(row.social_connection_id) != str(req.connection_id) or row.status != "publishing"):
        db.commit()
        raise HTTPException(409, detail="This YouTube delivery changed. Check it in Postory.")
    state = async_delivery.state(row, PLATFORM)
    if state.get("phase") == "complete":
        db.commit()
        return result(state["video_id"])
    wait_left = float(state.get("wait_until") or 0) - time.time()
    if wait_left > 0:
        db.commit()
        return async_delivery.pending(int(wait_left) + 1)
    if row.cancel_requested_at is not None and not PROVIDER.transfer_committed(state):
        # No session yet: none is made. The mark makes the transfer started, so the
        # path's next entry ends it as cancelled (``async_delivery.cancel_abandons``).
        async_delivery.mark(db, row, PLATFORM, state.get("phase") or "waiting")
        return async_delivery.pending(1)
    connection = db.get(SocialConnection, row.social_connection_id)
    if not state.get("video_id") and None in (options.title, options.privacy_status, options.made_for_kids):
        raise HTTPException(400, detail="Choose the YouTube video's title, who can see it and whether it's "
                                        "made for kids, then publish again.")
    media = load_publish_media(db, req.user_id, post_id=req.post_id, **req.media_kwargs())
    videos = [item for item in media if item.media_type == "video"]
    covers = [item for item in media if item.media_type != "video"]
    if len(videos) != 1 or len(covers) > 1:
        raise HTTPException(400, detail="A YouTube post needs exactly one video, plus one photo as its cover "
                                        "if you like.")
    video = videos[0]
    cover = _cover(db, req, options, covers[0] if covers else None, state)
    duration = db.query(PostMedia.duration_seconds).filter(PostMedia.id == video.id).scalar()
    try:
        await require_fresh_connection_token(db, connection, action="YouTube upload")
    except HTTPException as exc:
        if exc.status_code == 503:  # Google's token check is down: try again shortly
            return async_delivery.pending(30)
        raise
    if req.finish_prepare is not None:
        req.finish_prepare()
    else:
        db.commit()  # no transaction stays open across YouTube's calls

    run = Upload(db, model, row_id, connection, started)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
            if state.get("wait"):
                state = run.mark(state["phase"], wait=None, wait_until=None)
            if not state.get("video_id"):
                if state.get("session_uri") and int(state.get("size") or 0) != int(video.file_size or 0):
                    state = run.drop_session(state)  # the owner changed the video since: a new session
                if state.get("session_uri"):
                    state = await run.confirmed(client, state)
                elif duration and duration > LONG_VIDEO_SECONDS and not await long_uploads_allowed(client, run):
                    raise refused(codes.YOUTUBE_LONG_VIDEO, "This channel can't upload videos longer than 15 minutes yet.")
                while not state.get("video_id"):
                    if not state.get("session_uri"):
                        if run.cancelled_before_session(state):
                            raise _Pending(1)
                        if req.before_send is not None:
                            req.before_send()
                        state = await run.start_session(client, options, req.text or "", video)
                    state = await run.send_chunks(client, state, video)
            if await run.processed(client, state) and cover is not None and not state.get("thumbnail"):
                await run.set_cover(client, run.state(), cover)
        state = run.mark("complete", post_id=state["video_id"], permalink=result(state["video_id"])["permalink"])
        return result(state["video_id"])
    except _Pending as pending:
        if pending.wait:
            try:
                latest = run.state()
                pauses = int(latest.get("limit_pauses") or 0) + (pending.wait == "account_limit")
                run.mark(latest.get("phase") or "waiting", wait=pending.wait,
                         wait_until=time.time() + pending.retry_in, limit_pauses=pauses)
            except _Pending:  # disconnected while the quota answer came back: the Disconnect's outcome stands
                return async_delivery.pending(1)
            logger.info("YouTube delivery %s waits %ss (%s)", row_id, pending.retry_in, pending.wait)
        return async_delivery.pending(pending.retry_in)
