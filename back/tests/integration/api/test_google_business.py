"""Google Business Profile: connect and pick, token refresh,
local posts, delete, revoke and preflight.

Real router, provider and DB; fake Redis (state, pick grant, send journal);
only Google's HTTP is stubbed (respx: every unrouted call fails the test).
"""

from __future__ import annotations

import base64
import contextlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors import google_business as gbp
from app.services.networks import deletion
from app.services.networks.base import PartRequest
from app.services.networks.registry import get_provider
from app.services.publish_media_gbp import collect_google_business_media_issues
from app.services.token_refresh_google_business import ensure_google_business_token_fresh
from tests.factories import (auth_headers, make_connection, make_post, make_post_media,
                             make_scheduled_post, make_user)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

BASE = "/api/accounts/google_business"
ACCOUNT = "accounts/900"
PROVIDER = get_provider("google_business")


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    monkeypatch.setattr(settings, "google_business_client_id", "gbp-client")
    monkeypatch.setattr(settings, "google_business_client_secret", "gbp-secret")
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://signed.example/{key}")


def _id_token(sub: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"e30.{payload}.sig"


def _grant(sub="g-1", **overrides):
    return {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3599, "token_type": "Bearer",
            "scope": f"openid {gbp.SCOPE}", "id_token": _id_token(sub), **overrides}


def _location(n: int) -> dict:
    return {"name": f"locations/{n}", "title": f"Cafe {n}",
            "storefrontAddress": {"addressLines": [f"{n} Main St"], "locality": "Kyiv"},
            "metadata": {"mapsUri": f"https://maps.google.com/?cid={n}", "placeId": f"place{n}"}}


def _stub_listing(mock_http, locations: list[dict]):
    mock_http.get(gbp.ACCOUNTS_URL).mock(return_value=httpx.Response(200, json={
        "accounts": [{"name": ACCOUNT, "accountName": "Cafe group"}]}))
    return mock_http.get(f"{gbp.INFO_API}/{ACCOUNT}/locations").mock(
        return_value=httpx.Response(200, json={"locations": locations}))


def _reviewer(db):
    user = make_user(db, is_admin=True)  # admins hold no account cap
    user.is_app_reviewer = True
    db.commit()
    return user


def _callback(client, headers):
    url = client.get(f"{BASE}/auth-url", headers=headers).json()["auth_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    return client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": state})


# ─── connect ─────────────────────────────────────────────────────────────────


