"""Pinterest: connect, boards, token rotation, Pins, delete,
the preview gate, the schedule-time issues and the channel-data walk.

Real routes, connector, provider and DB; fake Redis (the send journal, the
refresh lock); only Pinterest's HTTP is stubbed (respx, every unrouted call
fails the test), with the response shapes of the v5 OpenAPI description.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors.pinterest_publish import JOURNAL_PREFIX, delete_from_pinterest, publish_to_pinterest
from app.services.networks import deletion
from app.services.networks.base import PartRequest
from app.services.networks.registry import get_provider
from tests.factories import auth_headers, make_connection, make_post, make_post_media, make_user
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

API = "https://api.pinterest.com/v5"
BOARD = "549755885175"
PINTEREST = get_provider("pinterest")
ACCOUNT = {"id": "1234567890", "username": "reveriestudio", "account_type": "BUSINESS", "business_name": "Reverie Studio",
           "profile_image": "https://i.pinimg.com/600x/avatar.jpg", "website_url": "https://reverie.example",
           "about": "Cars, explained.", "board_count": 3, "pin_count": 12, "follower_count": 40,
           "following_count": 7, "monthly_views": 900}
GRANT = {"access_token": "pina_original", "token_type": "bearer", "expires_in": 2592000,
         "refresh_token": "pinr_original", "refresh_token_expires_in": 5184000,
         "scope": "boards:read,boards:write,pins:read,pins:write,user_accounts:read"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr(settings, "pinterest_client_id", "client-id")
    monkeypatch.setattr(settings, "pinterest_client_secret", "test-only")
    monkeypatch.setattr(settings, "pinterest_api_base", API)
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://signed.example/{key}")
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)


@pytest.fixture()
def owner(db):
    user = make_user(db, is_admin=True)
    conn = make_connection(db, user, platform="pinterest", platform_user_id=ACCOUNT["id"], platform_username="reveriestudio",
                           access_token="pina_live", refresh_token="pinr_live",
                           token_expires_at=datetime.now(timezone.utc) + timedelta(days=20))
    db.commit()
    return user, conn


def _body(route, index: int = -1) -> dict:
    return json.loads(route.calls[index].request.content)


def _pin_answer(pin_id="9001"):
    return httpx.Response(201, json={"id": pin_id, "board_id": BOARD, "created_at": "2026-11-24T10:00:00"})


def _registered(media_id: str):
    return httpx.Response(201, json={"media_id": media_id, "upload_url": "https://upload.example/", "upload_parameters": {}})


# ─── the preview gate ────────────────────────────────────────────────────────


def test_a_normal_user_sees_and_connects_pinterest_but_not_anothers_boards(client, db):
    """Public since Pinterest granted Standard access."""
    user = make_user(db, plan="free")
    other = make_connection(db, make_user(db, is_admin=True), platform="pinterest")
    db.commit()
    headers = auth_headers(user)
    assert "pinterest" in [n["platform"] for n in client.get("/api/networks", headers=headers).json()["networks"]]
    response = client.get("/api/accounts/pinterest/auth-url", headers=headers)
    assert response.status_code == 200 and "pinterest.com/oauth" in response.json()["auth_url"]
    assert client.get(f"/api/accounts/pinterest/{other.id}/boards", headers=headers).status_code == 404
    response = client.post(f"/api/accounts/pinterest/{other.id}/boards", headers=headers, json={"label": "New"})
    assert response.status_code == 404


def test_without_keys_the_tile_says_not_configured(client, db, monkeypatch):
    monkeypatch.setattr(settings, "pinterest_client_secret", None)
    response = client.get("/api/accounts/pinterest/auth-url", headers=auth_headers(make_user(db, is_admin=True)))
    assert (response.status_code, response.json()["code"]) == (503, "pinterest_not_configured")


# ─── connect, boards, rotation ───────────────────────────────────────────────


def test_reviewer_connects_lists_and_makes_boards_and_the_grant_rotates(client, db, mock_http):  # noqa: F811
    reviewer = make_user(db)
    reviewer.is_app_reviewer = True
    db.commit()
    headers = auth_headers(reviewer)
    rotated = {**GRANT, "access_token": "pina_rotated", "refresh_token": "pinr_rotated"}
    tokens = mock_http.post(f"{API}/oauth/token").mock(side_effect=[
        httpx.Response(200, json=GRANT), httpx.Response(200, json=rotated)])
    mock_http.get(f"{API}/user_account").mock(return_value=httpx.Response(200, json=ACCOUNT))
    boards = mock_http.get(f"{API}/boards").mock(side_effect=[
        httpx.Response(200, json={"items": [{"id": BOARD, "name": "Cars", "privacy": "PUBLIC"}], "bookmark": "b2"}),
        httpx.Response(200, json={"items": [{"id": "77", "name": "Drafts", "privacy": "SECRET"}], "bookmark": None}),
    ])
    made = mock_http.post(f"{API}/boards").mock(return_value=httpx.Response(201, json={"id": "88", "name": "Trips",
                                                                                       "privacy": "PUBLIC"}))

    url = client.get("/api/accounts/pinterest/auth-url", headers=headers).json()
    query = parse_qs(urlsplit(url["auth_url"]).query)
    assert url["auth_url"].startswith("https://www.pinterest.com/oauth/?")
    assert query["scope"] == ["boards:read,boards:write,pins:read,pins:write,user_accounts:read"]
    assert query["redirect_uri"] == [settings.pinterest_redirect_uri]
    response = client.post("/api/accounts/pinterest/callback", headers=headers,
                           json={"code": "code-1", "state": url["state"]})
    assert response.status_code == 200, response.text
    assert tokens.calls[0].request.headers["Authorization"].startswith("Basic ")
    assert parse_qs(tokens.calls[0].request.content.decode())["grant_type"] == ["authorization_code"]
    conn = db.query(SocialConnection).filter_by(user_id=reviewer.id, platform="pinterest").one()
    assert (conn.platform_user_id, conn.platform_username, conn.platform_display_name) == (ACCOUNT["id"], "reveriestudio", "Reverie Studio")
    assert conn.refresh_token == "pinr_original"
    assert json.loads(conn.platform_auth_meta)["account_type"] == "BUSINESS"

    listed = client.get(f"/api/accounts/pinterest/{conn.id}/boards", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"can_create": True, "options": [
        {"value": BOARD, "label": "Cars", "detail": "public"}, {"value": "77", "label": "Drafts", "detail": "secret"}]}
    assert boards.calls[1].request.url.params["bookmark"] == "b2"

    # The access token is due: the next call refreshes it, and the rotated refresh token replaces the old one.
    conn.token_expires_at = datetime.now(timezone.utc) + timedelta(hours=2)
    db.commit()
    created = client.post(f"/api/accounts/pinterest/{conn.id}/boards", headers=headers, json={"label": " Trips "})
    assert created.status_code == 200, created.text
    assert created.json() == {"value": "88", "label": "Trips", "detail": "public"}
    assert _body(made) == {"name": "Trips"}
    assert parse_qs(tokens.calls[1].request.content.decode())["refresh_token"] == ["pinr_original"]
    assert made.calls.last.request.headers["Authorization"] == "Bearer pina_rotated"
    db.expire_all()
    assert (conn.access_token, conn.refresh_token) == ("pina_rotated", "pinr_rotated")


def test_a_refused_refresh_marks_the_account_for_reconnect(db, owner, mock_http):  # noqa: F811
    from app.tasks.connection_auth_alerts import DEAD_TOKEN_STATUSES
    from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh_sync

    _user, conn = owner
    conn.token_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db.commit()
    mock_http.post(f"{API}/oauth/token").mock(return_value=httpx.Response(400, json={"code": 1, "message": "x"}))
    assert ensure_pinterest_token_fresh_sync(conn, db) is False
    db.expire_all()
    assert conn.token_status == "refresh_failed" and conn.token_status in DEAD_TOKEN_STATUSES


def test_an_unanswered_refresh_is_retryable_not_a_reconnect(db, owner, mock_http):  # noqa: F811
    from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh_sync

    _user, conn = owner
    conn.token_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db.commit()
    mock_http.post(f"{API}/oauth/token").mock(return_value=httpx.Response(503))
    with pytest.raises(HTTPException) as exc:
        ensure_pinterest_token_fresh_sync(conn, db)
    assert exc.value.status_code == 503
    db.expire_all()
    assert conn.token_status == "valid"


async def test_the_nightly_sweep_renews_an_idle_grant_and_survives_an_outage(db, owner, mock_http):  # noqa: F811
    """An idle account's grant is renewed by the nightly sweep, a lapsed access token too;
    a row Pinterest does not answer for is skipped, not fatal; a fresh one is not touched."""
    from app.services.token_refresh import refresh_expiring_tokens

    user, lapsed = owner
    lapsed.token_expires_at = datetime.now(timezone.utc) - timedelta(days=3)
    down = make_connection(db, user, platform="pinterest", platform_user_id="222", access_token="pina_down",
                           refresh_token="pinr_down", token_expires_at=datetime.now(timezone.utc) + timedelta(hours=5))
    fresh = make_connection(db, user, platform="pinterest", platform_user_id="333", access_token="pina_fresh",
                            refresh_token="pinr_fresh", token_expires_at=datetime.now(timezone.utc) + timedelta(days=9))
    db.commit()
    rotated = {**GRANT, "access_token": "pina_rotated", "refresh_token": "pinr_rotated"}

    def _answer(request):
        sent = parse_qs(request.content.decode())["refresh_token"]
        return httpx.Response(503) if sent == ["pinr_down"] else httpx.Response(200, json=rotated)

    tokens = mock_http.post(f"{API}/oauth/token").mock(side_effect=_answer)
    await refresh_expiring_tokens()

    assert tokens.call_count == 2
    db.expire_all()
    assert (lapsed.access_token, lapsed.refresh_token, lapsed.token_status) == ("pina_rotated", "pinr_rotated", "valid")
    assert lapsed.token_expires_at > datetime.now(timezone.utc) + timedelta(days=29)
    assert (down.refresh_token, down.token_status) == ("pinr_down", "valid")
    assert fresh.access_token == "pina_fresh"


# ─── what each Pin sends ─────────────────────────────────────────────────────


async def test_an_image_pin_carries_board_title_link_and_alt(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1", alt_text="A red car")
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer())

    result = await publish_to_pinterest(db, user.id, "Spring service checklist", conn.id, media_ids=[image.id],
                                        board_id=BOARD, title="Checklist", link="https://reverie.example/spring")

    assert result == {"post_id": "9001", "permalink": "https://www.pinterest.com/pin/9001/"}
    assert _body(pins) == {"board_id": BOARD, "description": "Spring service checklist", "title": "Checklist",
                           "link": "https://reverie.example/spring", "alt_text": "A red car",
                           "media_source": {"source_type": "image_url", "url": "https://signed.example/k1"}}
    assert pins.calls.last.request.headers["Authorization"] == "Bearer pina_live"


async def test_two_to_five_images_go_as_a_carousel(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    media = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(3)]
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer())

    await publish_to_pinterest(db, user.id, "", conn.id, media_ids=[m.id for m in media], board_id=BOARD)

    assert _body(pins) == {"board_id": BOARD, "media_source": {
        "source_type": "multiple_image_urls", "items": [{"url": f"https://signed.example/k{i}"} for i in range(3)]}}


async def test_a_video_pin_registers_uploads_waits_then_pins_once(owner, db, mock_http, monkeypatch):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle, bucket=None: handle.write(b"mp4"))
    register = mock_http.post(f"{API}/media").mock(return_value=httpx.Response(201, json={
        "media_id": "12345", "media_type": "video", "upload_url": "https://pinterest-media-upload.s3.amazonaws.com/",
        "upload_parameters": {"key": "uploads/12345", "policy": "p", "x-amz-signature": "s"}}))
    upload = mock_http.post("https://pinterest-media-upload.s3.amazonaws.com/").mock(return_value=httpx.Response(204))
    status = mock_http.get(f"{API}/media/12345").mock(side_effect=[
        httpx.Response(200, json={"media_id": "12345", "status": "processing"}),
        httpx.Response(200, json={"media_id": "12345", "status": "succeeded"})])
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer("9100"))

    result = await publish_to_pinterest(db, user.id, "Tyre change in 60 s", conn.id, media_ids=[video.id], board_id=BOARD)

    assert result["post_id"] == "9100"
    assert _body(register) == {"media_type": "video"}
    sent = upload.calls.last.request.content
    assert b'name="key"' in sent and b"uploads/12345" in sent and b"mp4" in sent
    assert status.call_count == 2
    assert _body(pins)["media_source"] == {"source_type": "video_id", "media_id": "12345", "cover_image_key_frame_time": 0}


async def test_a_failed_video_is_terminal_and_the_next_publish_uploads_it_anew(  # noqa: F811
    owner, db, mock_http, monkeypatch,
):
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle, bucket=None: handle.write(b"x"))
    register = mock_http.post(f"{API}/media").mock(side_effect=[_registered("5"), _registered("6")])
    mock_http.post("https://upload.example/").mock(return_value=httpx.Response(204))
    mock_http.get(f"{API}/media/5").mock(return_value=httpx.Response(200, json={"status": "failed"}))
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (422, "pinterest_video_failed")

    mock_http.get(f"{API}/media/6").mock(return_value=httpx.Response(200, json={"status": "succeeded"}))
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer("9101"))
    result = await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
    assert result["post_id"] == "9101"
    assert register.call_count == 2 and pins.call_count == 1
    assert _body(pins)["media_source"]["media_id"] == "6"


async def test_a_refused_video_upload_registers_a_new_one_next_time(owner, db, mock_http, monkeypatch):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle, bucket=None: handle.write(b"x"))
    register = mock_http.post(f"{API}/media").mock(side_effect=[_registered("5"), _registered("6")])
    mock_http.post("https://upload.example/").mock(side_effect=[httpx.Response(403), httpx.Response(204)])
    mock_http.get(f"{API}/media/6").mock(return_value=httpx.Response(200, json={"status": "succeeded"}))
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer("9102"))
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
    assert exc.value.status_code == 502 and not pins.called

    result = await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
    assert result["post_id"] == "9102" and register.call_count == 2


async def test_a_dead_video_keeps_the_mark_of_a_pin_already_sent(owner, db, mock_http, monkeypatch):  # noqa: F811
    """``sent_at`` outlives the forgotten upload: the Pin a lost answer made is found, never made twice."""
    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle, bucket=None: handle.write(b"x"))
    mock_http.post(f"{API}/media").mock(side_effect=[_registered("5"), _registered("6")])
    mock_http.post("https://upload.example/").mock(return_value=httpx.Response(204))
    mock_http.get(f"{API}/media/5").mock(side_effect=[
        httpx.Response(200, json={"status": "succeeded"}), httpx.Response(200, json={"status": "failed"})])
    mock_http.get(f"{API}/media/6").mock(return_value=httpx.Response(200, json={"status": "succeeded"}))
    pins = mock_http.post(f"{API}/pins").mock(return_value=httpx.Response(502))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    mock_http.get(f"{API}/pins").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "9103", "board_id": BOARD, "description": "x", "created_at": now}], "bookmark": None}))
    for expected in (502, 422):
        with pytest.raises(HTTPException) as exc:
            await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
        assert exc.value.status_code == expected

    result = await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD)
    assert result["post_id"] == "9103" and pins.call_count == 1


def _library_image(db, user, *, mime="image/jpeg", key="lib/cover.jpg"):
    from app.models.media_asset import MediaAsset

    asset = MediaAsset(user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="image",
                       mime_type=mime, file_size=1000, file_name="cover", status="uploaded")
    db.add(asset)
    db.commit()
    return asset


def _video_routes(mock_http, monkeypatch, media_ids):  # noqa: F811
    monkeypatch.setattr("app.services.r2_storage.download_fileobj", lambda key, handle, bucket=None: handle.write(b"x"))
    mock_http.post(f"{API}/media").mock(side_effect=[_registered(m) for m in media_ids])
    mock_http.post("https://upload.example/").mock(return_value=httpx.Response(204))
    for m in media_ids:
        mock_http.get(f"{API}/media/{m}").mock(return_value=httpx.Response(200, json={"status": "succeeded"}))


async def test_a_video_pins_cover_is_its_picture_else_its_frame(owner, db, mock_http, monkeypatch):  # noqa: F811
    """The library picture goes as ``cover_image_url`` (alone, the frame unsent), the frame in
    whole seconds as ``cover_image_key_frame_time``; none set stays the first frame; an image Pin carries neither."""
    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    image = make_post_media(db, post, media_type="image", r2_key="k1", position=1)
    db.commit()
    _video_routes(mock_http, monkeypatch, ["1", "2", "3"])
    pins = mock_http.post(f"{API}/pins").mock(side_effect=[_pin_answer(str(9200 + i)) for i in range(4)])

    for i, kwargs in enumerate(({"cover_media_id": str(cover.id), "cover_frame_ms": 4200},
                                {"cover_frame_ms": 4600}, {})):
        await publish_to_pinterest(db, user.id, f"v{i}", conn.id, media_ids=[video.id], board_id=BOARD, **kwargs)
    await publish_to_pinterest(db, user.id, "img", conn.id, media_ids=[image.id], board_id=BOARD,
                               cover_media_id=str(cover.id), cover_frame_ms=4200)

    picture, frame, plain, photo = (_body(pins, i)["media_source"] for i in range(4))
    assert picture == {"source_type": "video_id", "media_id": "1", "cover_image_url": "https://signed.example/lib/cover.jpg"}
    assert frame == {"source_type": "video_id", "media_id": "2", "cover_image_key_frame_time": 5}
    assert plain == {"source_type": "video_id", "media_id": "3", "cover_image_key_frame_time": 0}
    assert photo == {"source_type": "image_url", "url": "https://signed.example/k1"}


async def test_a_video_pin_whose_cover_left_the_library_is_refused_before_any_call(
    owner, db, mock_http, monkeypatch,  # noqa: F811
):
    user, conn = owner
    gone = _library_image(db, user)
    gone.deleted_at = datetime.now(timezone.utc)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    with pytest.raises(HTTPException) as refused:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD,
                                   cover_media_id=str(gone.id))
    assert refused.value.status_code == 400 and "no longer in your media library" in refused.value.detail
    assert not mock_http.calls


async def test_a_cover_gone_after_the_pin_was_sent_never_makes_a_second_pin(
    owner, db, mock_http, monkeypatch,  # noqa: F811
):
    """A lost answer, then the cover is deleted: the retry looks the Pin up, never refuses or sends twice."""
    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    _video_routes(mock_http, monkeypatch, ["1"])
    pins = mock_http.post(f"{API}/pins").mock(return_value=httpx.Response(502))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    mock_http.get(f"{API}/pins").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "9300", "board_id": BOARD, "description": "x", "created_at": now}], "bookmark": None}))
    with pytest.raises(HTTPException):
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD,
                                   cover_media_id=str(cover.id))
    cover.deleted_at = datetime.now(timezone.utc)
    db.commit()

    result = await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[video.id], board_id=BOARD,
                                        cover_media_id=str(cover.id))
    assert result["post_id"] == "9300" and pins.call_count == 1


async def test_no_board_or_no_media_is_refused_before_any_call(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, board_id=None)
    assert exc.value.code == "pinterest_board_required"
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, board_id=BOARD)
    assert exc.value.status_code == 400
    assert not mock_http.calls


async def test_the_provider_sends_the_board_the_post_stores(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user, per_connection_settings={str(conn.id): {"board_id": BOARD, "title": "T"}})
    make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer())

    await PINTEREST.publish_part(db, PartRequest(user_id=user.id, connection_id=conn.id, text="Hi", post_id=post.id,
                                                 media_ids=None, reply_to=None, is_first=True))

    assert (_body(pins)["board_id"], _body(pins)["title"]) == (BOARD, "T")


async def test_the_provider_passes_the_cover_settings_on(owner, db, mock_http, monkeypatch):  # noqa: F811
    user, conn = owner
    cover = _library_image(db, user)
    post = make_post(db, user, per_connection_settings={str(conn.id): {
        "board_id": BOARD, "thumbnail_media_id": str(cover.id), "video_cover_timestamp_ms": 3000}})
    make_post_media(db, post, media_type="video", r2_key="v1", mime_type="video/mp4")
    db.commit()
    _video_routes(mock_http, monkeypatch, ["1"])
    pins = mock_http.post(f"{API}/pins").mock(return_value=_pin_answer())

    await PINTEREST.publish_part(db, PartRequest(user_id=user.id, connection_id=conn.id, text="Hi", post_id=post.id,
                                                 media_ids=None, reply_to=None, is_first=True))

    assert _body(pins)["media_source"]["cover_image_url"] == "https://signed.example/lib/cover.jpg"
    assert "cover_image_key_frame_time" not in _body(pins)["media_source"]


# ─── no duplicate Pin on a retry ─────────────────────────────────────────────


async def test_a_lost_answer_is_looked_up_never_sent_twice(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(side_effect=[httpx.Response(502), _pin_answer("never")])
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "Once", conn.id, media_ids=[image.id], board_id=BOARD)
    assert exc.value.status_code == 502
    assert fake_redis.keys(f"{JOURNAL_PREFIX}*")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    listed = mock_http.get(f"{API}/pins").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "other", "board_id": BOARD, "description": "Something else", "created_at": now},
        {"id": "9200", "board_id": BOARD, "description": "Once", "created_at": now}], "bookmark": None}))

    result = await publish_to_pinterest(db, user.id, "Once", conn.id, media_ids=[image.id], board_id=BOARD)

    assert result["post_id"] == "9200"
    assert pins.call_count == 1 and listed.called


async def test_a_failed_lookup_is_retried_later_not_resent(owner, db, mock_http):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(return_value=httpx.Response(500))
    with pytest.raises(HTTPException):
        await publish_to_pinterest(db, user.id, "Once", conn.id, media_ids=[image.id], board_id=BOARD)
    mock_http.get(f"{API}/pins").mock(return_value=httpx.Response(503))
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "Once", conn.id, media_ids=[image.id], board_id=BOARD)
    assert exc.value.status_code == 502 and pins.call_count == 1


async def test_a_refused_pin_clears_the_journal_and_a_401_asks_for_reconnect(owner, db, mock_http, fake_redis):  # noqa: F811
    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    mock_http.post(f"{API}/pins").mock(return_value=httpx.Response(401, json={"code": 2, "message": "auth"}))
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[image.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (401, "pinterest_auth_failed")
    assert not fake_redis.keys(f"{JOURNAL_PREFIX}*")
    db.expire_all()
    assert conn.token_status == "expired"


async def test_trial_access_403_is_its_own_terminal_reason(owner, db, mock_http, fake_redis):  # noqa: F811
    """Pinterest's 403 code 29 (Trial access may not create Pins) says so — read
    from its structured ``code``; any other 403 stays ``pinterest_forbidden``."""
    from app.services import publish_failure_codes as codes

    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    pins = mock_http.post(f"{API}/pins").mock(side_effect=[
        httpx.Response(403, json={"code": 29, "message": "You are not permitted to access that resource."}),
        httpx.Response(403, json={"code": 3, "message": "Not permitted"}),
    ])
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[image.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (422, "pinterest_trial_access")
    assert codes.carried_media_reason(exc.value) == codes.PINTEREST_TRIAL_ACCESS
    assert codes.client_failure_code(exc.value) == codes.CLIENT_ERROR
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "y", conn.id, media_ids=[image.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (422, "pinterest_forbidden")
    assert codes.carried_media_reason(exc.value) is None
    assert pins.call_count == 2
    db.expire_all()
    assert conn.token_status != "expired"

async def test_sandbox_board_400_is_its_own_terminal_reason(owner, db, mock_http, fake_redis):  # noqa: F811
    """Pinterest's 400 code 15 (a board made on the sandbox API takes no
    production Pins) tells the user to pick another board; any other 400 stays
    ``pinterest_declined``."""
    from app.services import publish_failure_codes as codes

    user, conn = owner
    post = make_post(db, user)
    image = make_post_media(db, post, media_type="image", r2_key="k1")
    db.commit()
    mock_http.post(f"{API}/pins").mock(side_effect=[
        httpx.Response(400, json={"code": 15, "message": "Cannot add non-sandbox pins on sandbox boards"}),
        httpx.Response(400, json={"code": 1, "message": "Invalid parameters"}),
    ])
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "x", conn.id, media_ids=[image.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (422, "pinterest_sandbox_board")
    assert codes.carried_media_reason(exc.value) == codes.PINTEREST_SANDBOX_BOARD
    assert codes.client_failure_code(exc.value) == codes.CLIENT_ERROR
    with pytest.raises(HTTPException) as exc:
        await publish_to_pinterest(db, user.id, "y", conn.id, media_ids=[image.id], board_id=BOARD)
    assert (exc.value.status_code, exc.value.code) == (422, "pinterest_declined")



# ─── delete ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("answer", "outcome"), [(204, deletion.DELETED), (404, deletion.ALREADY_GONE),
                                                 (403, deletion.FORBIDDEN), (429, deletion.RATE_LIMITED),
                                                 (500, deletion.PLATFORM_ERROR), (401, deletion.AUTH)])
async def test_delete_answers_by_status(owner, db, mock_http, answer, outcome):  # noqa: F811
    _user, conn = owner
    route = mock_http.delete(f"{API}/pins/9001").mock(return_value=httpx.Response(answer))
    if outcome in (deletion.DELETED, deletion.ALREADY_GONE):
        assert await delete_from_pinterest(db, conn, "9001") == outcome
    else:
        with pytest.raises(deletion.DeleteFailed) as exc:
            await delete_from_pinterest(db, conn, "9001")
        assert exc.value.code == outcome
    assert route.calls.last.request.headers["Authorization"] == "Bearer pina_live"


# ─── schedule-time issues ────────────────────────────────────────────────────


def test_schedule_issues_name_the_board_and_the_media_rules():
    from app.services.publish_media_pinterest import collect_pinterest_media_issues, collect_pinterest_post_issues

    def item(kind="image", mime="image/jpeg", **extra):
        return SimpleNamespace(media_type=kind, mime_type=mime, **extra)

    conn = SimpleNamespace(id="c1")
    codes = lambda issues: [i.code for i in issues]  # noqa: E731
    assert codes(collect_pinterest_post_issues(SimpleNamespace(per_connection_settings={}), conn, [[item()]])) == [
        "setting_required"]
    chosen = SimpleNamespace(per_connection_settings={"c1": {"board_id": BOARD}})
    assert collect_pinterest_post_issues(chosen, conn, [[item()]]) == []
    assert codes(collect_pinterest_post_issues(chosen, conn, [[]])) == ["media_required"]
    assert codes(collect_pinterest_media_issues([item(), item("video", "video/mp4")])) == ["unsupported_media_set"]
    assert codes(collect_pinterest_media_issues([item(width=1000, height=1500), item(width=1000, height=1000)])) == [
        "carousel_image_sizes"]
    assert codes(collect_pinterest_media_issues([item("video", "video/mp4", duration_seconds=2)])) == ["video_too_short"]
    assert codes(collect_pinterest_media_issues([item(mime="image/gif")])) == ["unsupported_image_type"]


def test_settings_validate_board_title_and_link():
    from app.services.networks.settings_models import NetworkSettingsInvalid

    assert PINTEREST.validate_settings({}).board_id is None
    assert PINTEREST.validate_settings({"board_id": BOARD, "title": " ", "link": ""}).title is None
    for bad in ({"board_id": "abc"}, {"title": "t" * 101}, {"link": "ftp://x"}):
        with pytest.raises(NetworkSettingsInvalid):
            PINTEREST.validate_settings(bad)


# ─── channel data ────────────────────────────────────────────────────────────


async def test_the_walk_reads_own_pins_with_their_numbers(mock_http):  # noqa: F811
    from app.services.x_data import pages_pinterest
    from app.services.x_data.pages_platform import FetchStop

    mock_http.get(f"{API}/pins").mock(side_effect=[httpx.Response(200, json={"bookmark": "n2", "items": [
        {"id": "1", "title": "Spring", "description": "Checklist", "created_at": "2026-11-20T10:00:00",
         "board_id": BOARD, "media": {"media_type": "image", "images": {"600x": {"url": "https://i.pinimg.com/600x/a.jpg"}}},
         "pin_metrics": {"lifetime_metrics": {"impression": 120, "reaction": 4, "comment": 1, "save": 9}}},
        {"id": "2", "parent_pin_id": "77", "board_id": BOARD, "media": {}}]}), httpx.Response(401)])
    context = {"token": "pina_live", "base": API}
    async with httpx.AsyncClient() as client:
        page = await pages_pinterest.fetch_page(client, context, "posts", None)
        assert page.ids == {"1", "2"} and page.next_cursor == "n2"
        assert len(page.items) == 1
        pin = page.items[0]
        assert (pin["text"], pin["views"], pin["likes"], pin["replies"], pin["reposts"]) == ("Spring — Checklist", 120, 4, 1, 9)
        assert pin["media_urls"] == ["https://i.pinimg.com/600x/a.jpg"]
        assert pin["permalink"] == "https://www.pinterest.com/pin/1/"
        with pytest.raises(FetchStop):
            await pages_pinterest.fetch_page(client, context, "posts", "n2")


def test_the_composer_save_keeps_the_board_title_and_link(client, db, owner):
    user, conn = owner
    settings_in = {"board_id": BOARD, "title": "Checklist", "link": "https://reverie.example/spring"}
    response = client.post("/api/posts", headers=auth_headers(user), json={
        "content": "Spring", "social_connection_id": str(conn.id),
        "connection_platform_settings": {str(conn.id): settings_in}})
    assert response.status_code == 201, response.text
    stored = response.json()["per_connection_settings"][str(conn.id)]
    assert {key: stored.get(key) for key in settings_in} == settings_in
    bad = client.post("/api/posts", headers=auth_headers(user), json={
        "content": "Spring", "social_connection_id": str(conn.id),
        "connection_platform_settings": {str(conn.id): {"board_id": "not-a-board"}}})
    assert bad.status_code == 422 and bad.json()["code"] == "network_settings_invalid"
