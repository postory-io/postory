"""One snap to a Public Profile: the encrypted upload in parts, then the post, over several publish runs.

developers.snap.com/marketing-api/Public-Profile-API/ProfileAssetManagement (read
2026-12-25). The file goes up encrypted (AE-CBC, a key of its own) in up to 35
parts of up to 32 MB; a publish task lives 120 s, so an upload spans runs
(``services/publish/async_delivery``). The checkpoint is the delivery row's
``confirmed_settings["snapchat_state"]``:

* ``starting`` — ``first_at``, kept to the end: a delivery Snapchat has not taken
  ``GIVE_UP_SECONDS`` after it fails, so an outage never holds a post for good;
* ``uploading`` — ``media_id``, ``add_path``, ``finalize_path``, the ``key`` and the
  ``iv`` the next part starts from (CBC: the last 16 bytes sent), ``part`` and
  ``offset`` (what Snapchat has), ``part_bytes``, ``size``, ``media_at``. An upload is
  nobody's to see and expires at Snap in 24 hours, so a cancel here ends the delivery;
* ``uploaded`` — finalized, not posted yet; the ``key`` is dropped;
* ``posting`` — ``sent_at``, written before the one request that posts it. Snap has no
  idempotency key, so a request that got no answer is never sent again: the delivery
  ends ``outcome_unconfirmed`` for its owner to check the profile;
* ``reviewing`` — ``post_id``: Snapchat took it. A Spotlight waits for Snap's review
  (``SUBMITTED`` → ``LIVE`` or ``REJECTED``) for up to ``REVIEW_SECONDS``, then counts
  as sent;
* ``complete``.
"""

from __future__ import annotations

import base64
import logging
import math
import os
import time

import anyio
import httpx
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi import HTTPException

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as codes
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import snapchat
from app.services.networks.base import MB
from app.services.networks.snapchat import PROVIDER, SAVED_PREFIX, STORY_PREFIX
from app.services.publish import async_delivery

logger = logging.getLogger(__name__)

PLATFORM = PROVIDER.platform
#: Snap's most parts is 35; a file is cut to use fewer, each at least this big.
PLANNED_PARTS, MIN_PART_BYTES = 34, 8 * MB
#: No new part starts after this many seconds of a run (the task's soft limit is 120).
RUN_SECONDS = 60
NEXT_RUN_SECONDS, BUSY_SECONDS, REVIEW_POLL_SECONDS = 2, 60, 30
#: How long a Spotlight is watched for Snap's review before it counts as sent.
REVIEW_SECONDS = 600
#: An upload older than this is made again (Snap drops it at 24 hours).
MEDIA_LIFE_SECONDS = 23 * 3600
GIVE_UP_SECONDS = 6 * 3600
#: A send without an answer yet: another run may still be waiting for it.
ANSWER_SECONDS = 120
_clock = time.monotonic

#: ``error_code`` → why, in words of ours the user is told.
_REASONS = {
    "VALIDATION_ERROR_INVALID_LINK": codes.SNAPCHAT_LINK,
    "VALIDATION_ERROR_INVALID_SPOTLIGHT_LINK": codes.SNAPCHAT_LINK,
    "VALIDATION_ERROR_LINK_NOT_ACCEPTED": codes.SNAPCHAT_LINK,
    "VALIDATION_ERROR_OVERLAY_REQUIRES_VERTICAL_VIDEO": codes.SNAPCHAT_LINK_VERTICAL,
    "MEDIA_INVALID": codes.SNAPCHAT_MEDIA,
}


class _Pending(Exception):
    """End this run pending, the next one in ``retry_in`` seconds."""

    def __init__(self, retry_in: int):
        super().__init__(retry_in)
        self.retry_in = retry_in


def encrypt_part(key: bytes, iv: bytes, data: bytes, *, last: bool) -> tuple[bytes, bytes]:
    """One part of the file's AE-CBC stream and the IV its next part starts from.
    The parts joined are the whole file encrypted at once (PKCS#7 on the last)."""
    if last:
        padder = padding.PKCS7(128).padder()
        data = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    sent = encryptor.update(data) + encryptor.finalize()
    return sent, sent[-16:]


