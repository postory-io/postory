"""YouTube's resumable upload over several runs, against a fake resumable server.

The server (respx) keeps the bytes it was sent and answers as YouTube does
(as measured against YouTube): 308 with ``Range`` while
unfinished, 200 (or 201) with the video on the last byte and on a status query
after it, 404 once the session is gone. The delivery rows, the locks and the
tasks are real; R2 reads come from memory and the token check is a no-op.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi import HTTPException

from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_codes as codes
from app.services.connectors import youtube_publish as yp
from app.services.networks.base import PartRequest
from app.services.networks.settings_models import YouTubeSettings
from app.services.networks.youtube import PROVIDER
from app.services.publish import async_delivery
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (fixture import)
from tests.factories import (
    make_connection,
    make_credit_purchase,
    make_post,
    make_post_media,
    make_publish_task,
    make_scheduled_post,
    make_user,
)

pytestmark = pytest.mark.db

VIDEO = b"0123456789"
COVER = b"\xff\xd8cover"
VIDEO_ID = "AbCdEfGhIjK"
SESSION = "https://upload.test/session/"
OPTIONS = YouTubeSettings(title="A title", privacy_status="private", made_for_kids=False)


class FakeYouTube:
    """One channel's resumable sessions, as YouTube answers them."""

    def __init__(self):
        self.sessions = 0
        self.received = bytearray()
        self.complete = False
        self.final_status = 200
        self.ranges: list[str] = []
        self.inits: list[dict] = []
        self.init_error: tuple[int, str] | None = None
        self.gone = False
        self.processing = ["succeeded"]
        self.upload_status = "processed"
        self.thumbnail_status, self.thumbnail_reason = 200, None
        self.thumbnails = 0
        self.long_uploads: str | None = "allowed"  # None: the channel read fails
        self.after_chunk = None  # called after each accepted chunk

    @staticmethod
    def error(status: int, reason: str) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": status, "errors": [{"reason": reason}]}})

    def init(self, request: httpx.Request) -> httpx.Response:
        self.inits.append({"params": dict(request.url.params), "body": json.loads(request.content)})
        if self.init_error:
            return self.error(*self.init_error)
        self.sessions += 1
        self.received, self.complete, self.gone = bytearray(), False, False
        return httpx.Response(200, headers={"Location": f"{SESSION}{self.sessions}"})

    def done(self, status: int | None = None) -> httpx.Response:
        return httpx.Response(status or self.final_status, json={"id": VIDEO_ID, "status": {"uploadStatus": "uploaded"}})

    def put(self, request: httpx.Request) -> httpx.Response:
        if self.gone or not str(request.url).endswith(f"/{self.sessions}"):
            return httpx.Response(404, json={"error": {"code": 404}})
        content_range = request.headers["Content-Range"]
        self.ranges.append(content_range)
        if content_range.startswith("bytes */"):
            if self.complete:
                return self.done(200)
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(self.received) - 1}"} if self.received else {})
        start, end, total = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range).groups())
        assert start == len(self.received), (start, len(self.received))
        self.received += request.content
        assert end == len(self.received) - 1
        if self.after_chunk and isinstance(answer := self.after_chunk(), httpx.Response):
            return answer  # the hook answers this chunk itself
        if len(self.received) == total:
            self.complete = True
            return self.done()
        return httpx.Response(308, headers={"Range": f"bytes=0-{len(self.received) - 1}"})

    def videos(self, request: httpx.Request) -> httpx.Response:
        # Exactly what the poll reads.
        assert request.url.params["fields"] == "items(status/uploadStatus,processingDetails/processingStatus)"
        processing = self.processing.pop(0) if len(self.processing) > 1 else self.processing[0]
        upload = self.upload_status if processing == "succeeded" else "uploaded"
        return httpx.Response(200, json={"items": [{"id": VIDEO_ID, "status": {"uploadStatus": upload},
                                                    "processingDetails": {"processingStatus": processing}}]})

    def channel(self, request: httpx.Request) -> httpx.Response:
        if self.long_uploads is None:
            return self.error(500, "backendError")
        return httpx.Response(200, json={"items": [{"status": {"longUploadsStatus": self.long_uploads}}]})

    def thumbnail(self, request: httpx.Request) -> httpx.Response:
        self.thumbnails += 1
        assert request.content == COVER and request.url.params["videoId"] == VIDEO_ID
        if self.thumbnail_reason:
            return self.error(self.thumbnail_status, self.thumbnail_reason)
        return httpx.Response(200, json={"items": []})


