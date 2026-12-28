"""LinkedIn connector service (``app.services.linkedin_connector``).

LinkedIn Personal: ``publish_to_linkedin`` keeps a 3000-char cap, up to 20
images (a multiImage post) or one chunked video upload with ETag finalize, and ``x-restli-id`` → permalink; a
token past its expiry refuses before any call (no refresh grant). The error taxonomy matters for the publisher's retry
logic — a 4xx must become a non-retryable client error, a 5xx a retryable 502, and
the OAuth ``client_secret`` must never surface in a log line.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import linkedin_connector as lc
from app.services.linkedin_connector import (
    SCOPES,
    exchange_linkedin_token,
    get_linkedin_auth_url,
    publish_to_linkedin,
)
from app.services.linkedin_media import _upload_image_to_linkedin, _upload_video_to_linkedin
from app.services.publish.media_selection import PublishMedia
from tests.factories import make_linkedin_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
POSTS_URL = "https://api.linkedin.com/rest/posts"
IMAGES_URL = "https://api.linkedin.com/rest/images"
VIDEOS_URL = "https://api.linkedin.com/rest/videos"


# ── auth url + state store ─────────────────────────────────────────────────────


def test_get_linkedin_auth_url_returns_and_stores_state(monkeypatch, fake_redis):
    monkeypatch.setattr(settings, "linkedin_client_id", "client-123")
    monkeypatch.setattr(settings, "linkedin_redirect_uri", "https://postory.io/cb")
    user_id = uuid4()

    result = get_linkedin_auth_url(user_id)

    # The state lives in Redis (a module dict was neither read nor multi-worker
    # safe ) and carries the user who started the flow.
    stored = json.loads(fake_redis.get(f"{lc.LINKEDIN_STATE_PREFIX}{result['state']}"))
    # The OAuth attempt rides in the state like the other networks' (oauth_attempts).
    assert stored["user_id"] == str(user_id)
    assert stored["flow"] == "connect" and stored["attempt_id"]
    assert 0 < fake_redis.ttl(f"{lc.LINKEDIN_STATE_PREFIX}{result['state']}") <= 600
    assert SCOPES == "openid profile email w_member_social"
    # scope is url-encoded once into the auth url.
    assert "openid+profile+email+w_member_social" in result["auth_url"]
    assert f"state={result['state']}" in result["auth_url"]


# ── exchange_linkedin_token ────────────────────────────────────────────────────


async def test_exchange_happy_path_defaults_expires_in(monkeypatch, mock_http):
    monkeypatch.setattr(settings, "linkedin_client_id", "cid")
    monkeypatch.setattr(settings, "linkedin_client_secret", "shh")
    monkeypatch.setattr(settings, "linkedin_redirect_uri", "https://postory.io/cb")
    mock_http.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "refresh_token": "rt"})
    )
    mock_http.get(USERINFO_URL).mock(
        return_value=httpx.Response(200, json={"sub": "member-1", "name": "Jo"})
    )

    data = await exchange_linkedin_token("code123")

    assert data["access_token"] == "at"
    assert data["refresh_token"] == "rt"
    assert data["expires_in"] == 5184000  # LinkedIn omits it ⇒ 60-day default
    assert data["profile"]["sub"] == "member-1"


async def test_exchange_raises_400_on_token_error(mock_http):
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(400, text="bad_code"))
    with pytest.raises(HTTPException) as exc:
        await exchange_linkedin_token("code")
    assert exc.value.status_code == 400
    assert "exchange" in exc.value.detail.lower()


async def test_exchange_raises_400_on_userinfo_error(mock_http):
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at"}))
    mock_http.get(USERINFO_URL).mock(return_value=httpx.Response(400, text="nope"))
    with pytest.raises(HTTPException) as exc:
        await exchange_linkedin_token("code")
    assert exc.value.status_code == 400
    assert "profile" in exc.value.detail.lower()


async def test_exchange_never_logs_the_authorization_code(monkeypatch, mock_http, caplog):
    code = "CODE-SENTINEL-never-log-me"
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at"}))
    mock_http.get(USERINFO_URL).mock(return_value=httpx.Response(200, json={"sub": "m"}))

    with caplog.at_level(logging.DEBUG):
        await exchange_linkedin_token(code)

    assert code[:10] not in caplog.text


async def test_exchange_never_logs_client_secret(monkeypatch, mock_http, caplog):
    secret = "SECRET-SENTINEL-never-log-me"
    monkeypatch.setattr(settings, "linkedin_client_secret", secret)
    monkeypatch.setattr(settings, "linkedin_client_id", "cid")
    monkeypatch.setattr(settings, "linkedin_redirect_uri", "https://postory.io/cb")
    mock_http.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at"}))
    mock_http.get(USERINFO_URL).mock(return_value=httpx.Response(200, json={"sub": "m"}))

    with caplog.at_level(logging.DEBUG):
        await exchange_linkedin_token("code")

    assert secret not in caplog.text


# ── publish_to_linkedin: input + auth guards ───────────────────────────────────


@pytest.mark.parametrize("text", ["", "   "])
async def test_publish_rejects_blank_text(db, text):
    user = make_user(db)
    conn = make_linkedin_connection(db, user)
    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, text, conn.id)
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    "text",
    # 3,000 code points but 3,010 UTF-16 units, as LinkedIn counts.
    ["x" * 3001, "x" * 2990 + "\U0001D400" * 10],
)
async def test_publish_rejects_text_over_3000_chars(db, text):
    user = make_user(db)
    conn = make_linkedin_connection(db, user)
    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, text, conn.id)
    assert exc.value.status_code == 400
    assert exc.value.detail == "Text exceeds 3000 character limit for LinkedIn"


async def test_publish_expired_token_403_without_any_http(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="expired")
    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id)
    assert exc.value.status_code == 403
    assert mock_http.calls.call_count == 0  # never reaches LinkedIn


# ── publish_to_linkedin: LinkedIn error taxonomy ───────────────────────────────


async def test_publish_401_marks_connection_expired_and_403s(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    mock_http.post(POSTS_URL).mock(return_value=httpx.Response(401, text="unauthorized"))

    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id)

    assert exc.value.status_code == 403
    assert conn.token_status == "expired"  # committed so the UI prompts a reconnect


async def test_publish_html_502_is_a_clean_502(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(502, text="<html>Bad Gateway</html>")
    )
    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id)
    assert exc.value.status_code == 502


async def test_publish_422_is_a_non_retryable_400(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(422, json={"message": "invalid content"})
    )
    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id)
    assert exc.value.status_code == 400  # 4xx ⇒ publisher must not retry


async def test_publish_201_builds_permalink_from_restli_header(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:9"})
    )
    result = await publish_to_linkedin(db, user.id, "hello", conn.id)
    assert result["post_id"] == "urn:li:share:9"
    assert result["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:9"


async def test_publish_201_without_restli_header_has_no_permalink(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    mock_http.post(POSTS_URL).mock(return_value=httpx.Response(201, json={}))
    result = await publish_to_linkedin(db, user.id, "hello", conn.id)
    assert result["permalink"] is None


# ── media upload helpers ───────────────────────────────────────────────────────


async def test_upload_image_502_when_init_missing_upload_url(mock_http):
    mock_http.post(IMAGES_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(200, json={"value": {"image": "urn:li:image:1"}})
    )
    async with httpx.AsyncClient() as client:
        with pytest.raises(HTTPException) as exc:
            await _upload_image_to_linkedin(client, "tok", "member", b"bytes")
    assert exc.value.status_code == 502


async def test_upload_image_502_when_binary_put_fails(mock_http):
    mock_http.post(IMAGES_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(
            200, json={"value": {"uploadUrl": "https://up.li/img", "image": "urn:li:image:1"}}
        )
    )
    mock_http.put("https://up.li/img").mock(return_value=httpx.Response(500, text="err"))
    async with httpx.AsyncClient() as client:
        with pytest.raises(HTTPException) as exc:
            await _upload_image_to_linkedin(client, "tok", "member", b"bytes")
    assert exc.value.status_code == 502


async def test_upload_video_slices_chunks_and_finalizes_with_etags(mock_http):
    video = bytes(range(256)) * 40  # 10240 bytes
    mock_http.post(VIDEOS_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": {
                    "video": "urn:li:video:1",
                    "uploadToken": "utok",
                    "uploadInstructions": [
                        {"uploadUrl": "https://up.li/1", "firstByte": 0, "lastByte": 5119},
                        {"uploadUrl": "https://up.li/2", "firstByte": 5120, "lastByte": 10239},
                    ],
                }
            },
        )
    )
    put1 = mock_http.put("https://up.li/1").mock(
        return_value=httpx.Response(200, headers={"etag": '"et1"'})
    )
    put2 = mock_http.put("https://up.li/2").mock(
        return_value=httpx.Response(200, headers={"etag": '"et2"'})
    )
    finalize = mock_http.post(VIDEOS_URL, params={"action": "finalizeUpload"}).mock(
        return_value=httpx.Response(200, json={})
    )

    async with httpx.AsyncClient() as client:
        urn = await _upload_video_to_linkedin(client, "tok", "member", video)

    assert urn == "urn:li:video:1"
    assert put1.calls.last.request.content == video[0:5120]
    assert put2.calls.last.request.content == video[5120:10240]
    import json as _json

    body = _json.loads(finalize.calls.last.request.content)
    assert body["finalizeUploadRequest"]["uploadedPartIds"] == ["et1", "et2"]
    # No cover set: none asked for (LinkedIn may add its own frame).
    init = mock_http.calls[0].request
    assert _json.loads(init.content)["initializeUploadRequest"]["uploadThumbnail"] is False


async def test_upload_video_tolerates_finalize_failure(mock_http, caplog):
    """A non-2xx finalize is logged as a warning but the URN is still returned —
    documented lenience so a flaky finalize doesn't sink an otherwise-uploaded video."""
    mock_http.post(VIDEOS_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": {
                    "video": "urn:li:video:9",
                    "uploadToken": "utok",
                    "uploadInstructions": [
                        {"uploadUrl": "https://up.li/1", "firstByte": 0, "lastByte": 9}
                    ],
                }
            },
        )
    )
    mock_http.put("https://up.li/1").mock(
        return_value=httpx.Response(200, headers={"etag": '"e"'})
    )
    mock_http.post(VIDEOS_URL, params={"action": "finalizeUpload"}).mock(
        return_value=httpx.Response(500, text="boom")
    )

    async with httpx.AsyncClient() as client:
        with caplog.at_level(logging.WARNING):
            urn = await _upload_video_to_linkedin(client, "tok", "member", b"0123456789")

    assert urn == "urn:li:video:9"
    assert any("finalize" in r.getMessage().lower() for r in caplog.records)