def part_bytes(size: int) -> int:
    """The plain bytes of each part but the last: a multiple of 16, within Snap's 32 MB."""
    return max(MIN_PART_BYTES, math.ceil(size / PLANNED_PARTS / MB) * MB)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _failed(reason: str) -> HTTPException:
    return codes.with_media_reason(codes.with_failure_code(
        HTTPException(422, detail=codes.MEDIA_REASON_TEXT[reason]), codes.CLIENT_ERROR), reason)


def _unconfirmed() -> HTTPException:
    return codes.with_failure_code(HTTPException(
        409, detail="Snapchat didn't confirm the post. Check your Snapchat profile before you post it again."),
        codes.OUTCOME_UNCONFIRMED)


def _gave_up() -> HTTPException:
    # A 4xx: the publisher tries a 5xx again, and that would be six hours more.
    return codes.with_failure_code(HTTPException(
        409, detail="Snapchat did not take the post for 6 hours, so it was not published. Publish it again."),
        codes.RETRIES_EXHAUSTED)


def _error_code(response: httpx.Response) -> str | None:
    """The refusal's code; a Saved Story's may sit in its one sub-answer."""
    body = snapchat.body_of(response)
    subs = body.get("saved_stories") or []
    return body.get("error_code") or (subs[0].get("sub_request_error_reason") if subs else None)