@pytest.fixture()
def yt(db, monkeypatch):
    server = FakeYouTube()
    user = make_user(db, is_admin=True)
    make_credit_purchase(db, user, credits=100)
    conn = make_connection(db, user, platform="youtube", platform_user_id="UCchannel", platform_username="chan",
                           access_token="tok")
    post = make_post(db, user, content="The description", status="scheduled", social_connection_id=conn.id)
    video = make_post_media(db, post, media_type="video", mime_type="video/mp4", file_size=len(VIDEO),
                            r2_key="v.mp4", duration_seconds=30)
    db.commit()
    store = {"v.mp4": VIDEO, "c.jpg": COVER}

    async def fresh_token(*_a, **_k):
        return None

    monkeypatch.setattr("app.services.connection_token_preflight.require_fresh_connection_token", fresh_token)
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: store[key][start:start + length])
    monkeypatch.setattr(yp, "CHUNK_BYTES", 4)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(yp.UPLOAD_URL).mock(side_effect=server.init)
        mock.put(url__startswith=SESSION).mock(side_effect=server.put)
        mock.get(yp.VIDEOS_URL).mock(side_effect=server.videos)
        mock.post(yp.THUMBNAIL_URL).mock(side_effect=server.thumbnail)
        mock.get(yp.youtube.CHANNELS_URL).mock(side_effect=server.channel)
        yield SimpleNamespace(server=server, user=user, conn=conn, post=post, video=video, db=db)


def _row(db, yt, **state):
    row = make_scheduled_post(db, yt.user, yt.post, yt.conn, scheduled_at=datetime.now(timezone.utc),
                              status="publishing", confirmed_settings={"youtube_state": state} if state else None)
    db.commit()
    return row


def _run(db, yt, row, options=OPTIONS):
    req = PartRequest(user_id=yt.user.id, connection_id=yt.conn.id, text="The description", post_id=yt.post.id,
                      media_ids=None, reply_to=None, is_first=True, settings={"scheduled_delivery_id": row.id})
    return asyncio.run(yp.publish_video(db, req, options))


def _state(db, row) -> dict:
    db.expire_all()
    return async_delivery.state(db.get(type(row), row.id), "youtube")


def _add_cover(db, yt):
    make_post_media(db, yt.post, media_type="image", mime_type="image/jpeg", file_size=len(COVER),
                    r2_key="c.jpg", position=1)
    db.commit()


# ----------------------------------------------------------------------- upload


