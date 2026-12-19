"""Login Kit through the real HTTP router, session, PostgreSQL and encrypted grant columns."""
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
from sqlalchemy import text

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors.tiktok import API
from tests.factories import auth_headers, make_user
from tests.test_x_data_refresh import no_enqueue  # noqa: F401


def test_reviewer_connect_refresh_reconnect_and_role_loss(client, db, mock_http, monkeypatch):
    reviewer = make_user(db, plan="free")
    reviewer.is_app_reviewer = True
    db.commit()
    headers = auth_headers(reviewer)
    base = "/api/accounts/tiktok"
    monkeypatch.setattr(settings, "tiktok_use_sandbox", True)
    monkeypatch.setattr(settings, "tiktok_sandbox_client_key", "sandbox-key")
    monkeypatch.setattr(settings, "tiktok_sandbox_client_secret", "test-only")
    scope = "user.info.basic,user.info.profile,user.info.stats,video.publish"
    grant = {"access_token": "grant-original", "refresh_token": "refresh-original", "scope": scope,
             "expires_in": 86400, "refresh_expires_in": 31536000, "open_id": "open1"}
    next_grant = {**grant, "access_token": "grant-rotated", "refresh_token": "refresh-rotated"}
    tokens = mock_http.post(f"{API}/oauth/token/").mock(side_effect=[
        httpx.Response(200, json=grant), httpx.Response(200, json=next_grant),
        httpx.Response(200, json={**grant, "scope": "user.info.basic"}),
    ])
    profile = {"open_id": "open1", "display_name": "Reviewer", "username": "reviewer",
               "bio_description": "Test profile", "profile_deep_link": "https://www.tiktok.com/@reviewer",
               "profile_web_link": "https://www.tiktok.com/@reviewer?web",
               "follower_count": 0, "following_count": 4, "likes_count": 3, "video_count": 2}
    profiles = mock_http.get(f"{API}/user/info/").mock(side_effect=[
        httpx.Response(200, json={"data": {"user": profile}, "error": {"code": "ok"}}),
        httpx.Response(200, json={"data": {"user": {"open_id": "open1", "display_name": "Reviewer"}}, "error": {"code": "ok"}}),
    ])
    creator = {"creator_avatar_url": "https://test.tiktokcdn.com/a", "creator_username": "reviewer",
               "creator_nickname": "Reviewer", "privacy_level_options": ["SELF_ONLY"], "comment_disabled": True,
               "duet_disabled": True, "stitch_disabled": True, "max_video_post_duration_sec": 30}
    query = mock_http.post(f"{API}/post/publish/creator_info/query/").mock(
        return_value=httpx.Response(200, json={"data": creator, "error": {"code": "ok"}}))

    def connect():
        state = client.get(f"{base}/auth-url", headers=headers).json()["state"]
        r = client.post(f"{base}/callback", headers=headers, json={"code": "test-code", "state": state})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    connection_id = connect()
    detail_url = f"/api/accounts/{connection_id}/detail"
    detail = client.get(detail_url, headers=headers).json()
    assert detail["bio"] == "Test profile"
    assert detail["profile_insights"]["followers_count"] == 0
    assert detail["profile_insights"]["total_likes"] == 3
    assert detail["profile_insights"]["profile_web_url"] == "https://www.tiktok.com/@reviewer?web"
    assert "profile_web_link" in profiles.calls[0].request.url.params["fields"]
    connection = db.query(SocialConnection).filter_by(platform="tiktok", user_id=reviewer.id).one()
    stored_token = db.execute(text("SELECT access_token FROM social_connections WHERE id=:id"),
                              {"id": connection.id}).scalar_one()
    assert stored_token and "grant-original" not in stored_token
    connection.token_expires_at = datetime.now(timezone.utc)
    db.commit()
    r = client.get(f"{base}/{connection_id}/creator-info", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == creator
    assert parse_qs(tokens.calls[1].request.content.decode())["refresh_token"] == ["refresh-original"]
    assert query.calls.last.request.headers["Authorization"] == "Bearer grant-rotated"
    db.expire_all()
    assert connection.refresh_token == "refresh-rotated"
    assert connect() == connection_id
    assert "follower_count" not in profiles.calls.last.request.url.params["fields"]
    assert client.get(detail_url, headers=headers).json()["profile_insights"]["followers_count"] is None
    assert client.get(f"{base}/{connection_id}/creator-info", headers=headers).status_code == 403
    reviewer.is_app_reviewer = False
    db.commit()
    assert client.get(detail_url, headers=headers).status_code == 403
    assert not client.get("/api/accounts", headers=headers).json()["connectors"]


def test_display_api_refresh_reaches_the_reviewers_archive(client, db, mock_http):
    import asyncio
    from datetime import timedelta
    from app.services.connectors.meta_connect import upsert_connection
    from app.services.x_data.connect import run_connect_ingestion

    owner = make_user(db, plan="free")
    owner.is_app_reviewer = True
    db.commit()
    conn = upsert_connection(db, owner.id, "tiktok", platform_user_id="display",
        username=None, display_name="Reviewer", avatar_url=None, followers_count=None,
        access_token="display-token", refresh_token="display-refresh", expires_in=86400,
        granted=["user.info.basic", "video.list"], auth_meta={"sandbox": settings.tiktok_use_sandbox})
    now = datetime.now(timezone.utc)
    video = {"id": "185", "video_description": "Recent", "create_time": int(now.timestamp()),
             "view_count": 42, "like_count": 0, "comment_count": 1, "share_count": 2,
             "cover_image_url": "https://test.tiktokcdn.com/cover", "share_url": "https://www.tiktok.com/@reviewer/video/185"}
    older = {**video, "id": "100", "create_time": int((now - timedelta(days=91)).timestamp())}
    mock_http.post(f"{API}/video/list/").mock(return_value=httpx.Response(200, json={
        "data": {"videos": [video, older], "has_more": False}, "error": {"code": "ok"},
    }))
    mock_http.get(f"{API}/user/info/").mock(return_value=httpx.Response(200, json={
        "data": {"user": {"open_id": "display", "display_name": "Reviewer"}}, "error": {"code": "ok"},
    }))
    run = asyncio.run(run_connect_ingestion(db, conn, first_only=True))
    assert run is not None and run.status == "completed"
    page = client.get(f"/api/accounts/{conn.id}/data/content", headers=auth_headers(owner))
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    assert [item["id"] for item in items] == ["185"]
    assert (items[0]["likes"], items[0]["views"], items[0]["reposts"]) == (0, 42, 2)
    assert items[0]["media_urls"][0].startswith("https://test.tiktokcdn.com/cover")
    assert "quotes" not in items[0]


