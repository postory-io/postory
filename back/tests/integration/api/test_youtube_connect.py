"""YouTube connect: open to every user, consent and the
channel's row, reconnect, refusals, token refresh, a dead grant, disconnect's revoke.

Real router, provider and DB; fake Redis (state); only Google's HTTP is stubbed
(respx: every unrouted call fails the test).
"""

from __future__ import annotations

import base64
import contextlib
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors import youtube as yt
from app.services.networks.registry import get_provider, network_available
from app.services.token_refresh_youtube import ensure_youtube_token_fresh
from tests.factories import (
    auth_headers,
    make_connection,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
)
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

BASE = "/api/accounts/youtube"
CHANNEL = "UCabcdefghijklmnopqrstuv"


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    monkeypatch.setattr(settings, "youtube_client_id", "yt-client")
    monkeypatch.setattr(settings, "youtube_client_secret", "yt-secret")
    monkeypatch.setattr(settings, "youtube_redirect_uri", "http://localhost:5550/accounts/youtube/callback")


def _id_token(sub: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"e30.{payload}.sig"


def _grant(sub="g-1", **overrides):
    return {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3599, "token_type": "Bearer",
            "scope": f"openid {yt.UPLOAD_SCOPE} {yt.READONLY_SCOPE}", "id_token": _id_token(sub), **overrides}


def _channel(**snippet):
    return {"items": [{
        "id": CHANNEL,
        "snippet": {"title": "Janet Studio", "customUrl": "@janetstudio",
                    "thumbnails": {"default": {"url": "https://yt3.ggpht.com/s88"},
                                   "high": {"url": "https://yt3.ggpht.com/s800"}}, **snippet},
        "statistics": {"subscriberCount": "1234", "hiddenSubscriberCount": False},
    }]}


def _owner(db):
    return make_user(db, is_admin=True)  # admins hold no account cap


def _callback(client, headers):
    url = client.get(f"{BASE}/auth-url", headers=headers).json()["auth_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    return client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": state})


# ─── open to every user ──────────────────────────────────────────────────────


def test_a_normal_user_sees_and_connects_youtube(client, db):
    """Public since Google verified the scopes; no preview network comes with it."""
    ordinary = make_user(db, plan="free")
    assert get_provider("youtube").release == "public"
    assert network_available(ordinary, "youtube")
    headers = auth_headers(ordinary)
    listed = [n["platform"] for n in client.get("/api/networks", headers=headers).json()["networks"]]
    assert "youtube" in listed
    assert {p for p in listed if get_provider(p).release == "preview"} == set()
    response = client.get(f"{BASE}/auth-url", headers=headers)
    assert response.status_code == 200 and "accounts.google.com" in response.json()["auth_url"]


# ─── connect ─────────────────────────────────────────────────────────────────


def test_consent_connects_the_channel_and_a_reconnect_updates_its_row(client, db, mock_http):
    user = _owner(db)
    headers = auth_headers(user)
    url = client.get(f"{BASE}/auth-url", headers=headers).json()["auth_url"]
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == [f"openid {yt.UPLOAD_SCOPE} {yt.READONLY_SCOPE}"]
    assert (query["access_type"], query["prompt"], query["client_id"]) == (["offline"], ["consent"], ["yt-client"])
    assert query["redirect_uri"] == ["http://localhost:5550/accounts/youtube/callback"]

    tokens = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    channels = mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json=_channel()))
    r = _callback(client, headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["platform"], body["platform_user_id"], body["platform_username"], body["platform_display_name"]) == (
        "youtube", CHANNEL, "janetstudio", "Janet Studio")
    assert "rt-1" not in r.text and "at-1" not in r.text
    assert channels.calls.last.request.url.params["mine"] == "true"
    assert channels.calls.last.request.headers["Authorization"] == "Bearer at-1"
    sent = parse_qs(tokens.calls.last.request.content.decode())
    assert (sent["client_secret"], sent["redirect_uri"]) == (
        ["yt-secret"], ["http://localhost:5550/accounts/youtube/callback"])
    row = db.query(SocialConnection).filter_by(user_id=user.id, platform="youtube").one()
    assert (row.platform_avatar_url, row.followers_count, row.refresh_token) == (
        "https://yt3.ggpht.com/s800", 1234, "rt-1")
    assert json.loads(row.platform_auth_meta) == {"consent": "g-1"}
    assert set(row.granted_scopes.split()) >= {yt.UPLOAD_SCOPE, yt.READONLY_SCOPE}

    # The same channel again: its row, new tokens, new name.
    tokens.mock(return_value=httpx.Response(200, json=_grant(access_token="at-2", refresh_token="rt-2")))
    channels.mock(return_value=httpx.Response(200, json=_channel(title="Janet Studio 2")))
    r = _callback(client, headers)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(row.id)
    db.expire_all()
    assert (row.refresh_token, row.access_token, row.platform_display_name) == ("rt-2", "at-2", "Janet Studio 2")
    assert db.query(SocialConnection).filter_by(user_id=user.id, platform="youtube").count() == 1