# ── a video's cover (LinkedInSettings.thumbnail_media_id → Videos API uploadThumbnail) ──


def _video_init(mock_http, *, thumbnail_url: str | None = "https://up.li/thumb"):
    value = {"video": "urn:li:video:5", "uploadToken": "utok",
             "uploadInstructions": [{"uploadUrl": "https://up.li/v", "firstByte": 0, "lastByte": 9}]}
    if thumbnail_url:
        value["thumbnailUploadUrl"] = thumbnail_url
    init = mock_http.post(VIDEOS_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(200, json={"value": value})
    )
    mock_http.put("https://up.li/v").mock(return_value=httpx.Response(200, headers={"etag": '"e"'}))
    finalize = mock_http.post(VIDEOS_URL, params={"action": "finalizeUpload"}).mock(
        return_value=httpx.Response(200, json={})
    )
    return init, finalize


async def test_upload_video_puts_its_cover_to_the_thumbnail_url_before_finalize(mock_http):
    init, finalize = _video_init(mock_http)
    thumb = mock_http.put("https://up.li/thumb").mock(return_value=httpx.Response(201))

    async with httpx.AsyncClient() as client:
        urn = await _upload_video_to_linkedin(client, "tok", "member", b"0123456789", b"JPEG")

    assert urn == "urn:li:video:5"
    assert json.loads(init.calls.last.request.content)["initializeUploadRequest"]["uploadThumbnail"] is True
    put = thumb.calls.last.request
    assert put.content == b"JPEG"
    assert put.headers["Content-Type"] == "application/octet-stream"
    assert put.headers["media-type-family"] == "STILLIMAGE"
    urls = [str(c.request.url) for c in mock_http.calls]
    assert urls.index("https://up.li/thumb") < urls.index(f"{VIDEOS_URL}?action=finalizeUpload")
    assert finalize.called