def test_chunks_of_the_video_go_up_in_order_and_the_video_completes(db, yt):
    row = _row(db, yt)
    seen_before_first_byte = []
    yt.server.after_chunk = lambda: seen_before_first_byte.append(_state(db, row).get("session_uri"))

    assert _run(db, yt, row) == {"post_id": VIDEO_ID, "permalink": f"https://www.youtube.com/watch?v={VIDEO_ID}"}
    assert bytes(yt.server.received) == VIDEO and yt.server.sessions == 1
    assert yt.server.ranges == ["bytes 0-3/10", "bytes 4-7/10", "bytes 8-9/10"]
    assert seen_before_first_byte[0] == f"{SESSION}1"  # the session was written before its first byte
    state = _state(db, row)
    assert state["phase"] == "complete" and state["video_id"] == VIDEO_ID and state["offset"] == 10
    init = yt.server.inits[0]
    assert init["params"]["part"] == "snippet,status,paidProductPlacementDetails"
    assert init["params"]["notifySubscribers"] == "true"
    assert init["body"]["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    assert init["body"]["paidProductPlacementDetails"] == {"hasPaidProductPlacement": False}
    assert init["body"]["snippet"]["title"] == "A title"
    assert init["body"]["snippet"]["description"] == "The description"


def test_a_run_out_of_time_ends_pending_and_the_next_asks_youtube_where_to_resume(db, yt, monkeypatch):
    row = _row(db, yt)
    yt.server.after_chunk = lambda: monkeypatch.setattr(yp, "RUN_SECONDS", -1)  # time is up after one chunk

    result = _run(db, yt, row)
    assert async_delivery.is_pending(result) and result["retry_in"] == yp.NEXT_RUN_SECONDS
    assert _state(db, row)["offset"] == 4 and bytes(yt.server.received) == VIDEO[:4]

    monkeypatch.setattr(yp, "RUN_SECONDS", 90)
    yt.server.after_chunk = None
    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.ranges == ["bytes 0-3/10", "bytes */10", "bytes 4-7/10", "bytes 8-9/10"]
    assert bytes(yt.server.received) == VIDEO and yt.server.sessions == 1


def test_a_308_without_range_resumes_from_zero_not_from_our_belief(db, yt):
    yt.server.sessions = 1  # the session exists at YouTube with nothing received
    row = _row(db, yt, phase="uploading", session_uri=f"{SESSION}1", size=10, offset=8)

    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.ranges[0] == "bytes */10" and yt.server.ranges[1] == "bytes 0-3/10"
    assert bytes(yt.server.received) == VIDEO


def test_a_session_youtube_already_completed_returns_its_video_without_uploading_again(db, yt):
    yt.server.sessions, yt.server.complete = 1, True
    row = _row(db, yt, phase="finalizing", session_uri=f"{SESSION}1", size=10, offset=8, final_sent=True)

    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.ranges == ["bytes */10"] and not yt.server.received and not yt.server.inits


def test_the_last_chunk_answered_201_completes_too(db, yt):
    yt.server.final_status = 201
    row = _row(db, yt)
    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert _state(db, row)["phase"] == "complete"


def test_an_expired_session_starts_again_while_completion_is_excluded(db, yt):
    yt.server.sessions, yt.server.gone = 1, True
    row = _row(db, yt, phase="uploading", session_uri=f"{SESSION}1", size=10, offset=4, final_sent=False,
               started_at=1.0)

    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.sessions == 2 and bytes(yt.server.received) == VIDEO
    # The lost session's copy stays in YouTube Studio (we cannot delete it): counted for the owner.
    assert _state(db, row)["unfinished_copies"] == 1


def test_a_session_for_another_file_is_not_resumed(db, yt):
    """The owner changed the video since the session was made: a new session, the old copy counted."""
    yt.server.sessions = 1
    row = _row(db, yt, phase="uploading", session_uri=f"{SESSION}1", size=999, offset=4, started_at=1.0)

    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.sessions == 2 and bytes(yt.server.received) == VIDEO
    assert yt.server.ranges[0] == "bytes 0-3/10"  # the old session was never asked
    assert _state(db, row)["unfinished_copies"] == 1


def test_an_expired_session_after_its_last_byte_stops_for_reconciliation(db, yt):
    yt.server.sessions, yt.server.gone = 1, True
    row = _row(db, yt, phase="finalizing", session_uri=f"{SESSION}1", size=10, offset=8, final_sent=True)

    with pytest.raises(HTTPException) as refused:
        _run(db, yt, row)
    assert refused.value.media_reason == codes.YOUTUBE_UPLOAD_UNCONFIRMED
    assert refused.value.failure_code == codes.CLIENT_ERROR
    assert not yt.server.inits  # never a second video


# ------------------------------------------------------------------ refusals


def test_the_daily_quota_waits_until_it_resets(db, yt):
    yt.server.init_error = (403, "quotaExceeded")
    row = _row(db, yt)

    result = _run(db, yt, row)
    assert async_delivery.is_pending(result)
    assert abs(result["retry_in"] - yp.seconds_to_quota_reset()) <= 5
    state = _state(db, row)
    assert state["wait"] == "daily_limit" and PROVIDER.transfer_stage(state) == "daily_limit"

    inits = len(yt.server.inits)
    assert async_delivery.is_pending(_run(db, yt, row))  # still waiting: no call
    assert len(yt.server.inits) == inits

    yt.server.init_error = None
    db.get(ScheduledPost, row.id).confirmed_settings = {"youtube_state": {**state, "wait_until": 0}}
    db.commit()
    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert not _state(db, row).get("wait")


def test_the_channels_own_limit_pauses_a_day_then_fails(db, yt):
    yt.server.init_error = (400, "uploadLimitExceeded")
    row = _row(db, yt)
    result = _run(db, yt, row)
    assert result["retry_in"] == yp.CHANNEL_LIMIT_SECONDS
    assert _state(db, row)["wait"] == "account_limit" and _state(db, row)["limit_pauses"] == 1

    worn = _row(db, yt, phase="waiting", limit_pauses=yp.CHANNEL_LIMIT_PAUSES, wait_until=0)
    with pytest.raises(HTTPException) as refused:
        _run(db, yt, worn)
    assert refused.value.media_reason == codes.YOUTUBE_UPLOAD_LIMIT


def test_an_account_without_a_channel_is_refused(db, yt):
    yt.server.init_error = (403, "youtubeSignupRequired")
    with pytest.raises(HTTPException) as refused:
        _run(db, yt, _row(db, yt))
    assert refused.value.status_code == 422 and refused.value.media_reason == codes.YOUTUBE_NO_CHANNEL


def test_a_rejected_video_ends_the_delivery(db, yt):
    yt.server.upload_status = "rejected"
    with pytest.raises(HTTPException) as refused:
        _run(db, yt, _row(db, yt))
    assert refused.value.media_reason == codes.YOUTUBE_REJECTED


# --------------------------------------------------------------------- cover


def test_the_cover_goes_up_once_processing_succeeded(db, yt):
    _add_cover(db, yt)
    yt.server.processing = ["processing", "succeeded"]
    row = _row(db, yt)

    first = _run(db, yt, row)
    assert async_delivery.is_pending(first) and yt.server.thumbnails == 0
    assert PROVIDER.transfer_stage(_state(db, row)) == "processing"
    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert yt.server.thumbnails == 1 and _state(db, row)["thumbnail"] == "set"
    assert yt.server.sessions == 1


def test_a_refused_cover_completes_the_post_with_a_note(db, yt):
    _add_cover(db, yt)
    yt.server.thumbnail_status, yt.server.thumbnail_reason = 403, "forbidden"
    row = _row(db, yt)

    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    state = _state(db, row)
    assert state["phase"] == "complete" and state["note"] == "thumbnail_refused"
    # The owner sees it on the published delivery, read from the code, not text.
    from app.services.scheduled_posts_serialize import _scheduled_post_to_response

    db.expire_all()
    published = db.get(ScheduledPost, row.id)
    published.status = "published"
    db.commit()
    assert async_delivery.note(published) == "thumbnail_refused"
    assert _scheduled_post_to_response(published).delivery_note == "thumbnail_refused"
    # An AI app and the API read the same note, in words too.
    from app.mcp.publish_outcome import outcome_body
    from app.services.publish.status import delivery_status

    status = delivery_status(db, yt.user, row.id)
    assert status["delivery_note"] == "thumbnail_refused"
    told = outcome_body({"task_id": str(row.id)}, {**status, "status": "success"})
    assert told["delivery_note"] == "thumbnail_refused" and "phone number" in told["note"]


@pytest.mark.parametrize("long_uploads, level", [
    ("eligible", "INFO"),      # no phone verification: YouTube's own rule, the owner is told
    ("allowed", "WARNING"),    # a verified channel: nothing explains it
    (None, "WARNING"),         # the channel could not be read: nor does anything here
])
def test_only_an_unexplained_cover_refusal_is_reported(db, yt, caplog, long_uploads, level):
    _add_cover(db, yt)
    yt.server.thumbnail_status, yt.server.thumbnail_reason = 403, "forbidden"
    yt.server.long_uploads = long_uploads
    row = _row(db, yt)

    with caplog.at_level("INFO", logger=yp.logger.name):
        assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert [r.levelname for r in caplog.records if "cover refused" in r.getMessage()] == [level]
    assert _state(db, row)["phase"] == "complete" and _state(db, row)["note"] == "thumbnail_refused"


def _library_cover(db, user, *, mime="image/jpeg", media_type="image", size=len(COVER), key="lib/c.jpg"):
    from app.models.media_asset import MediaAsset

    asset = MediaAsset(user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type=media_type,
                       mime_type=mime, file_size=size, file_name="c.jpg", status="uploaded")
    db.add(asset)
    db.commit()
    return asset


def _covered(yt, asset_id) -> YouTubeSettings:
    return OPTIONS.model_copy(update={"thumbnail_media_id": str(asset_id)})


def test_the_cover_setting_goes_up_and_not_the_posts_media(db, yt, monkeypatch):
    """The setting's library file is the cover, read by its own key."""
    asset = _library_cover(db, yt.user)
    sent = []
    real = yp.Upload.set_cover

    async def spy(self, client, state, cover):
        sent.append(cover.r2_key)
        return await real(self, client, state, cover)

    monkeypatch.setattr(yp.Upload, "set_cover", spy)
    monkeypatch.setattr("app.services.r2_storage.read_range",
                        lambda key, start, length, bucket=None: {"v.mp4": VIDEO, "lib/c.jpg": COVER}[key][start:start + length])
    row = _row(db, yt)

    assert _run(db, yt, row, _covered(yt, asset.id))["post_id"] == VIDEO_ID
    assert sent == ["lib/c.jpg"] and _state(db, row)["thumbnail"] == "set"


def test_the_cover_setting_wins_over_a_legacy_photo(db, yt, monkeypatch):
    _add_cover(db, yt)
    asset = _library_cover(db, yt.user, key="lib/new.jpg")
    sent = []

    async def spy(self, client, state, cover):
        sent.append(cover.r2_key)
        self.mark("processing", thumbnail="set")

    monkeypatch.setattr(yp.Upload, "set_cover", spy)
    assert _run(db, yt, _row(db, yt), _covered(yt, asset.id))["post_id"] == VIDEO_ID
    assert sent == ["lib/new.jpg"]


def test_another_users_cover_is_refused_before_any_upload(db, yt):
    other = make_user(db)
    asset = _library_cover(db, other)
    row = _row(db, yt)

    with pytest.raises(HTTPException) as refused:
        _run(db, yt, row, _covered(yt, asset.id))
    assert refused.value.status_code == 400
    assert codes.carried_code(refused.value) == codes.MEDIA_UNAVAILABLE
    assert yt.server.sessions == 0 and yt.server.thumbnails == 0


def test_a_cover_gone_after_the_upload_completes_the_video_without_it(db, yt):
    asset = _library_cover(db, yt.user)
    row = _row(db, yt, phase="processing", video_id=VIDEO_ID, size=len(VIDEO), offset=len(VIDEO),
               uploaded_at=1.0, started_at=1.0)
    asset.deleted_at = datetime.now(timezone.utc)
    db.commit()

    assert _run(db, yt, row, _covered(yt, asset.id))["post_id"] == VIDEO_ID
    assert yt.server.thumbnails == 0 and yt.server.sessions == 0


# ----------------------------------------------------------- cancel and retry


def test_a_cancel_once_the_session_exists_lets_the_upload_finish(db, yt):
    """YouTube lists the video from its session on (proven 2026-11-25) and our
    scopes cannot delete it: a cancel then is only recorded, never an orphan."""
    from app.tasks.publisher import publish_scheduled_post

    yt.server.sessions = 1
    yt.server.received = bytearray(VIDEO[:8])
    row = _row(db, yt, phase="uploading", session_uri=f"{SESSION}1", size=10, offset=8, started_at=1.0)
    db.get(ScheduledPost, row.id).cancel_requested_at = datetime.now(timezone.utc)
    db.commit()
    assert async_delivery.transfer_committed(row) and not async_delivery.cancel_abandons(row)

    yt.server.processing = ["processing", "succeeded"]
    assert async_delivery.is_pending(_run(db, yt, row))
    assert bytes(yt.server.received) == VIDEO  # the last chunk went despite the cancel
    # The path's next entry does not cancel it either.
    assert publish_scheduled_post.apply(args=[str(row.id)]).get()["status"] != "cancelled"
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status != "cancelled"
    assert yt.server.sessions == 1


def test_a_cancel_before_the_session_makes_none_and_ends_the_delivery(db, yt):
    from app.tasks.publisher import publish_scheduled_post

    row = _row(db, yt)
    db.get(ScheduledPost, row.id).cancel_requested_at = datetime.now(timezone.utc)
    db.commit()

    assert async_delivery.is_pending(_run(db, yt, row))
    assert not yt.server.inits  # no session: nothing in YouTube Studio
    assert async_delivery.cancel_abandons(db.get(ScheduledPost, row.id))
    assert publish_scheduled_post.apply(args=[str(row.id)]).get()["status"] == "cancelled"
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"


def test_a_parked_delivery_is_cancelled_at_once_only_before_its_session(db, yt):
    from app.services.publish.cancel import cancel_scheduled_post, lock_for_cancel

    now = datetime.now(timezone.utc)
    quota_wait = _row(db, yt, phase="waiting", wait="daily_limit", wait_until=9e9)
    uploading = _row(db, yt, phase="uploading", session_uri=f"{SESSION}1", size=10, offset=4, started_at=1.0)
    expired = _row(db, yt, phase="uploading", session_uri=None, size=10, offset=0, started_at=1.0,
                   unfinished_copies=1)
    for row in (quota_wait, uploading, expired):
        db.get(ScheduledPost, row.id).next_part_at = now
    db.commit()

    assert cancel_scheduled_post(db, yt.user, lock_for_cancel(db, yt.user, quota_wait.id))["status"] == "cancelled"
    for row in (uploading, expired):
        assert cancel_scheduled_post(db, yt.user, lock_for_cancel(db, yt.user, row.id))["status"] == "cancel_requested"
        db.expire_all()
        assert db.get(ScheduledPost, row.id).status == "publishing"


def test_a_cancel_after_the_last_chunk_was_sent_runs_to_the_end(db, yt):
    row = _row(db, yt, phase="finalizing", session_uri=f"{SESSION}1", size=10, offset=8, final_sent=True)
    db.get(ScheduledPost, row.id).cancel_requested_at = datetime.now(timezone.utc)
    db.commit()
    assert async_delivery.transfer_committed(row) and not async_delivery.cancel_abandons(row)


def test_a_retried_failed_row_resumes_its_session_or_completes_its_video(db, yt):
    from app.services.publish.direct import rearm_publish_task

    unfinished = make_publish_task(db, yt.user, connection=yt.conn, post=make_post(db, yt.user), status="failed",
                                   platform="youtube",
                                   confirmed_settings={"youtube_state": {"phase": "uploading", "session_uri": "s",
                                                                         "size": 10, "offset": 4, "started_at": 1.0,
                                                                         "wait": "daily_limit", "wait_until": 9.0}})
    made = make_publish_task(db, yt.user, connection=yt.conn, post=yt.post, status="failed", platform="youtube",
                             confirmed_settings={"youtube_state": {"phase": "processing", "video_id": VIDEO_ID,
                                                                   "session_uri": "s", "size": 10}})
    never = make_publish_task(db, yt.user, connection=yt.conn, post=make_post(db, yt.user), status="failed",
                              platform="youtube", confirmed_settings={"youtube_state": {"phase": "waiting",
                                                                                        "wait": "daily_limit"}})
    for row in (unfinished, made, never):
        rearm_publish_task(row)
    assert unfinished.confirmed_settings["youtube_state"] == {"phase": "uploading", "session_uri": "s", "size": 10,
                                                              "offset": 4, "started_at": 1.0}
    assert made.confirmed_settings["youtube_state"] == {"phase": "processing", "video_id": VIDEO_ID, "size": 10}
    assert "youtube_state" not in (never.confirmed_settings or {})

    # The retry of the made video completes it with no upload.
    row = _row(db, yt, **made.confirmed_settings["youtube_state"])
    assert _run(db, yt, row)["post_id"] == VIDEO_ID
    assert not yt.server.inits and not yt.server.ranges


@pytest.mark.parametrize(("platform", "checkpoint"), [
    ("youtube", {"phase": "processing", "video_id": VIDEO_ID, "size": 10}),
    ("tiktok", {"phase": "processing", "publish_id": "v_pub_1"}),
])
def test_an_owner_edit_of_a_frozen_failed_row_keeps_its_checkpoint(db, yt, platform, checkpoint):
    """release_for_owner_edit drops the AI app's approved copy, never what the
    network already holds: a retry without it posted a second copy."""
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.publish_credits import PRICING_VERSION

    conn = yt.conn if platform == "youtube" else make_connection(db, yt.user, platform="tiktok")
    post = make_post(db, yt.user, content="x", status="scheduled", social_connection_id=conn.id)
    key = f"{platform}_state"
    frozen = make_scheduled_post(
        db, yt.user, post, conn, status="failed", parts_confirmed_at=datetime.now(timezone.utc),
        resolved_parts=[{"text": "x", "media_ids": []}],
        confirmed_settings={key: checkpoint, "community_id": None, "share_with_followers": True,
                            "credits_per_delivery": 1},
    )
    db.commit()

    assert release_for_owner_edit(db, user_id=yt.user.id, post_id=post.id) == 1
    db.commit()
    db.expire_all()
    row = db.get(ScheduledPost, frozen.id)
    assert row.parts_confirmed_at is None and row.resolved_parts is None
    # The approval is gone, the checkpoint stays; the owner's edit accepts today's price.
    assert row.confirmed_settings == {key: checkpoint, "pricing_version": PRICING_VERSION}


def test_an_owner_edit_of_a_row_that_is_not_frozen_keeps_its_checkpoint(db, yt):
    """Every waiting or failed row is the owner's again after their edit, priced
    at today's version; what the network holds stays."""
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.publish_credits import PRICING_VERSION

    stored = {"youtube_state": {"phase": "processing", "video_id": VIDEO_ID, "size": 10}}
    row = make_scheduled_post(db, yt.user, yt.post, yt.conn, status="failed", confirmed_settings=stored)
    db.commit()
    assert release_for_owner_edit(db, user_id=yt.user.id, post_id=yt.post.id) == 1
    db.commit()
    db.expire_all()
    assert db.get(ScheduledPost, row.id).confirmed_settings == {**stored, "pricing_version": PRICING_VERSION}


def test_publish_now_with_a_pending_upload_writes_no_success(db, yt, monkeypatch):
    import app.services.task_redis as task_redis
    from app.services.publish.views import tasks_status
    from app.tasks.publisher import publish_post_task

    results = []
    monkeypatch.setattr(task_redis, "set_publish_result", lambda task_id, result: results.append(result))
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "A title", "privacy_status": "unlisted",
                                                         "made_for_kids": True}}
    row = make_publish_task(db, yt.user, connection=yt.conn, post=yt.post, status="pending", platform="youtube",
                            celery_task_id="yt-run")
    db.commit()
    monkeypatch.setattr(yp, "RUN_SECONDS", -1)  # the run's time is up before its first chunk

    outcome = publish_post_task.apply(
        args=[str(yt.user.id), str(yt.post.id), "youtube", str(yt.conn.id), "The description"],
        kwargs={"publish_task_id": str(row.id)}, task_id="yt-run",
    ).get()
    assert outcome["status"] == "processing", outcome
    db.expire_all()
    row = db.get(type(row), row.id)
    assert row.status == "publishing" and row.published_part_count == 0 and row.platform_post_id is None
    assert not results  # no "completed" reaches the poller
    assert yt.server.inits[0]["body"]["status"]["selfDeclaredMadeForKids"] is True
    status = tasks_status(db, yt.user, task_ids="yt-run").tasks[0]
    assert status.status == "processing" and status.delivery_stage == "uploading"
    assert status.published_part_count is None  # never "Part 0 of 1 published"