def _run_revokes(monkeypatch):
    """The durable revoke task runs at once (the test broker keeps it queued, never run)."""
    from app.tasks.connector_revoke import revoke_connection_task

    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: revoke_connection_task.apply(args=args))


def test_a_reconnect_through_another_google_account_revokes_the_old_grant(client, db, mock_http, monkeypatch):
    """(03): the replaced grant is revoked once no row of its consent is left; the same
    account (one grant per client) and a consent still held elsewhere revoke nothing."""
    from app.tasks.connector_revoke import revoke_connection_task

    _run_revokes(monkeypatch)
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    user = _owner(db)
    headers = auth_headers(user)
    revoke = mock_http.post(yt.REVOKE_URL).mock(return_value=httpx.Response(200))
    tokens = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json=_channel()))
    assert _callback(client, headers).status_code == 200
    row = db.query(SocialConnection).filter_by(user_id=user.id, platform="youtube").one()

    # (d) The same Google account again: one grant at Google, nothing revoked.
    tokens.mock(return_value=httpx.Response(200, json=_grant(refresh_token="rt-1b")))
    assert _callback(client, headers).status_code == 200
    assert revoke.call_count == 0

    # (c) Another Google account (brand-channel manager) takes the channel over.
    tokens.mock(return_value=httpx.Response(200, json=_grant(sub="g-2", access_token="at-2", refresh_token="rt-2")))
    r = _callback(client, headers)
    assert r.status_code == 200 and r.json()["id"] == str(row.id)
    db.expire_all()
    assert (row.refresh_token, json.loads(row.platform_auth_meta)["consent"]) == ("rt-2", "g-2")
    assert revoke.call_count == 1
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1b"]}

    # (e) Moved to account g-3, which another Postory user's row also holds (g-2's grant goes, as above);
    # then away from g-3: its grant still serves that row, so nothing is revoked.
    _row(db, make_user(db), "UCsibling", refresh="rt-3", consent="g-3")
    db.commit()
    tokens.mock(return_value=httpx.Response(200, json=_grant(sub="g-3", refresh_token="rt-3")))
    assert _callback(client, headers).status_code == 200
    tokens.mock(return_value=httpx.Response(200, json=_grant(sub="g-4", refresh_token="rt-4")))
    assert _callback(client, headers).status_code == 200
    assert revoke.call_count == 2 and parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-2"]}

    # Google failing the revoke: the task tries again, the connect already succeeded.
    revoke.mock(side_effect=[httpx.Response(503), httpx.Response(200)])
    tokens.mock(return_value=httpx.Response(200, json=_grant(sub="g-5", refresh_token="rt-5")))
    r = _callback(client, headers)
    assert r.status_code == 200 and revoke.call_count == 4
    assert [parse_qs(call.request.content.decode()) for call in list(revoke.calls)[2:]] == [{"token": ["rt-4"]}] * 2
    db.expire_all()
    assert (row.refresh_token, json.loads(row.platform_auth_meta)["consent"]) == ("rt-5", "g-5")

    # Queued sealed: the broker holds no plaintext token.
    queued = []
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: queued.append(args))
    tokens.mock(return_value=httpx.Response(200, json=_grant(sub="g-6", refresh_token="rt-6")))
    assert _callback(client, headers).status_code == 200
    assert len(queued) == 1 and "rt-5" not in str(queued)


def test_a_channel_with_no_handle_goes_by_its_title(client, db, mock_http):
    headers = auth_headers(_owner(db))
    mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json=_channel(customUrl=None)))
    r = _callback(client, headers)
    assert r.status_code == 200 and r.json()["platform_username"] == "Janet Studio"