class Run:
    """One run of one delivery. Holds no transaction across a call."""

    def __init__(self, db, model, row_id, connection: SocialConnection):
        self.db, self.model, self.row_id, self.conn = db, model, row_id, connection
        self.conn_id, self.token = connection.id, connection.access_token
        self.profile = f"{snapchat.API}/v1/public_profiles/{connection.platform_user_id}"
        self.started = _clock()

    def row(self):
        """The delivery row, locked. No longer this run's (a Disconnect took it away,
        a reaper ended it): the run ends and writes nothing."""
        row = async_delivery.locked(self.db, self.model, self.row_id)
        if row is None or str(row.social_connection_id) != str(self.conn_id) or row.status != "publishing":
            self.db.commit()
            logger.info("Snapchat delivery %s moved on; nothing recorded", self.row_id)
            raise _Pending(1)
        return row

    def mark(self, phase: str, **fields) -> dict:
        row = self.row()
        async_delivery.mark(self.db, row, PLATFORM, phase, **fields)
        return async_delivery.state(row, PLATFORM)

    def stop_if_cancelled(self) -> None:
        """A cancel before the post is sent: nothing more goes out, and the path's
        next entry ends the delivery (``async_delivery.cancel_abandons``)."""
        row = self.row()
        cancelled = row.cancel_requested_at is not None
        self.db.commit()
        if cancelled:
            raise _Pending(1)

    def restart(self) -> None:
        """The upload is gone or of no more use: the next run makes a new one."""
        row = self.row()
        first_at = async_delivery.state(row, PLATFORM).get("first_at") or time.time()
        async_delivery.drop(self.db, row, PLATFORM)
        async_delivery.mark(self.db, self.row(), PLATFORM, "starting", first_at=first_at)
        raise _Pending(NEXT_RUN_SECONDS)

    def stop_if_late(self) -> None:
        """No new request this late in a run: the task's time limit would cut it off
        before its answer, and a post cut off so ends unconfirmed."""
        if _clock() - self.started > RUN_SECONDS:
            raise _Pending(NEXT_RUN_SECONDS)

    async def call(self, client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
        """One call that may safely be sent again: no answer, a 429 and a 5xx wait."""
        try:
            response = await client.request(method, url, headers=snapchat.bearer(self.token), **kwargs)
        except httpx.TransportError as exc:
            logger.info("Snapchat did not answer (%s); the next run asks again", type(exc).__name__)
            raise _Pending(10) from None
        self.raise_for_grant(response)
        if response.status_code == 429 or response.status_code >= 500:
            raise _Pending(BUSY_SECONDS)
        return response

    def raise_for_grant(self, response: httpx.Response) -> None:
        if response.status_code == 401:
            snapchat.expire_dead_grant(self.db, self.conn, self.token)
            if self.conn.access_token != self.token:  # refreshed meanwhile: the next run uses the new one
                raise _Pending(NEXT_RUN_SECONDS)
            raise snapchat.reconnect()

    # ----------------------------------------------------------- the upload

    async def create_media(self, client, media) -> dict:
        key, iv = os.urandom(32), os.urandom(16)
        response = await self.call(client, "POST", f"{self.profile}/media", json={
            "type": "VIDEO" if media.media_type == "video" else "IMAGE", "name": f"postory-{self.row_id}",
            "key": _b64(key), "iv": _b64(iv)})
        body = snapchat.body_of(response)
        if not snapchat.ok(response) or not body.get("media_id"):
            raise snapchat.refused(response, what="a new upload")
        size = int(media.file_size)
        return self.mark("uploading", media_id=body["media_id"], add_path=body["add_path"],
                         finalize_path=body["finalize_path"], key=_b64(key), iv=_b64(iv), part=1, offset=0,
                         size=size, part_bytes=part_bytes(size), media_at=time.time(), file=str(media.id),
                         finalize_sent=False)

    async def upload(self, client, state: dict, media) -> dict:
        from app.services.r2_storage import read_range

        key, longest = base64.b64decode(state["key"]), 0.0
        while state["offset"] < state["size"]:
            began = _clock()
            if began - self.started + longest > RUN_SECONDS:
                raise _Pending(NEXT_RUN_SECONDS)
            self.stop_if_cancelled()
            start = state["offset"]
            length = min(state["part_bytes"], state["size"] - start)
            data = await anyio.to_thread.run_sync(read_range, media.r2_key, start, length)
            sent, iv = await anyio.to_thread.run_sync(lambda chunk=data: encrypt_part(
                key, base64.b64decode(state["iv"]), chunk, last=start + length >= state["size"]))
            # The same part again after a lost answer is the same bytes under the same number.
            response = await self.call(client, "POST", self.path(state["add_path"]),
                                       data={"action": "ADD", "part_number": str(state["part"])},
                                       files={"file": ("part", sent, "application/octet-stream")})
            if not snapchat.ok(response):
                raise snapchat.refused(response, what="a part of the upload")
            state = self.mark("uploading", part=state["part"] + 1, offset=start + length, iv=_b64(iv))
            longest = max(longest, _clock() - began)
        return await self.finalize(client, state)

    async def finalize(self, client, state: dict) -> dict:
        self.stop_if_late()
        asked_before = bool(state.get("finalize_sent"))
        state = self.mark("uploading", finalize_sent=True)
        response = await self.call(client, "POST", self.path(state["finalize_path"]),
                                   files={"action": (None, "FINALIZE")})
        # Refused the second time: the first, whose answer was lost, had closed it.
        if not snapchat.ok(response) and not asked_before:
            raise snapchat.refused(response, what="the end of the upload")
        return self.mark("uploaded", key=None, iv=None)

    @staticmethod
    def path(path: str) -> str:
        """Snap's upload path on its own host: the token goes nowhere else."""
        return f"{snapchat.API}/{path.lstrip('/')}"

    # ------------------------------------------------------------- the post

    def request(self, kind: str, state: dict, options, text: str) -> tuple[str, dict]:
        media = {"media_id": state["media_id"]}
        if kind == "saved_story":
            return "saved_stories", {"saved_stories": [{"title": options.title, "snap_sources": [media]}]}
        if options.link:
            media["link"] = options.link
        if kind == "story":
            return "stories", {**media, "customized_ttl": {"ttl": options.story_duration}}
        return "spotlights", {**media, "locale": options.locale, **({"description": text} if text else {})}

    async def post(self, client, kind: str, state: dict, options, req) -> dict:
        where, body = self.request(kind, state, options, req.text or "")
        self.stop_if_late()
        self.stop_if_cancelled()
        if req.before_send is not None:
            req.before_send()
        state = self.mark("posting", sent_at=time.time())
        try:
            response = await client.post(f"{self.profile}/{where}", headers=snapchat.bearer(self.token), json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout):  # it never left
            self.mark("uploaded", sent_at=None)
            raise _Pending(10) from None
        except httpx.TransportError:
            logger.warning("Snapchat delivery %s: the post got no answer", self.row_id)
            raise _unconfirmed() from None
        if response.status_code >= 500:
            logger.warning("Snapchat delivery %s: the post answered %s", self.row_id, response.status_code)
            raise _unconfirmed()
        post_id = self.posted_id(kind, state, response) if snapchat.ok(response) else None
        if post_id:
            return self.mark("reviewing", post_id=post_id, permalink=self.permalink(post_id))
        error = _error_code(response)
        # Taken, by the answer's own word, but which post it made it did not say; or an earlier send still runs.
        if (response.is_success and error is None) or error == "MEDIA_POSTING_ALREADY_IN_PROGRESS":
            raise _unconfirmed()
        self.mark("uploaded", sent_at=None)  # refused: nothing went out
        self.raise_for_grant(response)
        if response.status_code == 429:
            raise _Pending(BUSY_SECONDS)
        if error == "MEDIA_EXPIRED":
            self.restart()
        logger.warning("Snapchat refused delivery %s: %s %s", self.row_id, response.status_code, error)
        raise _failed(_REASONS[error]) if error in _REASONS else snapchat.refused(response, what="the post")

    @staticmethod
    def posted_id(kind: str, state: dict, response: httpx.Response) -> str | None:
        body = snapchat.body_of(response)
        if kind == "spotlight":
            return body.get("spotlight_id")
        if kind == "story":
            return f"{STORY_PREFIX}{state['media_id']}"  # the API gives a Story no id
        made = ((body.get("saved_stories") or [{}])[0].get("saved_story") or {}).get("id")
        return f"{SAVED_PREFIX}{made}" if made else None

    def permalink(self, post_id: str) -> str | None:
        name = self.conn.platform_username
        return PROVIDER.post_url(post_id) or (f"https://www.snapchat.com/@{name}" if name else None)

    async def review(self, client, state: dict) -> dict:
        """A Spotlight's review: refused → failed, live or still waiting past
        ``REVIEW_SECONDS`` → sent. A post that is out never fails on a read."""
        post_id = state["post_id"]
        waited = time.time() - float(state["sent_at"])
        if not post_id.startswith((STORY_PREFIX, SAVED_PREFIX)) and waited < REVIEW_SECONDS:
            try:
                response = await self.call(client, "GET", f"{self.profile}/spotlights/{post_id}")
            except CodedHTTPException:
                return self.mark("complete")
            found = (snapchat.body_of(response).get("spotlights") or [{}])[0].get("spotlight") or {}
            if found.get("status") == "REJECTED":
                async_delivery.drop(self.db, self.row(), PLATFORM)  # never public: a retry posts it anew
                raise _failed(codes.SNAPCHAT_REJECTED)
            if found.get("status") != "LIVE":
                raise _Pending(REVIEW_POLL_SECONDS)
        return self.mark("complete")


def _row_ref(req) -> tuple[type, str]:
    if req.settings.get("scheduled_delivery_id"):
        return ScheduledPost, req.settings["scheduled_delivery_id"]
    if req.settings.get("publish_task_id"):
        return PublishTask, req.settings["publish_task_id"]
    raise HTTPException(409, detail="A Snapchat upload needs its delivery in Postory. Publish it again.")


def result(state: dict) -> dict:
    return {"post_id": state["post_id"], "permalink": state.get("permalink")}


async def publish_snap(db, req, options) -> dict:
    """One run of the delivery ``req`` names: ``{"post_id", "permalink"}`` once
    Snapchat has the post, else ``async_delivery.pending``."""
    from app.services.connection_token_preflight import require_fresh_connection_token
    from app.services.publish.media_selection import load_publish_media

    if not req.is_root:
        raise HTTPException(400, detail="A Snapchat post is one part; it takes no replies.")
    model, row_id = _row_ref(req)
    row = async_delivery.locked(db, model, row_id)
    if (row is None or str(row.user_id) != str(req.user_id) or str(row.post_id) != str(req.post_id)
            or str(row.social_connection_id) != str(req.connection_id) or row.status != "publishing"):
        db.commit()
        raise HTTPException(409, detail="This Snapchat delivery changed. Check it in Postory.")
    state = async_delivery.state(row, PLATFORM)
    if state.get("phase") == "complete":
        db.commit()
        return result(state)
    if state.get("phase") == "posting":
        db.commit()
        if time.time() - float(state["sent_at"]) < ANSWER_SECONDS:
            return async_delivery.pending()
        raise _unconfirmed()
    if row.cancel_requested_at is not None and not PROVIDER.transfer_committed(state):
        async_delivery.mark(db, row, PLATFORM, state.get("phase") or "uploading")  # started: the path ends it
        return async_delivery.pending(1)
    connection_id = row.social_connection_id
    if not state:  # before anything that may wait: a cancel and the give-up time need it
        async_delivery.mark(db, row, PLATFORM, "starting", first_at=time.time())
        state = async_delivery.state(row, PLATFORM)
    elif not state.get("post_id") and time.time() - float(state.get("first_at") or time.time()) > GIVE_UP_SECONDS:
        async_delivery.drop(db, row, PLATFORM)
        raise _gave_up()
    connection = db.get(SocialConnection, connection_id)
    media, kind = [], None
    if not state.get("post_id"):  # a post that is out needs its file no more: it may be deleted by now
        media = load_publish_media(db, req.user_id, post_id=req.post_id, **req.media_kwargs())
        if len(media) != 1:
            raise HTTPException(400, detail="A Snapchat post needs exactly one video or photo.")
        kind = PROVIDER.effective_post_type(
            options.post_type if "post_type" in options.model_fields_set else None, 1, media[0].media_type)
        if kind == "saved_story" and not options.title:
            raise HTTPException(400, detail="Give the Snapchat Saved Story a title, then publish again.")
    try:
        await require_fresh_connection_token(db, connection, action="Snapchat post")
    except HTTPException as exc:
        if state.get("post_id"):  # it is out: a grant lost since then never fails it
            async_delivery.mark(db, async_delivery.locked(db, model, row_id), PLATFORM, "complete")
            return result(state)
        if exc.status_code == 503:  # Snapchat's token check is down: try again shortly
            return async_delivery.pending()
        raise
    if req.finish_prepare is not None:
        req.finish_prepare()
    else:
        db.commit()  # no transaction stays open across Snapchat's calls

    run = Run(db, model, row_id, connection)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10)) as client:
            if not state.get("post_id"):
                stale = time.time() - float(state.get("media_at") or 0) > MEDIA_LIFE_SECONDS
                if not state.get("media_id") or stale or state.get("file") != str(media[0].id):
                    state = await run.create_media(client, media[0])
                if state["phase"] == "uploading":
                    state = await run.upload(client, state, media[0])
                state = await run.post(client, kind, state, options, req)
            return result(await run.review(client, state))
    except _Pending as pending:
        return async_delivery.pending(pending.retry_in)