# ------------------------------------------------------------------ preflight


@pytest.mark.parametrize("made_for_kids", [True, False])
def test_preflight_takes_made_for_kids_either_way(db, yt, made_for_kids):
    from app.services.publish_media_youtube import collect_youtube_post_issues

    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "A title", "privacy_status": "public",
                                                         "made_for_kids": made_for_kids}}
    assert collect_youtube_post_issues(yt.post, yt.conn, [[yt.video]]) == []


def test_preflight_wants_the_three_choices(db, yt):
    from app.services.publish_media_youtube import collect_youtube_post_issues

    issues = collect_youtube_post_issues(yt.post, yt.conn, [[yt.video]])
    assert {i.fields["field"] for i in issues if i.code == "setting_required"} == {
        "title", "privacy_status", "made_for_kids"}


def test_preflight_refuses_a_photo_without_a_video(db, yt):
    from app.services.publish_media_youtube import collect_youtube_post_issues

    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "T", "privacy_status": "public", "made_for_kids": False}}
    photo = SimpleNamespace(media_type="image", mime_type="image/jpeg", file_size=10)
    assert "required_media_kind" in {i.code for i in collect_youtube_post_issues(yt.post, yt.conn, [[photo]])}
    assert collect_youtube_post_issues(yt.post, yt.conn, [[yt.video, photo]]) == []