def test_a_name_no_text_can_be_told_from_is_never_stored(client, db, mock_http):
    """So no chat, AI app, label or webhook can carry it."""
    user = _owner(db)
    mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    for title, handle, username, shown in (
        ("A", "@janetstudio", "janetstudio", "janetstudio"),
        ("🔥", "@janetstudio", "janetstudio", "janetstudio"),
        ("A", None, CHANNEL, CHANNEL),
        ("Janet Studio", "@___", "Janet Studio", "Janet Studio"),
        ("YouTube", "@janetstudio", "janetstudio", "janetstudio"),
        (" youtube", None, CHANNEL, CHANNEL),
    ):
        mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json=_channel(title=title, customUrl=handle)))
        assert _callback(client, auth_headers(user)).status_code == 200
        row = db.query(SocialConnection).filter_by(user_id=user.id, platform="youtube").one()
        assert (row.platform_username, row.platform_display_name) == (username, shown)
        db.delete(row)
        db.commit()


def _refuse_limit(*args, **kwargs):
    raise HTTPException(429, detail="limit")


def test_refusals_at_connect(client, db, mock_http, monkeypatch):
    _run_revokes(monkeypatch)
    events: list[dict] = []
    monkeypatch.setattr("app.services.oauth_attempts.analytics_capture", lambda **kw: events.append(kw))
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    headers = auth_headers(_owner(db))
    # The user unticked the upload scope: refused, the partial grant revoked (else Google
    # keeps it and merges it into the next consent).
    revoke = mock_http.post(yt.REVOKE_URL).mock(return_value=httpx.Response(200))
    tokens = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant(
        scope=f"openid {yt.READONLY_SCOPE}")))
    r = _callback(client, headers)
    assert r.status_code == 400 and r.json()["code"] == yt.PERMISSIONS_DECLINED
    assert r.json()["missing"] == [yt.UPLOAD_SCOPE]
    # The user's own refusal, as Meta's: never counted as a failed exchange.
    assert [e["properties"]["reason"] for e in events if e["event"] == "oauth_attempt_failed"] == ["refused"]
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1"]}
    # No refresh token in the grant: its access token is revoked; a failed revoke still refuses, and is retried.
    tokens.mock(return_value=httpx.Response(200, json=_grant(scope=f"openid {yt.UPLOAD_SCOPE}", refresh_token=None)))
    assert _callback(client, headers).json()["missing"] == [yt.READONLY_SCOPE]
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["at-1"]}
    revoke.mock(side_effect=[httpx.ConnectError("down"), httpx.Response(200)])
    assert _callback(client, headers).json()["code"] == yt.PERMISSIONS_DECLINED
    assert revoke.call_count == 4
    # Only openid granted (none of ours): still revoked (01).
    revoke.mock(side_effect=None, return_value=httpx.Response(200))
    tokens.mock(return_value=httpx.Response(200, json=_grant(scope="openid")))
    r = _callback(client, headers)
    assert r.status_code == 400 and r.json()["code"] == yt.PERMISSIONS_DECLINED
    assert r.json()["missing"] == [yt.UPLOAD_SCOPE, yt.READONLY_SCOPE]
    assert revoke.call_count == 5 and parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1"]}
    # Google answering the revoke 503 is asked again; 400 (already gone) is done.
    revoke.mock(side_effect=[httpx.Response(503), httpx.Response(400, json={"error": "invalid_token"})])
    assert _callback(client, headers).json()["code"] == yt.PERMISSIONS_DECLINED
    assert revoke.call_count == 7
    revoke.mock(side_effect=None, return_value=httpx.Response(200))

    # No channel on this Google account: refused, the fresh grant revoked, no row.
    tokens.mock(return_value=httpx.Response(200, json=_grant()))
    channels = mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json={
        "kind": "youtube#channelListResponse", "pageInfo": {"totalResults": 0}}))
    r = _callback(client, headers)
    assert r.status_code == 400
    assert (r.json()["code"], r.json()["detail"]) == (yt.SIGNUP_REQUIRED, "This Google account has no YouTube channel yet.")
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1"]}
    channels.mock(return_value=httpx.Response(401, json={"error": {"code": 401, "errors": [
        {"domain": "youtube.header", "reason": "youtubeSignupRequired"}]}}))
    assert _callback(client, headers).json()["code"] == yt.SIGNUP_REQUIRED
    assert db.query(SocialConnection).filter_by(platform="youtube").count() == 0

    # Google's own failure: retry, not "no channel".
    channels.mock(return_value=httpx.Response(500, json={}))
    r = _callback(client, headers)
    assert r.status_code == 502 and r.json()["code"] == yt.REQUEST_FAILED
    # No row keeps that grant either: revoked.
    assert revoke.call_count == 10 and parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1"]}

    # The plan's account limit, and YouTube failing a reconnect: the first leaves a grant no row
    # keeps (revoked), the second a live row of the same Google account (its grant is left alone).
    channels.mock(return_value=httpx.Response(200, json=_channel()))
    full = make_user(db, is_admin=True)
    monkeypatch.setattr("app.services.connectors.meta_connect.enforce_new_social_account_limit", _refuse_limit)
    assert _callback(client, auth_headers(full)).status_code == 429
    assert revoke.call_count == 11 and db.query(SocialConnection).filter_by(platform="youtube").count() == 0
    _row(db, full, "UCkept", expired=False)
    db.commit()
    channels.mock(return_value=httpx.Response(500, json={}))
    assert _callback(client, auth_headers(full)).status_code == 502
    assert revoke.call_count == 11

    tokens.mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    assert _callback(client, headers).json()["code"] == yt.EXCHANGE_FAILED

    stale = client.post(f"{BASE}/callback", headers=headers, json={"code": "c", "state": "nope"})
    assert stale.status_code == 400 and stale.json()["code"] == yt.STATE_INVALID