@pytest.mark.parametrize("answer", [httpx.Response(400, text="bad image"), httpx.ConnectError("down")])
async def test_upload_video_finalizes_without_its_cover_when_the_cover_put_fails(mock_http, answer):
    """A feed video serves with a failed thumbnail (Videos API ``uploadThumbnail``): the video goes on."""
    _, finalize = _video_init(mock_http)
    route = mock_http.put("https://up.li/thumb")
    route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(return_value=answer)

    async with httpx.AsyncClient() as client:
        urn = await _upload_video_to_linkedin(client, "tok", "member", b"0123456789", b"JPEG")

    assert urn == "urn:li:video:5" and finalize.called
    assert route.call_count == 1  # never retried


def _library_image(db, user, *, mime="image/jpeg", deleted=False):
    from app.models.media_asset import MediaAsset

    asset = MediaAsset(user_id=user.id, r2_key="lib/cover.jpg", public_url="http://media/lib/cover.jpg",
                       media_type="image", mime_type=mime, file_size=1000, file_name="cover", status="uploaded",
                       deleted_at=datetime.now(timezone.utc) if deleted else None)
    db.add(asset)
    db.commit()
    return asset


def _r2(monkeypatch, mock_http, media):
    monkeypatch.setattr("app.services.publish.media_selection.load_publish_media", lambda *a, **kw: [media])
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://r2.invalid/{key}")
    mock_http.get(f"https://r2.invalid/{media.r2_key}").mock(return_value=httpx.Response(200, content=b"MEDIA"))
    return mock_http.get("https://r2.invalid/lib/cover.jpg").mock(return_value=httpx.Response(200, content=b"COVER"))