async def delete_snap(db, account, platform_post_id: str) -> str:
    """Delete a Spotlight or a Saved Story: ``DELETED``, ``ALREADY_GONE`` on 404, else
    ``DeleteFailed``. A Story has no id at Snapchat and no call that deletes it."""
    from app.services.networks import deletion
    from app.services.networks.deletion import DeleteFailed

    if platform_post_id.startswith(STORY_PREFIX):
        raise DeleteFailed(deletion.FORBIDDEN, "Snapchat's API deletes no Story")
    where = (f"saved_stories/{platform_post_id.removeprefix(SAVED_PREFIX)}"
             if platform_post_id.startswith(SAVED_PREFIX) else f"spotlights/{platform_post_id}")
    try:
        token = await snapchat.usable_token(db, account)
    except HTTPException as exc:
        code = deletion.AUTH if exc.status_code == 401 else deletion.PLATFORM_ERROR
        raise DeleteFailed(code, "Snapchat authorization unusable") from exc
    async with httpx.AsyncClient(timeout=snapchat.TIMEOUT) as client:
        try:
            response = await client.delete(f"{snapchat.API}/v1/public_profiles/{account.platform_user_id}/{where}",
                                           headers=snapchat.bearer(token))
        except httpx.HTTPError as exc:
            raise DeleteFailed(deletion.PLATFORM_ERROR, f"Snapchat unreachable: {type(exc).__name__}") from exc
    if snapchat.ok(response):
        return deletion.DELETED
    if response.status_code == 404:
        return deletion.ALREADY_GONE
    if response.status_code == 401:
        snapchat.expire_dead_grant(db, account, token)
        raise DeleteFailed(deletion.AUTH, "Snapchat refused the token")
    if response.status_code == 429:
        raise DeleteFailed(deletion.RATE_LIMITED, "Snapchat rate limit")
    if response.status_code == 403:
        raise DeleteFailed(deletion.FORBIDDEN, "Snapchat forbade the delete")
    raise DeleteFailed(deletion.PLATFORM_ERROR, f"Snapchat answered {response.status_code}")
