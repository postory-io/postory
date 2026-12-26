"""A platform rejecting the user's media is a terminal 4xx, not a 502.

Threads answers a container ``status=ERROR`` when it will not process a file
(a 60 MB iPhone .MOV); X answers ``processing_info.state='failed'``.
Both were raised as 502, so the publisher logged them at ERROR with a stack
(Product analytics $exception → a prod-watch P1) and retried — re-uploading the very file
the platform had just refused. They are 422 now and take the publisher's
client-error branch: failed at once, WARNING, no retry.

The Threads status poll asks for ``error_message`` too, and its
fixed code says why (a 393 s video, over Threads' 5 minutes, failed
as "Threads media processing failed"). The detail, the WARNING log and the
user's alert (via the exception's ``media_reason``) carry it; the row's code
stays ``client_error``.
"""

from __future__ import annotations

import logging
import re

import httpx
import pytest
from fastapi import HTTPException

from app.services import publish_failure_codes as codes
from app.services.connectors.errors import THREADS_API_BASE
from app.services.x_connector_auth import X_MEDIA_UPLOAD_URL
from tests.factories import make_post, make_post_media, make_threads_connection
from tests.test_publish_failure_codes import (  # noqa: F401 — the autouse fixture
    _Task,
    _direct,
    _publishing_row,
    _quiet_channels,
    _sp,
)

THREADS_USER = "tu-1"


def _patch_threads(monkeypatch):
    from app.services.connectors import threads_publish

    async def _fresh(connection, session, finish_prepare=None):
        return True

    async def _no_sleep(_secs):
        return None

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key: f"https://r2.test/{key}",
    )
    monkeypatch.setattr(threads_publish.asyncio, "sleep", _no_sleep)


@pytest.fixture
def threads_env(db, user, monkeypatch):
    _patch_threads(monkeypatch)
    conn = make_threads_connection(db, user, platform_user_id=THREADS_USER)
    post = make_post(db, user, status="draft", social_connection_id=conn.id)
    return conn, post


def _route_threads(mock_http, statuses: dict[str, str | dict], seen: list | None = None):
    """Each container POST gets the next id; GET <id> answers ``statuses[id]``
    (a status string, or the whole body). ``seen`` collects the GET params."""
    ids = iter(["c-1", "c-2", "c-3"])
    mock_http.post(f"{THREADS_API_BASE}/{THREADS_USER}/threads").mock(
        side_effect=lambda request: httpx.Response(200, json={"id": next(ids)})
    )

    def _status(request):
        if seen is not None:
            seen.append(dict(request.url.params))
        answer = statuses[request.url.path.rsplit("/", 1)[-1]]
        return httpx.Response(200, json=answer if isinstance(answer, dict) else {"status": answer})

    mock_http.get(url__regex=rf"^{re.escape(THREADS_API_BASE)}/c-\d").mock(side_effect=_status)


async def _publish_threads(db, user, conn, media):
    from app.services.connectors import threads_publish

    return await threads_publish._publish_to_threads(
        db=db, user_id=user.id, text="with media", connection_id=conn.id,
        media_ids=[m.id for m in media],
    )


DURATION_DETAIL = "Threads rejected the video: it is longer than Threads allows (5 minutes max)."


async def test_threads_single_media_error_without_a_code_is_generic(db, user, mock_http, threads_env):
    conn, post = threads_env
    media = [make_post_media(db, post, media_type="video", mime_type="video/quicktime")]
    _route_threads(mock_http, {"c-1": "ERROR"})

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail == "Threads could not process this media"
    assert codes.carried_media_reason(excinfo.value) is None


async def test_threads_video_too_long_says_so(db, user, mock_http, threads_env, caplog):
    conn, post = threads_env
    media = [make_post_media(db, post, media_type="video", mime_type="video/mp4")]
    seen: list = []
    _route_threads(
        mock_http, {"c-1": {"status": "ERROR", "error_message": "INVALID_DURATION", "id": "c-1"}}, seen,
    )
    caplog.set_level(logging.INFO, logger="app.services.connectors.threads_publish")

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail == DURATION_DETAIL
    assert codes.carried_media_reason(excinfo.value) == codes.THREADS_VIDEO_TOO_LONG
    # The poll asks Threads for its reason, not the status alone.
    assert seen and all(p["fields"] == "status,error_message" for p in seen)
    # The raw code is logged with the container id — and no token.
    records = [r for r in caplog.records if "ERROR: error_message" in r.getMessage()]
    logged = [r.getMessage() for r in records]
    assert logged == ["Threads container c-1 ERROR: error_message=INVALID_DURATION"]
    # INFO, so product analytics' connectors WARNING whitelist files no $exception per container.
    assert [r.levelno for r in records] == [logging.INFO]
    assert all("access_token" not in m and "tok" not in m for m in logged)