async def test_publish_sends_the_videos_cover_from_the_library(db, mock_http, monkeypatch, fake_redis):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    cover = _library_image(db, user)
    video = PublishMedia(uuid4(), "u/p/v.mp4", "video", "video/mp4", 10)
    _r2(monkeypatch, mock_http, video)
    init, _ = _video_init(mock_http)
    thumb = mock_http.put("https://up.li/thumb").mock(return_value=httpx.Response(201))
    posts = mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:3"})
    )

    await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[video.id], cover_media_id=str(cover.id))

    assert json.loads(init.calls.last.request.content)["initializeUploadRequest"]["uploadThumbnail"] is True
    assert thumb.calls.last.request.content == b"COVER"
    assert json.loads(posts.calls.last.request.content)["content"]["media"]["id"] == "urn:li:video:5"


async def test_publish_refuses_a_cover_that_left_the_library_before_any_call(db, mock_http, monkeypatch, fake_redis):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    cover = _library_image(db, user, deleted=True)
    video = PublishMedia(uuid4(), "u/p/v.mp4", "video", "video/mp4", 10)
    _r2(monkeypatch, mock_http, video)

    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[video.id], cover_media_id=str(cover.id))

    assert exc.value.status_code == 400
    assert exc.value.failure_code == "media_unavailable"
    assert mock_http.calls.call_count == 0


async def test_a_photo_post_never_sends_a_cover(db, mock_http, monkeypatch, fake_redis):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    cover = _library_image(db, user)
    image = PublishMedia(uuid4(), "u/p/one.png", "image", "image/png", 10)
    cover_get = _r2(monkeypatch, mock_http, image)
    mock_http.post(IMAGES_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(200, json={"value": {"uploadUrl": "https://up.li/img", "image": "urn:li:image:7"}})
    )
    mock_http.put("https://up.li/img").mock(return_value=httpx.Response(201))
    mock_http.post(POSTS_URL).mock(return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:4"}))

    await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[image.id], cover_media_id=str(cover.id))

    assert not cover_get.called


async def test_the_provider_passes_the_first_parts_cover_on(db, monkeypatch):
    from app.services.networks.base import PartRequest
    from app.services.networks.linkedin import PROVIDER

    seen, cover_id = [], str(uuid4())

    async def _publish(**kwargs):
        seen.append(kwargs.get("cover_media_id"))
        return {"post_id": "urn:li:share:1", "permalink": None}

    monkeypatch.setattr("app.services.linkedin_connector.publish_to_linkedin", _publish)
    for first in (True, False):
        await PROVIDER.publish_part(db, PartRequest(
            user_id=uuid4(), connection_id=uuid4(), text="hi", post_id=None, media_ids=[], reply_to=None,
            is_first=first, settings={"network_settings": {"thumbnail_media_id": cover_id}},
        ))
    await PROVIDER.publish_part(db, PartRequest(
        user_id=uuid4(), connection_id=uuid4(), text="hi", post_id=None, media_ids=[], reply_to=None,
        is_first=True, settings={"network_settings": {}},
    ))

    assert seen == [cover_id, None, None]


# ── token life: no refresh grant, the expiry date decides ──────────────────────


async def test_publish_refuses_a_token_past_its_expiry_and_marks_it_expired(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(
        db, user, token_status="valid",
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )

    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id)

    assert exc.value.status_code == 403
    assert getattr(exc.value, "failure_code", None) == "auth"
    assert mock_http.calls.call_count == 0  # never reaches LinkedIn
    db.expire_all()
    assert db.get(SocialConnection, conn.id).token_status == "expired"