@pytest.mark.parametrize(("kind", "code"), [
    ("own", None), ("foreign", "cover_unavailable"), ("deleted", "cover_unavailable"),
    ("video", "cover_unsupported_type"), ("webp", "cover_unsupported_type"), ("huge", "cover_too_large"),
])
def test_preflight_checks_the_cover_setting(db, yt, kind, code):
    """The cover setting names one of the user's live JPEG or PNG
    library files up to 50 MB; any other is an issue on the setting."""
    from app.services.networks.cover_file import COVER_FIELD, video_cover_issues
    from app.services.networks.youtube import PROVIDER

    owner = make_user(db) if kind == "foreign" else yt.user
    asset = _library_cover(db, owner, media_type="video" if kind == "video" else "image",
                           mime={"video": "video/mp4", "webp": "image/webp"}.get(kind, "image/png"),
                           size=51 * 1024 * 1024 if kind == "huge" else 10)
    if kind == "deleted":
        asset.deleted_at = datetime.now(timezone.utc)
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "T", "privacy_status": "public",
                                                         "made_for_kids": False,
                                                         "thumbnail_media_id": str(asset.id)}}
    db.commit()
    issues = video_cover_issues(PROVIDER, yt.post, yt.conn, [[yt.video]])
    assert [(i.field, i.code) for i in issues] == ([(COVER_FIELD, code)] if code else [])