@pytest.mark.parametrize(
    "code,reason,fragment",
    [
        ("FAILED_PROCESSING_VIDEO", codes.THREADS_VIDEO_FORMAT, "moov atom at the front (fast-start)"),
        ("FAILED_PROCESSING_AUDIO", codes.THREADS_AUDIO_FORMAT, "AAC audio"),
        ("INVALID_AUDIO_CHANNELS", codes.THREADS_AUDIO_FORMAT, "mono or stereo"),
        ("INVALID_AUDIO_CHANNEL_LAYOUT", codes.THREADS_AUDIO_FORMAT, "mono or stereo"),
        ("FAILED_DOWNLOADING_VIDEO", codes.THREADS_VIDEO_DOWNLOAD, "could not download"),
        ("INVALID_ASPEC_RATIO", codes.THREADS_ASPECT_RATIO, "10:1"),
        ("INVALID_BIT_RATE", codes.THREADS_BIT_RATE, "100 Mbps"),
        ("INVALID_FRAME_RATE", codes.THREADS_FRAME_RATE, "23-60 fps"),
    ],
)
async def test_threads_known_codes_each_say_why(db, user, mock_http, threads_env, code, reason, fragment):
    conn, post = threads_env
    media = [make_post_media(db, post, media_type="video", mime_type="video/mp4")]
    _route_threads(mock_http, {"c-1": {"status": "ERROR", "error_message": code}})

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    assert fragment in excinfo.value.detail
    assert codes.carried_media_reason(excinfo.value) == reason


async def test_threads_unknown_code_is_generic_with_the_code(db, user, mock_http, threads_env):
    conn, post = threads_env
    media = [make_post_media(db, post, media_type="video", mime_type="video/mp4")]
    _route_threads(mock_http, {"c-1": {"status": "ERROR", "error_message": "SOMETHING_NEW_" + "X" * 80}})

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    # Truncated to 60 characters of the code.
    assert excinfo.value.detail == f"Threads could not process this media (Threads code: SOMETHING_NEW_{'X' * 46})"
    assert codes.carried_media_reason(excinfo.value) is None


async def test_threads_carousel_item_error_is_terminal_4xx(db, user, mock_http, threads_env):
    conn, post = threads_env
    media = [
        make_post_media(db, post, media_type="video", position=0),
        make_post_media(db, post, media_type="image", position=1),
    ]
    seen: list = []
    # Every child is created before polling, so c-2 is polled beside c-1.
    _route_threads(
        mock_http, {"c-1": {"status": "ERROR", "error_message": "INVALID_DURATION"}, "c-2": "IN_PROGRESS"}, seen
    )

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail == DURATION_DETAIL
    assert seen and all(p["fields"] == "status,error_message" for p in seen)


async def test_threads_carousel_container_error_is_terminal_4xx(db, user, mock_http, threads_env):
    conn, post = threads_env
    media = [
        make_post_media(db, post, media_type="image", position=0),
        make_post_media(db, post, media_type="image", position=1),
    ]
    seen: list = []
    _route_threads(
        mock_http,
        {"c-1": "FINISHED", "c-2": "FINISHED", "c-3": {"status": "ERROR", "error_message": "UNKNOWN"}},
        seen,
    )

    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, user, conn, media)

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail == "Threads could not process this carousel (Threads code: UNKNOWN)"
    assert len(seen) == 3 and all(p["fields"] == "status,error_message" for p in seen)


async def test_x_media_failed_state_is_terminal_4xx(mock_http):
    from app.services.x_connector_media import _upload_media_to_x

    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/initialize").respond(200, json={"data": {"id": "m-1"}})
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/m-1/append").respond(204)
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/m-1/finalize").respond(
        200,
        json={"data": {"id": "m-1", "processing_info": {
            "state": "failed", "error": {"message": "InvalidMedia"},
        }}},
    )

    async with httpx.AsyncClient() as client:
        with pytest.raises(HTTPException) as excinfo:
            await _upload_media_to_x(client, "tok", b"video", "video/mp4", "tweet_video")

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail == "X media processing failed: InvalidMedia"