async def test_publish_with_a_live_token_sends_the_current_api_version(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(
        db, user, token_status="valid",
        token_expires_at=datetime.now(timezone.utc) + timedelta(days=59),
    )
    route = mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:1"})
    )

    await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[])

    request = route.calls.last.request
    assert request.headers["LinkedIn-Version"] == lc.LINKEDIN_API_VERSION == "202611"
    body = json.loads(request.content)
    assert body["author"] == f"urn:li:person:{conn.platform_user_id}"
    assert "content" not in body  # media_ids=[]: text only


async def test_publish_never_posts_the_text_without_its_media(db, mock_http, monkeypatch):
    """The R2 read of the chosen image fails: nothing goes to LinkedIn (a 502 the
    publisher retries), never the text alone."""
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    media = PublishMedia(uuid4(), "tests/one.png", "image", "image/png", 10)
    monkeypatch.setattr(
        "app.services.publish.media_selection.load_publish_media", lambda *a, **kw: [media]
    )
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url", lambda key: "https://r2.invalid/one.png"
    )
    mock_http.get("https://r2.invalid/one.png").mock(return_value=httpx.Response(404))
    posts = mock_http.post(POSTS_URL).mock(return_value=httpx.Response(201))

    with pytest.raises(HTTPException) as exc:
        await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[media.id])

    assert exc.value.status_code == 502
    # Ours, not LinkedIn's: out of retries it is internal_error.
    assert exc.value.failure_code == "internal_error"
    assert not posts.called


async def test_publish_uploads_the_one_image_and_attaches_its_urn(db, mock_http, monkeypatch):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    media = PublishMedia(uuid4(), "tests/one.png", "image", "image/png", 10)
    seen = {}

    def _load(db_, user_id, *, post_id=None, media_ids=None, alt_texts=None):
        seen["media_ids"] = media_ids
        return [media]

    monkeypatch.setattr("app.services.publish.media_selection.load_publish_media", _load)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url", lambda key: "https://r2.invalid/one.png"
    )
    mock_http.get("https://r2.invalid/one.png").mock(return_value=httpx.Response(200, content=b"png"))
    mock_http.post(IMAGES_URL, params={"action": "initializeUpload"}).mock(
        return_value=httpx.Response(
            200, json={"value": {"uploadUrl": "https://up.li/img", "image": "urn:li:image:7"}}
        )
    )
    mock_http.put("https://up.li/img").mock(return_value=httpx.Response(201))
    posts = mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:2"})
    )

    result = await publish_to_linkedin(db, user.id, "hello", conn.id, media_ids=[media.id])

    assert seen["media_ids"] == [media.id]
    assert json.loads(posts.calls.last.request.content)["content"]["media"]["id"] == "urn:li:image:7"
    assert result == {
        "post_id": "urn:li:share:2",
        "permalink": "https://www.linkedin.com/feed/update/urn:li:share:2",
    }


def test_post_content_is_media_for_one_asset_and_multi_image_for_more():
    """The Posts API's ``content``: one asset is ``media`` (alt only when held),
    2+ images are ``multiImage.images[]`` in order, each with its own alt."""
    assert lc.linkedin_post_content([]) is None
    assert lc.linkedin_post_content([("urn:li:image:1", None)]) == {
        "media": {"title": "Media", "id": "urn:li:image:1"}
    }
    assert lc.linkedin_post_content([("urn:li:video:9", " ")]) == {
        "media": {"title": "Media", "id": "urn:li:video:9"}
    }
    assert lc.linkedin_post_content([("urn:li:image:1", "A cat")]) == {
        "media": {"title": "Media", "id": "urn:li:image:1", "altText": "A cat"}
    }
    assert lc.linkedin_post_content(
        [("urn:li:image:1", "First"), ("urn:li:image:2", None), ("urn:li:image:3", "Third")]
    ) == {"multiImage": {"images": [
        {"id": "urn:li:image:1", "altText": "First"},
        {"id": "urn:li:image:2"},
        {"id": "urn:li:image:3", "altText": "Third"},
    ]}}



