"""Login Kit and its preview gate, Display API covers and per-destination media limits."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest

from app.api.deps import get_current_active_user
from app.api.routes.connectors_tiktok import router
from app.config import settings
from app.services import oauth_state
from app.services.connectors import tiktok
from app.services.networks.registry import PROVIDERS, describe, network_available
from app.services.publish_media_networks import collect_tiktok_post_issues, file_limit_issues
from app.services.x_data import pages_tiktok, threads_media
from app.services.x_data.platform_metrics import shape_item


def test_authentication_gate_and_user_bound_state(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=uuid4(), is_admin=False, is_app_reviewer=False)
    app.dependency_overrides[get_current_active_user] = lambda: user
    monkeypatch.setattr(PROVIDERS["tiktok"], "release", "preview")  # the gate, should TikTok ever close again
    storage = {}
    state_store = SimpleNamespace(set=lambda k, v, **kwargs: storage.update({k: v}), getdel=lambda k: storage.pop(k, None))
    monkeypatch.setattr(oauth_state, "_redis", lambda: state_store)
    monkeypatch.setattr(tiktok.oauth_attempts, "capture_started", lambda *a, **kw: None)
    monkeypatch.setattr(settings, "tiktok_sandbox_client_key", "test-key")
    monkeypatch.setattr(settings, "tiktok_sandbox_client_secret", "test-secret")
    monkeypatch.setattr(settings, "tiktok_use_sandbox", True)
    with TestClient(app) as client:
        assert client.get("/tiktok/auth-url").status_code == 403
        assert client.post("/tiktok/callback", json={"state": "bad", "code": "bad"}).status_code == 403
        assert client.get(f"/tiktok/{uuid4()}/creator").status_code == 403
        monkeypatch.setattr(PROVIDERS["tiktok"], "release", "public")  # open to every user since 2026-12-22
        response = client.get("/tiktok/auth-url")
        assert response.status_code == 200
        query = parse_qs(urlsplit(response.json()["auth_url"]).query)
        assert query["client_key"] == ["test-key"]
        assert set(query["scope"][0].split(",")) == set(tiktok.SCOPES)
        state = query["state"][0]
        assert oauth_state.consume_state("tiktok:state:", user.id, state)["sandbox"] is True
        with pytest.raises(HTTPException):
            oauth_state.consume_state("tiktok:state:", user.id, state)
        with pytest.raises(HTTPException):
            oauth_state.consume_state("tiktok:state:", uuid4(), client.get("/tiktok/auth-url").json()["state"])


@pytest.mark.asyncio
async def test_partial_scope_and_video_counts():
    assert tiktok.profile_fields(["user.info.basic"]) == "open_id,display_name,avatar_url"
    calls = []
    def response(request):
        calls.append(request)
        return httpx.Response(200, json={"data": {"videos": [{"id": "9", "create_time": 10,
            "cover_image_url": "https://test.tiktokcdn.com/v", "view_count": 0, "like_count": 1,
            "share_count": 2, "comment_count": 0}], "has_more": False}, "error": {"code": "ok"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(pages_tiktok.FetchStop):
            await pages_tiktok.fetch_page(client, {"token": "opaque", "scopes": []}, "posts", None)
        page = await pages_tiktok.fetch_page(client, {"token": "opaque", "scopes": ["video.list"]}, "posts", None)
    assert len(calls) == 1
    row = page.items[0]
    assert (row["views"], row["likes"], row["replies"], row["reposts"]) == (0, 1, 0, 2)
    assert "quotes" not in shape_item({**row, "quotes": 0}, "tiktok", None)
    url = row["media_urls"][0]
    assert not threads_media.is_expired(url, margin=timedelta(days=1))
    assert threads_media.is_expired(url, now=datetime.now(timezone.utc) + timedelta(hours=6))


def test_cover_renewal_batches_only_the_selected_owner_video_ids(monkeypatch):
    ids = []
    client = httpx.Client(transport=httpx.MockTransport(lambda req: _cover_response(req, ids)))
    monkeypatch.setattr(pages_tiktok.httpx, "Client", lambda **kwargs: client)
    rows = [SimpleNamespace(platform_post_id=str(n), media_urls=[]) for n in range(21)]
    db = MagicMock()
    assert pages_tiktok.refresh_covers(db, SimpleNamespace(access_token="owner", granted_scopes="video.list"), rows) == 21
    assert list(map(len, ids)) == [20, 1]
    assert all(r.media_urls and not threads_media.is_expired(r.media_urls[0]) for r in rows)


def _cover_response(req, ids):
    import json
    assert req.headers["Authorization"] == "Bearer owner"
    batch = json.loads(req.content)["filters"]["video_ids"]
    ids.append(batch)
    return httpx.Response(200, json={"error": {"code": "ok"}, "data": {"videos": [
        {"id": i, "cover_image_url": "https://test.tiktokcdn.com/" + i} for i in batch]}})


def _account():
    return SimpleNamespace(id=uuid4(), platform="tiktok", granted_scopes="video.upload video.publish")


def test_effective_tiktok_media_rules_on_multiple_destinations():
    desc = describe("tiktok")
    assert network_available(None, "tiktok")
    assert desc["media"]["max_video_bytes"] == 4 * 1024**3
    assert desc["media"]["max_image_bytes"] == 8 * 1024**2
    c = _account()
    p = SimpleNamespace(per_connection_settings={str(c.id): {"privacy_level": "SELF_ONLY"}})
    image = SimpleNamespace(media_type="image", mime_type="image/webp", file_size=10)
    video = SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=600 * 1024**2)
    assert not collect_tiktok_post_issues(p, c, [[image]])
    assert not collect_tiktok_post_issues(p, c, [[video]])
    assert not collect_tiktok_post_issues(p, c, [[image] * 35])
    assert collect_tiktok_post_issues(p, c, [[image] * 36])
    assert collect_tiktok_post_issues(p, c, [[video, image]])
    assert collect_tiktok_post_issues(p, c, [[]])
    p.per_connection_settings[str(c.id)] = {"post_type": "video"}
    assert collect_tiktok_post_issues(p, c, [[image]])[0].code == "post_type_media"
    assert not file_limit_issues("tiktok", [video], "media")
    assert file_limit_issues("x", [video], "media")[0].fields["platform"] == "x"
    image.file_size = 6 * 1024**2
    assert file_limit_issues("x", [image], "media")[0].fields["max_bytes"] == 5 * 1024**2
    image.mime_type = "image/gif"
    assert not file_limit_issues("x", [image], "media")


def _video(**facts):
    return SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=10, **facts)


@pytest.mark.parametrize("facts,codes", [
    ({"frame_rate": 30.0, "width": 1080, "height": 1920}, []),
    ({}, []),
    ({"frame_rate": None, "width": None, "height": None}, []),
    ({"frame_rate": 59.94, "width": 360, "height": 4096}, []),
    ({"frame_rate": 22.6, "width": 1080, "height": 1920}, []),
    ({"frame_rate": 15.0, "width": 1080, "height": 1920}, ["video_frame_rate"]),
    ({"frame_rate": 22.4}, ["video_frame_rate"]),
    ({"frame_rate": 120.0}, ["video_frame_rate"]),
    ({"frame_rate": 30.0, "width": 320, "height": 568}, ["video_dimensions"]),
    ({"width": 1080, "height": 4097}, ["video_dimensions"]),
    ({"frame_rate": 15.0, "width": 5000}, ["video_frame_rate", "video_dimensions"]),
])
def test_tiktok_video_spec_is_judged_before_scheduling(facts, codes):
    """TikTok refuses a frame rate outside 23-60 or a side outside 360-4096 px only at
    publish (frame_rate_check_failed): the collector names it first; an unknown fact passes."""
    c = _account()
    p = SimpleNamespace(per_connection_settings={str(c.id): {"privacy_level": "SELF_ONLY"}})
    issues = collect_tiktok_post_issues(p, c, [[_video(**facts)]])
    assert [issue.code for issue in issues] == codes
    assert all(issue.fields["platform"] == "tiktok" and issue.message.startswith("TikTok needs videos")
               for issue in issues)


def test_tiktok_video_spec_reaches_the_draft_media_rules():
    from app.services.posts.media_url_rules import _issues_for

    assert [i.code for i in _issues_for("tiktok", [_video(frame_rate=15.0)], "")] == ["video_frame_rate"]
    assert not _issues_for("tiktok", [_video(frame_rate=30.0, width=1080, height=1920)], "")


@pytest.mark.asyncio
@pytest.mark.parametrize("facts, kind", [({"duration": 0}, "CAROUSEL"), ({"duration": 8}, "VIDEO"), ({}, "VIDEO")])
async def test_a_photo_post_is_no_video_in_the_archive(facts, kind):
    def handler(request):
        assert "duration" in request.url.params["fields"].split(",")
        return httpx.Response(200, json={"error": {"code": "ok"}, "data": {"videos": [{
            "id": "1", "create_time": 1, "view_count": 12, "like_count": 0, "comment_count": 0,
            "share_count": 0, **facts}], "cursor": 0, "has_more": False}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        page = await pages_tiktok.fetch_page(client, {"token": "t", "scopes": ["video.list"]}, "posts", None)
    assert page.items[0]["media_type"] == kind


@pytest.mark.asyncio
async def test_a_video_without_counts_is_seen_but_writes_no_invented_counts():
    """TikTok can omit a count: the page still lands, that video keeps its archived counts."""
    full = {"id": "1", "create_time": 10, "view_count": 5, "like_count": 1, "share_count": 0, "comment_count": 2}
    partial = {"id": "2", "create_time": 11, "view_count": 7}
    def response(request):
        return httpx.Response(200, json={"data": {"videos": [full, partial], "has_more": False},
                                         "error": {"code": "ok"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        page = await pages_tiktok.fetch_page(client, {"token": "t", "scopes": ["video.list"]}, "posts", None)
    assert [item["id"] for item in page.items] == ["1"]
    assert page.ids == {"1", "2"}
