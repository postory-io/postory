"""A dead grant must read as a dead grant on every publish path.

Three places said "the platform is having a moment" when the truth was "this
account has to be reconnected", and all three left ``token_status='valid'`` so
/accounts, the composer save gate, the schedule cards and the reconnect campaign
kept reporting the account healthy:

* Threads publish (Meta code 190 / 102 → our 401) never wrote ``token_status``.
* X media INIT/APPEND/FINALIZE mapped every non-2xx — 401 included — to a 502,
  which the publisher retries twice with a full media re-download each time
  before failing with the wrong copy. A text-only post on the same connection
  took the correct auth branch; one with an image did not.
* Bluesky ``uploadBlob`` / ``uploadVideo`` bypass ``_pds_req``, so the same 502.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_media,
    make_threads_connection,
    make_x_connection,
)


# ─── Threads ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("meta_code", [190, 102])
async def test_threads_oauth_error_marks_the_connection_expired(
    db, user, monkeypatch, meta_code
):
    """The wrapper reacts to the 401 ``_check_threads_oauth_error`` raises for
    Meta codes 190 (invalid/expired token) and 102 (invalid session)."""
    from app.services import connectors
    from app.services.connectors import threads_publish

    conn = make_threads_connection(db, user, token_status="valid")

    async def boom(**kwargs):
        connectors._check_threads_oauth_error(
            httpx.Response(400, json={"error": {"code": meta_code}})
        )
        raise AssertionError("expected the oauth check to raise")

    monkeypatch.setattr(threads_publish, "_publish_to_threads", boom)

    with pytest.raises(HTTPException) as excinfo:
        await connectors.publish_to_threads(
            db=db, user_id=user.id, text="hi", connection_id=conn.id
        )

    assert excinfo.value.status_code == 401
    db.refresh(conn)
    assert conn.token_status == "expired"


async def test_threads_non_auth_error_leaves_the_connection_alone(
    db, user, monkeypatch
):
    """A 502 (Threads outage / code 24) must not kill a healthy connection."""
    from app.services import connectors
    from app.services.connectors import threads_publish

    conn = make_threads_connection(db, user, token_status="valid")

    async def boom(**kwargs):
        raise HTTPException(status_code=502, detail="Threads API temporary error")

    monkeypatch.setattr(threads_publish, "_publish_to_threads", boom)

    with pytest.raises(HTTPException):
        await connectors.publish_to_threads(
            db=db, user_id=user.id, text="hi", connection_id=conn.id
        )

    db.refresh(conn)
    assert conn.token_status == "valid"


# ─── X media upload ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("code", [401, 403])
def test_x_media_auth_status_is_not_a_bad_gateway(code):
    from app.services.x_connector_media import _raise_if_media_auth_error

    with pytest.raises(HTTPException) as excinfo:
        _raise_if_media_auth_error(httpx.Response(code, text="no"), "INIT")
    assert excinfo.value.status_code == code


@pytest.mark.parametrize("code", [400, 429, 500, 503])
def test_x_media_other_statuses_fall_through(code):
    """Everything else keeps its existing classification (the caller's 502)."""
    from app.services.x_connector_media import _raise_if_media_auth_error

    assert _raise_if_media_auth_error(httpx.Response(code, text="no"), "INIT") is None


@pytest.mark.parametrize(
    "code,expected_token_status",
    [
        # A 401 is unambiguous: the grant is gone, write the connection off.
        (401, "expired"),
        # A 403 is not. It fails this post fast (auth, no retry storm) but must
        # NOT kill the account: the connector boundary would then refuse every
        # publish on it and the scheduler's dead-connection pass would fail the
        # whole queue with a reconnect alert.
        (403, "valid"),
    ],
)
async def test_x_publish_with_media_classifies_the_upload_failure(
    db, user, monkeypatch, mock_http, code, expected_token_status
):
    from app.services import x_connector_publish

    conn = make_x_connection(db, user, token_status="valid", auth_version="oauth2")
    post = make_post(db, user, status="draft", social_connection_id=conn.id)
    media = make_post_media(db, post, media_type="image")

    async def _fresh(connection, session):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", _fresh)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key: "https://r2.test/blob",
    )
    mock_http.get("https://r2.test/blob").respond(200, content=b"imagebytes")
    init = mock_http.post("https://api.x.com/2/media/upload/initialize").respond(
        code, json={"title": "Unauthorized"}
    )

    with pytest.raises(HTTPException) as excinfo:
        await x_connector_publish.publish_to_x(
            db=db, user_id=user.id, text="with an image",
            connection_id=conn.id, media_ids=[media.id],
        )

    assert init.called
    # Auth, not a bad gateway: the publisher fails the row at once instead of
    # retrying the whole upload twice.
    assert excinfo.value.status_code == code
    db.refresh(conn)
    assert conn.token_status == expected_token_status


# ─── Bluesky uploads ─────────────────────────────────────────────────────────


def _fake_response(status_code: int):
    return SimpleNamespace(
        status_code=status_code, text="denied", json=lambda: {}, content=b"",
    )