def test_no_client_configured_is_503(client, db, monkeypatch):
    monkeypatch.setattr(settings, "youtube_client_id", None)
    r = client.get(f"{BASE}/auth-url", headers=auth_headers(_owner(db)))
    assert r.status_code == 503 and r.json()["code"] == yt.NOT_CONFIGURED


# ─── tokens ──────────────────────────────────────────────────────────────────


def _row(db, user, channel=CHANNEL, *, refresh="rt-1", consent="g-1", expired=True):
    return make_connection(
        db, user, platform="youtube", platform_user_id=channel, platform_username="janetstudio",
        access_token=f"at-{channel}", refresh_token=refresh, granted_scopes=" ".join(yt.SCOPES),
        platform_auth_meta=json.dumps({"consent": consent}),
        token_expires_at=datetime.now(timezone.utc) + (timedelta(minutes=-1) if expired else timedelta(hours=1)),
    )


async def test_refresh_renews_and_a_dead_grant_marks_the_row(db, mock_http):
    user = make_user(db)
    row, other = _row(db, user), _row(db, user, "UCother", refresh="rt-other", consent="g-2")
    db.commit()
    token = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "fresh", "expires_in": 3599}))
    assert await ensure_youtube_token_fresh(row, db) is True
    assert (row.access_token, row.token_status) == ("fresh", "valid")
    sent = parse_qs(token.calls.last.request.content.decode())
    assert (sent["grant_type"], sent["client_id"], sent["refresh_token"]) == (["refresh_token"], ["yt-client"], ["rt-1"])
    assert await ensure_youtube_token_fresh(row, db) is True  # fresh now: no second call
    assert token.call_count == 1

    row.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    row.followers_count, row.platform_avatar_url = 1234, "https://yt3.ggpht.com/s800"
    published = make_scheduled_post(db, user, make_post(db, user), row, status="published",
                                    platform_post_id="dQw4w9WgXcQ", platform_post_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                                    platform_post_ids=["dQw4w9WgXcQ"], published_part_count=1,
                                    confirmed_settings={"youtube_state": {"video_id": "dQw4w9WgXcQ"}, "title": "t"})
    uploading = make_scheduled_post(db, user, make_post(db, user), row, status="publishing",
                                    confirmed_settings={"youtube_state": {"session_uri": "https://up/1"}})
    db.commit()
    token.mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    assert await ensure_youtube_token_fresh(row, db) is False
    db.expire_all()
    assert (row.token_status, other.token_status) == ("revoked", "valid")
    # Google ended the grant: its YouTube data goes at once; only what the reconnect prompt shows stays.
    assert (row.access_token, row.refresh_token, row.followers_count, row.platform_avatar_url) == (None,) * 4
    assert set(json.loads(row.platform_auth_meta)) == {"revoked_at", "videos_read_at"}
    assert (row.platform_user_id, row.platform_username) == (CHANNEL, "janetstudio")
    assert (published.status, published.published_part_count, published.platform_post_id,
            published.platform_post_url, published.platform_post_ids, published.confirmed_settings) == (
        "published", 1, None, None, [], {"title": "t"})
    # An upload in flight keeps its state: it is what stops a retry uploading twice.
    assert uploading.confirmed_settings == {"youtube_state": {"session_uri": "https://up/1"}}
    assert await ensure_youtube_token_fresh(row, db) is False  # dead: no call
    assert token.call_count == 2

    token.mock(return_value=httpx.Response(500, json={}))
    with pytest.raises(HTTPException) as unavailable:
        await ensure_youtube_token_fresh(other, db)
    assert unavailable.value.status_code == 503