PENDING = {"state": "in_progress", "check_after_secs": 1}


async def _upload_x_video(mock_http, monkeypatch, *answers):
    """Upload one X video whose STATUS checks answer ``answers`` in turn, the last one for good:
    a status code, or the ``processing_info`` of a 200. Returns ``(media id, checks made)``."""
    from app.services import x_connector_media

    async def _no_sleep(_secs):
        return None

    monkeypatch.setattr(x_connector_media.asyncio, "sleep", _no_sleep)
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/initialize").respond(200, json={"data": {"id": "m-1"}})
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/m-1/append").respond(204)
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/m-1/finalize").respond(
        200, json={"data": {"id": "m-1", "processing_info": PENDING}},
    )
    left = list(answers)

    def _status(_request):
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, int):
            return httpx.Response(answer, json={"title": "no"})
        return httpx.Response(200, json={"data": {"id": "m-1", "processing_info": answer}})

    route = mock_http.get(X_MEDIA_UPLOAD_URL).mock(side_effect=_status)
    async with httpx.AsyncClient() as client:
        try:
            media_id = await x_connector_media._upload_media_to_x(client, "tok", b"video", "video/mp4", "tweet_video")
        except HTTPException as exc:
            return exc, route.call_count
    return media_id, route.call_count


@pytest.mark.parametrize("missed", [503, 429])
async def test_x_media_waits_out_a_status_check_that_said_nothing(mock_http, monkeypatch, missed):
    done = await _upload_x_video(mock_http, monkeypatch, missed, PENDING, missed, missed, {"state": "succeeded"})
    assert done == ("m-1", 5)


async def test_x_media_lasting_status_outage_is_a_retryable_502(mock_http, monkeypatch):
    exc, checks = await _upload_x_video(mock_http, monkeypatch, 503)
    assert (exc.status_code, checks) == (502, 3)
    assert "X status 503" in exc.detail


async def test_x_media_status_on_a_dead_grant_asks_for_a_reconnect(mock_http, monkeypatch):
    from app.services.x_connector_media import MEDIA_AUTH_DETAIL

    exc, checks = await _upload_x_video(mock_http, monkeypatch, 401)
    assert (exc.status_code, exc.detail, checks) == (401, MEDIA_AUTH_DETAIL, 1)


@pytest.mark.parametrize("last,outcome", [
    ({"state": "succeeded"}, "m-1"),
    ({"state": "failed", "error": {"message": "InvalidMedia"}}, 422),
    (PENDING, 502),
    (503, 502),
])
async def test_x_media_last_status_answer_decides(mock_http, monkeypatch, last, outcome):
    from app.services.x_connector_media import STATUS_ROUNDS

    done, checks = await _upload_x_video(mock_http, monkeypatch, *[PENDING] * (STATUS_ROUNDS - 1), last)
    assert (getattr(done, "status_code", done), checks) == (outcome, STATUS_ROUNDS)


async def test_x_media_init_5xx_is_a_retryable_502_logged_at_warning(mock_http, caplog):
    """X's 503 on initialize raises the publisher's retryable 502;
    the connector's own line is WARNING, so the publisher alone decides the level."""
    from app.services.x_connector_media import _upload_media_to_x

    body = {"detail": "Service Unavailable", "status": 503, "title": "Service Unavailable", "type": "about:blank"}
    mock_http.post(f"{X_MEDIA_UPLOAD_URL}/initialize").respond(503, json=body)
    caplog.set_level(logging.INFO, logger="app.services.x_connector_media")

    async with httpx.AsyncClient() as client:
        with pytest.raises(HTTPException) as excinfo:
            await _upload_media_to_x(client, "tok", b"img", "image/jpeg", "tweet_image")

    assert excinfo.value.status_code == 502
    assert "X status 503" in excinfo.value.detail
    media_lines = [r for r in caplog.records if r.name == "app.services.x_connector_media"]
    assert media_lines and all(r.levelno < logging.ERROR for r in media_lines)


# ─── the publisher: client-error branch, no retry, WARNING ────────────────────

REJECTIONS = [
    "Threads could not process this media",
    "Threads could not process this carousel (Threads code: UNKNOWN)",
    DURATION_DETAIL,
    "X media processing failed: InvalidMedia",
]