@pytest.mark.parametrize(("text", "ok"), [("é" * 2500, True), ("é" * 2500 + "a", False), ("a <b>", False)])
def test_preflight_counts_the_description_in_bytes(db, yt, text, ok):
    from app.services.publish_media_youtube import collect_youtube_post_issues

    yt.post.content = text
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "T", "privacy_status": "public", "made_for_kids": False}}
    issues = collect_youtube_post_issues(yt.post, yt.conn, [[yt.video]])
    assert (issues == []) is ok, issues


# ------------------------------------------- a disconnect mid-upload


def test_a_disconnect_during_the_upload_records_nothing_on_the_gone_row(db, yt, caplog):
    """The Disconnect cascaded the delivery row away while the last chunk was out:
    the run ends pending, the video's id has nowhere to go and nothing dereferences
    the missing row."""
    from sqlalchemy import delete

    row = _row(db, yt)
    row_id = row.id

    def disconnected():
        if len(yt.server.received) == len(VIDEO):
            db.execute(delete(ScheduledPost).where(ScheduledPost.id == row_id))
            db.commit()

    yt.server.after_chunk = disconnected
    with caplog.at_level("INFO", logger=yp.logger.name):
        assert async_delivery.is_pending(_run(db, yt, row))
    assert db.get(ScheduledPost, row_id) is None
    # Our row id only, no handle (privacy §14k).
    assert f"YouTube delivery {row_id}: its channel was disconnected; nothing recorded" in caplog.messages