def test_disconnect_revokes_the_grant_at_google(client, db, mock_http, monkeypatch, _sessions_table):  # noqa: F811
    user = _owner(db)
    row = _row(db, user, expired=False)
    db.commit()
    meter = make_publish_task(db, user, platform="youtube", connection=row, status="success",
                              platform_post_id="dQw4w9WgXcQ", platform_post_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                              confirmed_settings={"youtube_state": {"video_id": "dQw4w9WgXcQ", "phase": "complete"}})
    db.commit()
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    from app.tasks.connector_revoke import revoke_connection_task

    queued = []
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: queued.append(args))
    revoke = mock_http.post(yt.REVOKE_URL).mock(return_value=httpx.Response(200))
    r = client.delete(f"/api/accounts/{row.id}", headers=auth_headers(user))
    assert r.status_code in (200, 204), r.text
    assert db.query(SocialConnection).filter_by(platform="youtube").count() == 0
    # The video id, link and upload state go with it; the meter row stays.
    db.expire_all()
    assert (meter.social_connection_id, meter.status, meter.platform_post_id, meter.platform_post_url,
            meter.confirmed_settings) == (None, "success", None, None, None)
    # The revoke is queued sealed and goes out when the worker runs it.
    [[sealed]] = queued
    assert "rt-1" not in sealed and revoke.call_count == 0
    revoke_connection_task.apply(args=[sealed])
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-1"]}


def test_revoke_waits_for_the_last_row_of_a_consent(db, mock_http, monkeypatch):
    """Two Postory accounts on one channel's consent: the grant goes with the last one."""
    _row(db, make_user(db))
    db.commit()
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    revoke = mock_http.post(yt.REVOKE_URL).mock(return_value=httpx.Response(200))
    yt.revoke_if_last(json.dumps({"consent": "g-1"}), "rt-old", 5)
    assert revoke.call_count == 0
    yt.revoke_if_last(json.dumps({"consent": "g-9"}), "rt-9", 5)
    assert parse_qs(revoke.calls.last.request.content.decode()) == {"token": ["rt-9"]}


# ─── races and odd answers ─────────────────────────────────


def test_a_reconnect_committed_between_the_check_and_the_revoke_asks_for_a_reconnect(db, mock_http, monkeypatch):
    """The last row of g-9 is gone, then the same Google account reconnects while the
    revoke is in flight: the revoke ended its grant too, so the new row is marked
    revoked (a reconnect prompt), never left to fail silently at its next publish."""
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    user = make_user(db)
    late = {}

    def revoke_while_reconnecting(request):
        late["row"] = _row(db, user, refresh="rt-new", consent="g-9", expired=False)
        db.commit()
        return httpx.Response(200)

    mock_http.post(yt.REVOKE_URL).mock(side_effect=revoke_while_reconnecting)
    token = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    yt.revoke_if_last(json.dumps({"consent": "g-9"}), "rt-old", 5)
    assert parse_qs(token.calls.last.request.content.decode())["refresh_token"] == ["rt-new"]
    db.expire_all()
    row = late["row"]
    assert (row.token_status, row.refresh_token) == ("revoked", None)
    assert set(json.loads(row.platform_auth_meta)) == {"revoked_at", "videos_read_at"}


def test_a_late_row_whose_grant_survived_the_revoke_stays_live(db, mock_http, monkeypatch):
    monkeypatch.setattr("app.database.SessionLocal", lambda: contextlib.nullcontext(db))
    user = make_user(db)
    late = {}

    def revoke_then_reconnect(request):
        late["row"] = _row(db, user, refresh="rt-new", consent="g-9", expired=False)
        db.commit()
        return httpx.Response(200)

    mock_http.post(yt.REVOKE_URL).mock(side_effect=revoke_then_reconnect)
    mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "x", "expires_in": 3599}))
    yt.revoke_if_last(json.dumps({"consent": "g-9"}), "rt-old", 5)
    db.expire_all()
    assert (late["row"].token_status, late["row"].refresh_token) == ("valid", "rt-new")