@pytest.mark.parametrize("detail", REJECTIONS)
def test_scheduled_media_rejection_fails_without_retry_at_warning(db, test_user, caplog, detail):
    from app.tasks.publisher.failures import handle_scheduled_publish_failure, logger

    sp = _publishing_row(db, test_user)
    db.commit()
    caplog.set_level(logging.INFO, logger=logger.name)

    # _Task.retry raises _Retried: reaching it would fail this test.
    result = handle_scheduled_publish_failure(
        _Task(), db, sp, sp.social_connection, HTTPException(status_code=422, detail=detail),
        scheduled_post_id=str(sp.id), started_at=0.0,
    )

    assert result["status"] == "failed"
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code, fresh.retry_count) == ("failed", codes.CLIENT_ERROR, 0)
    assert fresh.last_error == detail
    failed = [r for r in caplog.records if r.getMessage().startswith("Failed to publish")]
    assert [(r.levelno, bool(r.exc_info)) for r in failed] == [(logging.WARNING, False)]


@pytest.mark.parametrize("detail", REJECTIONS)
def test_direct_media_rejection_fails_without_retry_at_warning(db, test_user, caplog, detail):
    from app.tasks.publisher.failures import logger

    caplog.set_level(logging.INFO, logger=logger.name)

    row = _direct(db, test_user, HTTPException(status_code=422, detail=detail))

    assert (row.status, row.failure_code) == ("failed", codes.CLIENT_ERROR)
    failed = [r for r in caplog.records if r.getMessage().startswith("Failed to publish")]
    assert [(r.levelno, bool(r.exc_info)) for r in failed] == [(logging.WARNING, False)]


# ─── the user's alert says why ────────────────────────────────────────────────


def _too_long() -> HTTPException:
    return codes.with_media_reason(
        HTTPException(status_code=422, detail=DURATION_DETAIL), codes.THREADS_VIDEO_TOO_LONG,
    )


def _post_failed_rows(db, user):
    from app.models.notification import Notification

    db.expire_all()
    return db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "post_failed",
    ).all()


def test_scheduled_alert_carries_the_media_reason(db, test_user):
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user)
    db.commit()

    handle_scheduled_publish_failure(
        _Task(), db, sp, sp.social_connection, _too_long(),
        scheduled_post_id=str(sp.id), started_at=0.0,
    )

    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code, fresh.retry_count) == ("failed", codes.CLIENT_ERROR, 0)
    assert fresh.media_reason == codes.THREADS_VIDEO_TOO_LONG
    assert fresh.last_error == DURATION_DETAIL
    [row] = _post_failed_rows(db, test_user)
    assert row.body.startswith(DURATION_DETAIL)
    assert row.data["error"] == DURATION_DETAIL
    assert row.data["i18n"]["params"]["media_reason"] == codes.THREADS_VIDEO_TOO_LONG
    assert row.data["i18n"]["params"]["failure_code"] == codes.CLIENT_ERROR


def test_direct_alert_carries_the_media_reason(db, test_user):
    row = _direct(db, test_user, _too_long())

    assert (row.status, row.failure_code) == ("failed", codes.CLIENT_ERROR)
    assert row.media_reason == codes.THREADS_VIDEO_TOO_LONG
    [alert] = _post_failed_rows(db, test_user)
    assert alert.body.startswith(DURATION_DETAIL)
    assert alert.data["i18n"]["params"]["media_reason"] == codes.THREADS_VIDEO_TOO_LONG


def test_alert_without_a_media_reason_keeps_the_generic_client_error():
    from app.services.publish_failure_alert import alert_reason

    assert alert_reason(codes.CLIENT_ERROR, "threads") == (
        "Threads rejected this post. Check its text and media."
    )
    # A reason only words a client error, never another code.
    assert alert_reason(
        codes.RETRIES_EXHAUSTED, "threads", media_reason=codes.THREADS_VIDEO_TOO_LONG,
    ) == "Threads didn't respond after several tries."


def test_every_media_reason_has_alert_copy():
    from app.services.publish_failure_alert import _MEDIA_REASON_COPY

    assert set(_MEDIA_REASON_COPY) == codes.MEDIA_REASONS
    with pytest.raises(ValueError):
        codes.with_media_reason(HTTPException(status_code=422, detail="x"), "nope")


# ─── the planner and the publish-results dialog say why ──────