def _with_settings(db, yt):
    yt.post.per_connection_settings = {str(yt.conn.id): {"title": "A title", "privacy_status": "private",
                                                         "made_for_kids": False}}
    db.commit()


def _disconnect(db, yt):
    """The account's Disconnect, as the route runs it (from another thread: the run's
    event loop is busy answering YouTube)."""
    import threading

    from app.services.connectors.lifecycle import disconnect_connection

    errors = []

    def go():
        try:
            asyncio.run(disconnect_connection(db, yt.user.id, yt.conn.id, None, revoke=False))
        except Exception as exc:  # noqa: BLE001 — reported by the assert below
            errors.append(exc)

    thread = threading.Thread(target=go)
    thread.start()
    thread.join(30)
    assert not thread.is_alive() and not errors, errors


def _failure_notices(db, yt) -> int:
    from app.models.notification import Notification

    db.expire_all()
    return db.query(Notification).filter(Notification.user_id == yt.user.id).count()


@pytest.mark.parametrize("when", ["after_a_chunk", "then_401", "last_chunk_out"])
def test_the_scheduled_task_ends_cleanly_when_a_disconnect_deletes_its_row(db, yt, caplog, when,
                                                                         _sessions_table):  # noqa: F811
    """publish_scheduled_post itself: the Disconnect deleted the row mid-upload. The run
    ends ``stale`` with no failure recorded, no notice and no task error."""
    from app.models.post import Post
    from app.tasks.publisher import publish_scheduled_post

    _with_settings(db, yt)
    row = _row(db, yt)
    row_id, post_id = row.id, yt.post.id

    def disconnect():
        received = len(yt.server.received)
        if when in ("after_a_chunk", "then_401") and received == 4:
            _disconnect(db, yt)
            return FakeYouTube.error(401, "authError") if when == "then_401" else None
        if when == "last_chunk_out" and received == len(VIDEO):
            _disconnect(db, yt)
        return None

    yt.server.after_chunk = disconnect
    with caplog.at_level("INFO"):
        outcome = publish_scheduled_post.apply(args=[str(row_id)])
    assert outcome.successful(), outcome.traceback
    assert outcome.get() == {"status": "stale"}
    db.expire_all()
    assert db.get(ScheduledPost, row_id) is None
    assert db.get(Post, post_id).status == "draft"
    assert _failure_notices(db, yt) == 0
    assert not [r for r in caplog.records if r.levelno >= 40], [r.getMessage() for r in caplog.records]