@pytest.mark.parametrize("code", [401, 403])
async def test_bluesky_upload_blob_auth_error_marks_expired(
    db, user, monkeypatch, code
):
    from app.services.bluesky import publish_auth

    conn = make_bluesky_connection(db, user, token_status="valid")

    monkeypatch.setattr(
        publish_auth, "_session_user", lambda c: {"pds_url": "https://pds.test"}
    )
    monkeypatch.setattr(publish_auth, "_persist_session", lambda c, u: None)
    monkeypatch.setattr(
        publish_auth.oauth,
        "pds_authed_req",
        lambda *a, **kw: (_fake_response(code), "nonce"),
    )

    async def _refreshed(connection, session, force=False):
        return True

    monkeypatch.setattr(
        "app.services.bluesky.token_refresh.ensure_bluesky_token_fresh", _refreshed
    )

    with pytest.raises(HTTPException) as excinfo:
        await publish_auth.upload_blob(conn, db, b"bytes", "image/jpeg")

    assert excinfo.value.status_code == 403
    assert excinfo.value.detail == publish_auth.AUTH_DETAIL
    db.refresh(conn)
    assert conn.token_status == "expired"


async def test_bluesky_upload_blob_non_auth_failure_still_returns_none(
    db, user, monkeypatch
):
    """A 500 from the PDS stays retryable (the caller raises 502) and the
    connection is left alone."""
    from app.services.bluesky import publish_auth

    conn = make_bluesky_connection(db, user, token_status="valid")

    monkeypatch.setattr(
        publish_auth, "_session_user", lambda c: {"pds_url": "https://pds.test"}
    )
    monkeypatch.setattr(publish_auth, "_persist_session", lambda c, u: None)
    monkeypatch.setattr(
        publish_auth.oauth,
        "pds_authed_req",
        lambda *a, **kw: (_fake_response(500), "nonce"),
    )

    assert await publish_auth.upload_blob(conn, db, b"bytes", "image/jpeg") is None
    db.refresh(conn)
    assert conn.token_status == "valid"


@pytest.mark.parametrize("code", [401, 403])
async def test_bluesky_upload_video_auth_error_marks_expired(
    db, user, monkeypatch, mock_http, code
):
    """The video service refuses a JWT minted seconds ago from a live session ⇒
    the session is gone. Retrying cannot fix it; reconnecting can."""
    from app.services.bluesky import publish as bsky_publish
    from app.services.bluesky import publish_auth

    conn = make_bluesky_connection(db, user, token_status="valid")
    conn.platform_user_id = "did:plc:abc"
    db.commit()

    monkeypatch.setattr(
        bsky_publish, "_session_user", lambda c: {"pds_url": "https://pds.test"}
    )

    async def _token(*a, **kw):
        return "service-jwt"

    monkeypatch.setattr(bsky_publish, "_get_service_auth", _token)
    route = mock_http.post(
        "https://video.bsky.app/xrpc/app.bsky.video.uploadVideo"
    ).respond(code, json={"error": "InvalidToken"})

    with pytest.raises(HTTPException) as excinfo:
        await bsky_publish._upload_video(
            conn, db, b"videobytes", "video/mp4", "clip.mp4"
        )

    assert route.called
    assert excinfo.value.status_code == 403
    assert excinfo.value.detail == publish_auth.AUTH_DETAIL
    db.refresh(conn)
    assert conn.token_status == "expired"


async def test_bluesky_upload_video_server_error_stays_retryable(
    db, user, monkeypatch, mock_http
):
    """A 500 from the video service is the transcoder having a moment: return
    None (the caller raises the retryable 502) and leave the account alone."""
    from app.services.bluesky import publish as bsky_publish

    conn = make_bluesky_connection(db, user, token_status="valid")
    conn.platform_user_id = "did:plc:abc"
    db.commit()

    monkeypatch.setattr(
        bsky_publish, "_session_user", lambda c: {"pds_url": "https://pds.test"}
    )

    async def _token(*a, **kw):
        return "service-jwt"

    monkeypatch.setattr(bsky_publish, "_get_service_auth", _token)
    mock_http.post("https://video.bsky.app/xrpc/app.bsky.video.uploadVideo").respond(
        500, json={"error": "Boom"}
    )

    assert (
        await bsky_publish._upload_video(
            conn, db, b"videobytes", "video/mp4", "clip.mp4"
        )
        is None
    )
    db.refresh(conn)
    assert conn.token_status == "valid"


async def test_bluesky_service_auth_propagates_the_auth_error(db, user, monkeypatch):
    """``_get_service_auth`` swallowed everything into None, which turned a dead
    grant into the generic 502 the publisher retries."""
    from app.services.bluesky import publish as bsky_publish

    conn = make_bluesky_connection(db, user, token_status="valid")

    async def dead(*a, **kw):
        raise HTTPException(status_code=403, detail="Bluesky authorization expired.")

    monkeypatch.setattr(bsky_publish, "_pds_req", dead)

    with pytest.raises(HTTPException) as excinfo:
        await bsky_publish._get_service_auth(conn, db, "did:web:pds.test", "lxm")
    assert excinfo.value.status_code == 403


async def test_bluesky_service_auth_other_failures_still_return_none(
    db, user, monkeypatch
):
    from app.services.bluesky import publish as bsky_publish

    conn = make_bluesky_connection(db, user, token_status="valid")

    async def flaky(*a, **kw):
        raise HTTPException(status_code=502, detail="Bluesky API error (500)")

    monkeypatch.setattr(bsky_publish, "_pds_req", flaky)

    assert (
        await bsky_publish._get_service_auth(conn, db, "did:web:pds.test", "lxm")
        is None
    )