async def test_a_dead_grant_leaves_a_sibling_reconnected_meanwhile_live(db, mock_http):
    """Two channels of one consent share a token; while Google answers invalid_grant
    for one, a reconnect gives the other a new token: that one stays live."""
    from sqlalchemy import update

    user = make_user(db)
    row, sibling = _row(db, user), _row(db, user, "UCsibling")
    db.commit()

    def dead_while_sibling_reconnects(request):
        db.execute(update(SocialConnection).where(SocialConnection.id == sibling.id)
                   .values(refresh_token="rt-2").execution_options(synchronize_session=False))
        return httpx.Response(400, json={"error": "invalid_grant"})

    mock_http.post(yt.TOKEN_URL).mock(side_effect=dead_while_sibling_reconnects)
    assert await ensure_youtube_token_fresh(row, db) is False
    db.expire_all()
    assert (row.token_status, sibling.token_status, sibling.refresh_token) == ("revoked", "valid", "rt-2")


async def test_a_non_string_error_in_googles_answer_is_no_answer(db, mock_http):
    row = _row(db, make_user(db))
    db.commit()
    mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": {"code": 400}}))
    with pytest.raises(HTTPException) as unavailable:
        await ensure_youtube_token_fresh(row, db)
    assert unavailable.value.status_code == 503
    assert await yt.GOOGLE.probe_grant(row, db) is None
    db.expire_all()
    assert (row.token_status, row.refresh_token) == ("valid", "rt-1")


def test_a_disconnect_keeps_the_drafts_youtube_title_for_a_reconnect(client, db, mock_http, monkeypatch,
                                                                     _sessions_table):  # noqa: F811
    """The draft keeps what the user wrote for the channel (title, tags, description);
    the next connect of a YouTube channel takes it back. Another network's entry goes."""
    from app.models.post import Post
    from app.tasks.connector_revoke import revoke_connection_task

    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: None)
    user = _owner(db)
    headers = auth_headers(user)
    row = _row(db, user, expired=False)
    x_row = make_connection(db, user, platform="x")
    db.commit()
    authored = {"title": "My video", "tags": ["walks"], "privacy_status": "public",
                "parts_override": ["My description"]}
    draft = make_post(db, user, status="draft", per_connection_settings={
        str(row.id): {**authored, "target": True}, str(x_row.id): {"content_override": "x text"}})
    db.commit()

    assert client.delete(f"/api/accounts/{row.id}", headers=headers).status_code in (200, 204)
    assert client.delete(f"/api/accounts/{x_row.id}", headers=headers).status_code in (200, 204)
    db.expire_all()
    assert db.get(Post, draft.id).per_connection_settings == {str(row.id): {**authored, "kept_from": "youtube"}}

    mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(200, json=_grant()))
    mock_http.get(yt.CHANNELS_URL).mock(return_value=httpx.Response(200, json=_channel()))
    r = _callback(client, headers)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(Post, draft.id).per_connection_settings == {r.json()["id"]: authored}


def test_a_save_after_a_disconnect_keeps_the_drafts_youtube_text(client, db, monkeypatch,
                                                                 _sessions_table):  # noqa: F811
    """A draft for X plus YouTube. After YouTube's Disconnect, a save of the shared text
    (the composer sends X's version) and a retarget to X keep the YouTube entry for a
    reconnect; it is no account the draft is for (1 and 5)."""
    from app.models.post import Post
    from app.services.post_variants import draft_target_ids
    from app.tasks.connector_revoke import revoke_connection_task

    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: None)
    user = _owner(db)
    headers = auth_headers(user)
    row = _row(db, user, expired=False)
    x_row = make_connection(db, user, platform="x")
    db.commit()
    authored = {"title": "My video", "tags": ["walks"], "parts_override": ["My description"]}
    draft = make_post(db, user, status="draft", content="Shared", social_connection_id=x_row.id,
                      per_connection_settings={str(row.id): {**authored, "target": True}})
    db.commit()
    assert client.delete(f"/api/accounts/{row.id}", headers=headers).status_code in (200, 204)
    kept = {**authored, "kept_from": "youtube"}

    for body in ({"content": "Shared, edited", "connection_content_overrides": {str(x_row.id): "X's own"}},
                 {"target_connection_ids": [str(x_row.id)]}):
        r = client.put(f"/api/posts/{draft.id}", headers=headers, json=body)
        assert r.status_code == 200, r.text
        db.expire_all()
        post = db.get(Post, draft.id)
        assert post.per_connection_settings[str(row.id)] == kept, body
        assert draft_target_ids(post) == [str(x_row.id)]