def test_publish_now_keeps_the_disconnects_outcome(db, yt, monkeypatch, _sessions_table):  # noqa: F811
    """Publish now, Disconnect after a non-final chunk: the row keeps the Disconnect's
    ``connection_missing``; no "YouTube rejected this post" reaches the user."""
    import app.services.task_redis as task_redis
    from app.tasks.publisher import publish_post_task

    results = []
    monkeypatch.setattr(task_redis, "set_publish_result", lambda task_id, result: results.append(result))
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    _with_settings(db, yt)
    row = make_publish_task(db, yt.user, connection=yt.conn, post=yt.post, status="pending", platform="youtube",
                            celery_task_id="yt-gone")
    db.commit()
    yt.server.after_chunk = lambda: _disconnect(db, yt) if len(yt.server.received) == 4 else None

    outcome = publish_post_task.apply(
        args=[str(yt.user.id), str(yt.post.id), "youtube", str(yt.conn.id), "The description"],
        kwargs={"publish_task_id": str(row.id)}, task_id="yt-gone",
    ).get()
    assert outcome == {"status": "stale"}
    db.expire_all()
    row = db.get(type(row), row.id)
    assert (row.status, row.failure_code) == ("failed", codes.CONNECTION_MISSING)
    assert not [r for r in results if r.get("status") == "failed"]
    assert _failure_notices(db, yt) == 0


@pytest.mark.parametrize("reason", ["quotaExceeded", "uploadLimitExceeded"])
def test_publish_now_ends_stale_when_a_disconnect_meets_a_quota_refusal(db, yt, monkeypatch, caplog, reason,
                                                                         _sessions_table):  # noqa: F811
    """Disconnect while a chunk is out and YouTube answers it with a quota refusal: the
    wait has no row to go on, so the run ends ``stale`` with no error and no retry."""
    import app.services.task_redis as task_redis
    from app.tasks.publisher import publish_post_task

    results = []
    monkeypatch.setattr(task_redis, "set_publish_result", lambda task_id, result: results.append(result))
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    _with_settings(db, yt)
    row = make_publish_task(db, yt.user, connection=yt.conn, post=yt.post, status="pending", platform="youtube",
                            celery_task_id="yt-quota-gone")
    db.commit()

    def disconnect():
        if len(yt.server.received) == 4:
            _disconnect(db, yt)
            return FakeYouTube.error(403, reason)
        return None

    yt.server.after_chunk = disconnect
    with caplog.at_level("INFO"):
        outcome = publish_post_task.apply(
            args=[str(yt.user.id), str(yt.post.id), "youtube", str(yt.conn.id), "The description"],
            kwargs={"publish_task_id": str(row.id)}, task_id="yt-quota-gone",
        )
    assert outcome.successful(), outcome.traceback
    assert outcome.get() == {"status": "stale"}
    db.expire_all()
    row = db.get(type(row), row.id)
    assert (row.status, row.failure_code) == ("failed", codes.CONNECTION_MISSING)
    assert not [r for r in results if r.get("status") == "failed"]
    assert _failure_notices(db, yt) == 0
    assert not [r for r in caplog.records if r.levelno >= 40], [r.getMessage() for r in caplog.records]
    assert not [m for m in caplog.messages if "Retry in" in m]


def test_a_grant_revoked_mid_upload_fails_the_scheduled_post_for_a_reconnect(db, yt):
    """Another process ends the grant while the last chunk is out: the user is asked
    to reconnect (``auth``), and the kept state lets the retry take YouTube's video."""
    from app.tasks.publisher import publish_scheduled_post

    _with_settings(db, yt)
    row = _row(db, yt)

    def revoked():
        if len(yt.server.received) == len(VIDEO):
            yt.conn.token_status = "revoked"
            db.commit()

    yt.server.after_chunk = revoked
    assert publish_scheduled_post.apply(args=[str(row.id)]).get()["status"] == "failed"
    db.expire_all()
    failed = db.get(ScheduledPost, row.id)
    assert failed.failure_code == codes.AUTH
    state = async_delivery.state(failed, "youtube")
    assert state["final_sent"] is True and state["session_uri"] and "video_id" not in state


async def test_the_long_upload_check_asks_only_for_its_own_field(db, yt, mock_http):
    channels = mock_http.get(yp.youtube.CHANNELS_URL).mock(
        return_value=httpx.Response(200, json={"items": [{"status": {"longUploadsStatus": "allowed"}}]}))
    run = yp.Upload(db, None, None, yt.conn, 0.0)
    async with httpx.AsyncClient() as client:
        assert await yp.long_uploads_allowed(client, run)
    assert dict(channels.calls.last.request.url.params) == {
        "part": "status", "mine": "true", "fields": "items/status/longUploadsStatus"}