# ── little text ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, sent",
    [
        ("QA test (three images). Bye.", r"QA test \(three images\). Bye."),
        ("[a] {b} <c> |d|", r"\[a\] \{b\} \<c\> \|d\|"),
        ("ping @alice", r"ping \@alice"),
        ("*bold* _it_ ~strike~", r"\*bold\* \_it\_ \~strike\~"),
        ("a\\b", "a\\\\b"),  # a backslash is doubled, never left to escape what follows
        ("\\(", "\\\\\\("),
        ("Ship it #buildinpublic #AI2026", "Ship it #buildinpublic #AI2026"),
        ("#одеса", "#одеса"),  # a hashtag word is Unicode
        ("# 1 and #", r"\# 1 and \#"),
        ("C# rocks", r"C\# rocks"),
        ("#(x)", r"\#\(x\)"),
        ("plain words, 50% off! ok? \"q\" 'a' & $ ^ = + / : ; , .", "plain words, 50% off! ok? \"q\" 'a' & $ ^ = + / : ; , ."),
        ("😀 𝗯𝗼𝗹𝗱 café\nnew line\ttab", "😀 𝗯𝗼𝗹𝗱 café\nnew line\ttab"),
        ("", ""),
    ],
)
def test_little_text_escapes_every_reserved_character_but_keeps_hashtags(text, sent):
    """Posts API ``commentary`` is little text: an unescaped reserved character
    cuts the post there on LinkedIn with a 201 (QA on: "QA test (three…"
    arrived as "QA test")."""
    assert lc.linkedin_little_text(text) == sent


async def test_publish_sends_the_commentary_as_escaped_little_text(db, mock_http):
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    posts = mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:3"})
    )
    await publish_to_linkedin(db, user.id, "QA (test) @me #tag", conn.id, media_ids=[])
    assert json.loads(posts.calls.last.request.content)["commentary"] == r"QA \(test\) \@me #tag"


async def test_publish_keeps_a_3000_char_post_whose_escaped_text_is_longer(db, mock_http):
    """LinkedIn's 3,000 counts the rendered text, not the escaped field: a 3,000-char
    post of reserved characters (5,956 raw) went out whole on 11-27, so the
    cap stays on the user's text."""
    user = make_user(db)
    conn = make_linkedin_connection(db, user, token_status="valid")
    posts = mock_http.post(POSTS_URL).mock(
        return_value=httpx.Response(201, json={}, headers={"x-restli-id": "urn:li:share:4"})
    )
    await publish_to_linkedin(db, user.id, "()" * 1500, conn.id, media_ids=[])
    assert len(json.loads(posts.calls.last.request.content)["commentary"]) == 6000

async def test_ensure_fresh_keeps_a_live_token_without_a_refresh_grant(db, mock_http):
    from app.services.token_refresh import ensure_linkedin_token_fresh

    user = make_user(db)
    conn = make_linkedin_connection(
        db, user, refresh_token=None,
        token_expires_at=datetime.now(timezone.utc) + timedelta(days=3),  # in the old 7-day window
    )

    assert await ensure_linkedin_token_fresh(conn, db) is True
    assert conn.token_status == "valid"
    assert mock_http.calls.call_count == 0


def test_expire_lapsed_linkedin_tokens_marks_only_lapsed_linkedin_rows(db):
    from app.services.token_refresh import expire_lapsed_linkedin_tokens
    from tests.factories import make_threads_connection

    user = make_user(db)
    now = datetime.now(timezone.utc)
    lapsed = make_linkedin_connection(db, user, token_expires_at=now - timedelta(hours=1))
    live = make_linkedin_connection(db, user, token_expires_at=now + timedelta(days=1))
    threads = make_threads_connection(db, user, token_expires_at=now - timedelta(hours=1))

    assert expire_lapsed_linkedin_tokens(db, now) == 1

    db.expire_all()
    assert db.get(SocialConnection, lapsed.id).token_status == "expired"
    assert db.get(SocialConnection, live.id).token_status == "valid"
    assert db.get(SocialConnection, threads.id).token_status == "valid"


def test_a_lapsed_linkedin_token_needs_a_reconnect():
    from types import SimpleNamespace

    from app.services.connection_token_preflight import token_needs_reconnect
    from app.services.delivery_rearm import connection_needs_reconnect

    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    future = datetime.now(timezone.utc) + timedelta(days=1)

    def conn(platform, expires):
        return SimpleNamespace(
            platform=platform, token_status="valid", auth_version="oauth2",
            token_expires_at=expires, access_token="tok", refresh_token=None,
        )

    assert connection_needs_reconnect(conn("linkedin", past))
    assert not connection_needs_reconnect(conn("linkedin", future))
    assert token_needs_reconnect(conn("linkedin", past))
    assert not token_needs_reconnect(conn("linkedin", future))
    # Platforms with a refresh grant renew past the date: the date alone decides nothing.
    assert not connection_needs_reconnect(conn("bluesky", past))