def test_consent_pick_and_reconnect(client, db, mock_http):
    user = _reviewer(db)
    headers = auth_headers(user)
    url = client.get(f"{BASE}/auth-url", headers=headers).json()["auth_url"]
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == [f"openid {gbp.SCOPE}"]
    assert (query["access_type"], query["prompt"], query["client_id"]) == (["offline"], ["consent"], ["gbp-client"])

    tokens = mock_http.post(gbp.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    locations = _stub_listing(mock_http, [_location(1), _location(2)])
    r = _callback(client, headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "select" and body["grant_id"]
    assert [(c["id"], c["address"], c["already_connected"]) for c in body["candidates"]] == [
        ("locations/1", "1 Main St, Kyiv", False), ("locations/2", "2 Main St, Kyiv", False)]
    assert "rt-1" not in r.text
    assert locations.calls.last.request.url.params["readMask"] == gbp.LOCATION_READ_MASK
    assert parse_qs(tokens.calls.last.request.content.decode())["client_secret"] == ["gbp-secret"]

    bad = client.post(f"{BASE}/select", headers=headers, json={"grant_id": body["grant_id"], "ids": ["locations/7"]})
    assert bad.status_code == 400 and bad.json()["code"] == gbp.CANDIDATE_UNKNOWN
    picked = client.post(f"{BASE}/select", headers=headers,
                         json={"grant_id": body["grant_id"], "ids": ["locations/1", "locations/2"]})
    assert picked.status_code == 200, picked.text
    assert len(picked.json()["connections"]) == 2
    rows = db.query(SocialConnection).filter_by(user_id=user.id, platform="google_business").all()
    assert sorted(r.platform_user_id for r in rows) == ["locations/1", "locations/2"]
    meta = json.loads(rows[0].platform_auth_meta)
    assert (meta["consent"], meta["account"], meta["account_name"]) == ("g-1", ACCOUNT, "Cafe group")
    assert gbp.location_path(rows[0]) == f"{ACCOUNT}/{rows[0].platform_user_id}"
    again = client.post(f"{BASE}/select", headers=headers, json={"grant_id": body["grant_id"], "ids": ["locations/1"]})
    assert again.status_code == 400  # the grant is spent

    # One location now: it connects at once and updates its row.
    first = next(r for r in rows if r.platform_user_id == "locations/1")
    tokens.mock(return_value=httpx.Response(200, json=_grant(access_token="at-2", refresh_token="rt-2")))
    locations.mock(return_value=httpx.Response(200, json={"locations": [_location(1)]}))
    r = _callback(client, headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "connected"
    assert [c["id"] for c in r.json()["connections"]] == [str(first.id)]
    db.expire_all()
    assert first.refresh_token == "rt-2"


def test_refusals_at_connect(client, db, mock_http, monkeypatch):
    from app.tasks.connector_revoke import revoke_connection_task

    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: revoke_connection_task.apply(args=args))
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    ordinary = make_user(db, plan="free")
    gated = client.get(f"{BASE}/auth-url", headers=auth_headers(ordinary))
    assert gated.status_code == 403 and gated.json()["code"] == "network_not_available"

    headers = auth_headers(_reviewer(db))
    # None of our scopes granted: refused, and the grant revoked all the same.
    revoke = mock_http.post(gbp.REVOKE_URL).mock(return_value=httpx.Response(200))
    tokens = mock_http.post(gbp.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant(scope="openid")))
    r = _callback(client, headers)
    assert r.status_code == 400 and r.json()["code"] == gbp.PERMISSIONS_DECLINED
    assert revoke.call_count == 1

    # Google has not opened the API to the project yet: quota 0.
    tokens.mock(return_value=httpx.Response(200, json=_grant()))
    mock_http.get(gbp.ACCOUNTS_URL).mock(return_value=httpx.Response(429, json={"error": {
        "status": "RESOURCE_EXHAUSTED", "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                                                     "reason": "RATE_LIMIT_EXCEEDED"}]}}))
    r = _callback(client, headers)
    assert r.json()["code"] == gbp.API_UNAVAILABLE

    # No location: an empty pick, no grant.
    _stub_listing(mock_http, [])
    r = _callback(client, headers)
    assert r.status_code == 200 and r.json() == {"status": "select", "grant_id": None, "candidates": []}

    state_reused = client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": "nope"})
    assert state_reused.status_code == 400 and state_reused.json()["code"] == gbp.STATE_INVALID


# ─── tokens ──────────────────────────────────────────────────────────────────


def _row(db, user, location: str, *, refresh="rt-1", consent="g-1", expired=True):
    return make_connection(
        db, user, platform="google_business", platform_user_id=location, platform_username=location,
        access_token=f"at-{location}", refresh_token=refresh, granted_scopes=gbp.SCOPE,
        platform_auth_meta=json.dumps({"consent": consent, "account": ACCOUNT}),
        token_expires_at=datetime.now(timezone.utc) + (timedelta(minutes=-1) if expired else timedelta(hours=1)),
    )


async def test_refresh_renews_and_a_dead_grant_marks_its_rows(db, mock_http):
    user = make_user(db)
    one, two = _row(db, user, "locations/1"), _row(db, user, "locations/2")
    other = _row(db, user, "locations/3", refresh="rt-other")
    db.commit()
    token = mock_http.post(gbp.TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "fresh", "expires_in": 3599}))
    assert await ensure_google_business_token_fresh(one, db) is True
    assert one.access_token == "fresh" and one.token_status == "valid"
    assert parse_qs(token.calls.last.request.content.decode())["grant_type"] == ["refresh_token"]

    token.mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    assert await ensure_google_business_token_fresh(two, db) is False
    db.expire_all()
    assert (one.token_status, two.token_status, other.token_status) == ("revoked", "revoked", "valid")

    token.mock(return_value=httpx.Response(500, json={}))
    with pytest.raises(HTTPException) as unavailable:
        await ensure_google_business_token_fresh(other, db)
    assert unavailable.value.status_code == 503


def test_disconnect_revokes_only_the_last_row_of_a_google_account(db, mock_http, monkeypatch):
    user = make_user(db)
    _row(db, user, "locations/1")
    db.commit()
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    revoke = mock_http.post(gbp.REVOKE_URL).mock(return_value=httpx.Response(200))
    meta = json.dumps({"consent": "g-1"})
    gbp.revoke_if_last(meta, "rt-2", 5)  # locations/1 is still connected
    assert revoke.call_count == 0
    gbp.revoke_if_last(json.dumps({"consent": "g-2"}), "rt-9", 5)
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-9"]}


# ─── local posts ─────────────────────────────────────────────────────────────


@pytest.fixture()
def location(db):
    user = make_user(db, is_admin=True)
    conn = _row(db, user, "locations/1", expired=False)
    db.commit()
    return user, conn


def _part(user, conn, post=None, **network_settings):
    return PartRequest(user_id=user.id, connection_id=conn.id, text="Fresh bread today", post_id=post.id if post else None,
                       media_ids=None, reply_to=None, is_first=True, settings={"network_settings": network_settings})


async def test_an_update_with_photo_and_button(db, location, mock_http):
    user, conn = location
    post = make_post(db, user)
    make_post_media(db, post, media_type="image", r2_key="p1", mime_type="image/jpeg")
    db.commit()
    create = mock_http.post(f"{gbp.POSTS_API}/{ACCOUNT}/locations/1/localPosts").mock(return_value=httpx.Response(
        200, json={"name": f"{ACCOUNT}/locations/1/localPosts/55", "searchUrl": "https://local.google.com/p/55"}))

    result = await PROVIDER.publish_part(db, _part(user, conn, post, call_to_action="ORDER",
                                                   call_to_action_url="https://cafe.example/order"))

    assert result == {"post_id": f"{ACCOUNT}/locations/1/localPosts/55", "permalink": "https://local.google.com/p/55"}
    assert json.loads(create.calls.last.request.content) == {
        "summary": "Fresh bread today", "topicType": "STANDARD",
        "media": [{"mediaFormat": "PHOTO", "sourceUrl": "https://signed.example/p1"}],
        "callToAction": {"actionType": "ORDER", "url": "https://cafe.example/order"},
    }
    assert create.calls.last.request.headers["Authorization"] == "Bearer at-locations/1"


def test_event_offer_and_call_bodies():
    event = PROVIDER.validate_settings({"post_type": "event", "event_title": "Tasting", "event_start": "2026-12-01T18:00",
                                        "event_end": "2026-12-01T21:30", "call_to_action": "CALL"})
    body = gbp.local_post_body("Join us", event, None)
    assert body["topicType"] == "EVENT" and body["callToAction"] == {"actionType": "CALL"}
    assert body["event"]["schedule"]["endTime"] == {"hours": 21, "minutes": 30, "seconds": 0, "nanos": 0}
    offer = PROVIDER.validate_settings({"post_type": "offer", "event_title": "20% off", "event_start": "2026-12-01T00:00",
                                        "event_end": "2026-12-07T23:59", "offer_coupon_code": "BREAD20",
                                        "call_to_action": "BOOK", "call_to_action_url": "https://x.example"})
    body = gbp.local_post_body("Deal", offer, None)
    assert body["offer"] == {"couponCode": "BREAD20"} and "callToAction" not in body
    assert gbp.settings_problem(PROVIDER.validate_settings({"post_type": "event"})) == "event_title_required"
    assert gbp.settings_problem(PROVIDER.validate_settings({
        "post_type": "event", "event_title": "T", "event_start": "2026-12-02T10:00", "event_end": "2026-12-01T10:00",
    })) == "event_end_before_start"
    assert gbp.settings_problem(PROVIDER.validate_settings({"call_to_action": "SHOP"})) == "call_to_action_url_required"
    assert gbp.settings_problem(PROVIDER.validate_settings({
        "post_type": "event", "event_title": "T", "event_start": "2026-12-01T10:00", "event_end": "2026-12-01T12:00",
        "call_to_action": "BOOK",
    })) == "call_to_action_url_required"  # an event's link button needs its link too
    assert gbp.settings_problem(PROVIDER.validate_settings({
        "post_type": "offer", "event_title": "T", "event_start": "2026-12-01T10:00", "event_end": "2026-12-01T12:00",
        "call_to_action": "BOOK",
    })) is None  # an offer ignores the button


async def test_a_lost_answer_is_looked_up_never_sent_twice(db, location, mock_http, fake_redis):  # noqa: F811
    user, conn = location
    post = make_post(db, user)
    make_scheduled_post(db, user, post, conn, status="publishing")
    db.commit()
    path = f"{gbp.POSTS_API}/{ACCOUNT}/locations/1/localPosts"
    create = mock_http.post(path).mock(side_effect=httpx.ReadTimeout("lost"))
    with pytest.raises(httpx.ReadTimeout):
        await PROVIDER.publish_part(db, _part(user, conn, post))
    assert [k for k in fake_redis.keys(f"{gbp.JOURNAL_PREFIX}*")]

    listing = mock_http.get(path).mock(return_value=httpx.Response(500))
    with pytest.raises(HTTPException) as unknown:
        await PROVIDER.publish_part(db, _part(user, conn, post))
    assert unknown.value.status_code == 502

    made = {"name": f"{ACCOUNT}/locations/1/localPosts/9", "summary": "Fresh bread today",
            "createTime": datetime.now(timezone.utc).isoformat(), "searchUrl": "https://local.google.com/p/9"}
    listing.mock(return_value=httpx.Response(200, json={"localPosts": [made]}))
    result = await PROVIDER.publish_part(db, _part(user, conn, post))
    assert result["post_id"] == made["name"] and create.call_count == 1
    assert (await PROVIDER.publish_part(db, _part(user, conn, post)))["post_id"] == made["name"]
    assert create.call_count == 1 and listing.call_count == 2


async def test_refusals_at_publish(db, location, mock_http):
    user, conn = location
    path = f"{gbp.POSTS_API}/{ACCOUNT}/locations/1/localPosts"
    create = mock_http.post(path).mock(return_value=httpx.Response(401, json={"error": {"status": "UNAUTHENTICATED"}}))
    with pytest.raises(HTTPException) as auth:
        await PROVIDER.publish_part(db, _part(user, conn))
    assert auth.value.status_code == 401
    db.expire_all()
    assert conn.token_status == "expired"

    conn.token_status = "valid"
    db.commit()
    create.mock(return_value=httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT"}}))
    with pytest.raises(HTTPException) as declined:
        await PROVIDER.publish_part(db, _part(user, conn))
    assert declined.value.status_code == 422
    with pytest.raises(HTTPException) as unsettled:
        await PROVIDER.publish_part(db, _part(user, conn, post_type="event"))
    assert unsettled.value.status_code == 400 and create.call_count == 2


async def test_delete(db, location, mock_http):
    user, conn = location
    name = f"{ACCOUNT}/locations/1/localPosts/"
    mock_http.delete(f"{gbp.POSTS_API}/{name}1").mock(return_value=httpx.Response(200, json={}))
    mock_http.delete(f"{gbp.POSTS_API}/{name}2").mock(return_value=httpx.Response(404, json={}))
    mock_http.delete(f"{gbp.POSTS_API}/{name}3").mock(return_value=httpx.Response(403, json={}))
    assert PROVIDER.capability_state(conn, "delete") == "available"
    assert await PROVIDER.delete_post(db, conn, f"{name}1") == deletion.DELETED
    assert await PROVIDER.delete_post(db, conn, f"{name}2") == deletion.ALREADY_GONE
    with pytest.raises(deletion.DeleteFailed) as forbidden:
        await PROVIDER.delete_post(db, conn, f"{name}3")
    assert forbidden.value.code == deletion.FORBIDDEN


# ─── preflight ───────────────────────────────────────────────────────────────


def _media(**fields):
    return SimpleNamespace(**{"media_type": "image", "mime_type": "image/jpeg", "file_size": 50_000,
                              "width": 800, "height": 600, **fields})


def test_preflight_names_what_google_refuses():
    codes = lambda items: [i.code for i in collect_google_business_media_issues(items)]  # noqa: E731
    assert codes([_media()]) == []
    assert codes([_media(), _media()]) == ["unsupported_media_set"]
    assert codes([_media(media_type="video", mime_type="video/mp4")]) == ["unsupported_media_set"]
    assert codes([_media(mime_type="image/webp")]) == ["unsupported_image_type"]
    assert codes([_media(file_size=9_000)]) == ["image_too_small"]
    assert codes([_media(width=200)]) == ["image_too_small"]
    assert codes([_media(file_size=0, width=None, height=None)]) == []  # unknown is not small