async def test_threads_too_long_is_stored_and_returned_and_cleared_on_reschedule(
    db, test_user, user_token, client, mock_http, monkeypatch,
):
    """A real Threads INVALID_DURATION refusal → the row keeps ``media_reason``
    beside ``client_error``, the planner's API returns it, a reschedule clears it."""
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    _patch_threads(monkeypatch)
    conn = make_threads_connection(db, test_user, platform_user_id=THREADS_USER)
    sp = _publishing_row(db, test_user, conn)
    media = [make_post_media(db, sp.post, media_type="video", mime_type="video/mp4")]
    db.commit()
    _route_threads(mock_http, {"c-1": {"status": "ERROR", "error_message": "INVALID_DURATION"}})
    with pytest.raises(HTTPException) as excinfo:
        await _publish_threads(db, test_user, conn, media)

    handle_scheduled_publish_failure(
        _Task(), db, sp, sp.social_connection, excinfo.value,
        scheduled_post_id=str(sp.id), started_at=0.0,
    )

    fresh = _sp(db, sp.id)
    assert (fresh.failure_code, fresh.media_reason) == (codes.CLIENT_ERROR, codes.THREADS_VIDEO_TOO_LONG)
    headers = {"Authorization": f"Bearer {user_token}"}
    resp = client.get("/api/v1/scheduled-posts/", headers=headers)
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json()["scheduled_posts"] if r["id"] == str(sp.id))
    assert (row["failure_code"], row["media_reason"]) == ("client_error", "threads_video_too_long")

    # Rescheduling the failed row re-arms it: no stale code, no stale reason.
    from datetime import datetime, timedelta, timezone

    later = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    resp = client.patch(f"/api/v1/scheduled-posts/{sp.id}", json={"scheduled_at": later}, headers=headers)
    assert resp.status_code == 200, resp.text
    fresh = _sp(db, sp.id)
    assert (fresh.status, fresh.failure_code, fresh.media_reason) == ("pending", None, None)


def test_scheduled_media_reason_only_beside_client_error(db, test_user):
    """A reason on a non-client failure (exhausted retries) is not stored."""
    from app.tasks.publisher.constants import SCHEDULED_MAX_RETRIES
    from app.tasks.publisher.failures import handle_scheduled_publish_failure

    sp = _publishing_row(db, test_user, retry_count=SCHEDULED_MAX_RETRIES)
    db.commit()
    exc = codes.with_media_reason(RuntimeError("boom"), codes.THREADS_VIDEO_TOO_LONG)

    handle_scheduled_publish_failure(
        _Task(), db, sp, sp.social_connection, exc,
        scheduled_post_id=str(sp.id), started_at=0.0,
    )

    fresh = _sp(db, sp.id)
    assert (fresh.failure_code, fresh.media_reason) == (codes.RETRIES_EXHAUSTED, None)


def test_publish_failures_api_returns_the_media_reason_and_retry_clears_it(db, test_user, client, user_token):
    from app.services.publish.direct import rearm_publish_task
    from app.tasks.publisher.failures import handle_direct_publish_failure
    from tests.factories import make_publish_task
    from tests.test_publish_failure_codes import _pt

    # A real post: the failures view drops a delivery whose post is gone.
    conn = make_threads_connection(db, test_user, platform_user_id=THREADS_USER)
    post = make_post(db, test_user, status="draft", social_connection_id=conn.id)
    row = make_publish_task(db, test_user, post=post, connection=conn, platform="threads", status="publishing")
    db.commit()
    handle_direct_publish_failure(
        _Task(), db, _too_long(),
        task_id="t-1", user_id=str(test_user.id), post_id=str(post.id), platform="threads",
        connection_id=str(conn.id), publish_task_id=str(row.id), has_checkpoint_row=True,
        text="hi", published_count=0, part_count=1, started_at=0.0,
        batch_id=None, batch_size=None,
    )
    row = _pt(db, row.id)
    assert (row.failure_code, row.media_reason) == (codes.CLIENT_ERROR, codes.THREADS_VIDEO_TOO_LONG)

    resp = client.get("/api/publish-tasks/failures", headers={"Authorization": f"Bearer {user_token}"})
    assert resp.status_code == 200, resp.text
    [group] = resp.json()["groups"]
    [task] = group["tasks"]
    assert (task["failure_code"], task["media_reason"]) == ("client_error", "threads_video_too_long")

    rearm_publish_task(_pt(db, row.id))
    db.commit()
    fresh = _pt(db, row.id)
    assert (fresh.status, fresh.failure_code, fresh.media_reason) == ("pending", None, None)
