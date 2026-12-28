"""Meta connect: Instagram by Instagram Login or through a
Facebook Page, and Facebook Pages — auth URL, the shared callback, the pick grant.

Real router, real DB, fake Redis; only Meta's HTTP is stubbed (respx). The
state is consumed before any code is spent, so a refused state never reaches
the token exchange.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors import meta_connect, meta_oauth
from app.services.oauth_state import issue_state
from tests.factories import auth_headers, make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

IG_URL = "/api/accounts/instagram/auth-url"
FB_URL = "/api/accounts/facebook/auth-url"
CALLBACK = "/api/accounts/meta/callback"
SELECT = "/api/accounts/meta/select"
FB_PATH = "/v25.0"


@pytest.fixture(autouse=True)
def _meta_apps(monkeypatch, fake_redis):  # noqa: F811
    monkeypatch.setattr(settings, "meta_app_id", "fb-app")
    monkeypatch.setattr(settings, "meta_app_secret", "fb-secret")
    monkeypatch.setattr(settings, "instagram_app_id", "ig-app")
    monkeypatch.setattr(settings, "instagram_app_secret", "ig-secret")
    monkeypatch.setattr(settings, "meta_login_config_id", None)
    monkeypatch.setattr(settings, "instagram_config_id", None)


def _fb(router, path: str, json=None, *, status: int = 200, side_effect=None):
    route = router.route(method="GET", host="graph.facebook.com", path=f"{FB_PATH}{path}")
    if side_effect is not None:
        return route.mock(side_effect=side_effect)
    return route.mock(return_value=httpx.Response(status, json=json))


def _page(pid, name, *, token="page-tok", ig=None, username=None):
    row = {"id": pid, "name": name, "picture": {"data": {"url": f"https://img/{pid}.jpg"}}}
    if token:
        row["access_token"] = f"{token}-{pid}"
    if username:
        row["username"] = username
    if ig:
        row["instagram_business_account"] = ig
    return row


def mock_facebook(router, *, network="facebook", pages=(), declined=(), businesses=None):
    """Facebook Login's legs; returns the code-for-token route (its calls prove a code was spent)."""

    def token(request):
        if request.url.params.get("grant_type") == "fb_exchange_token":
            return httpx.Response(200, json={"access_token": "user-long", "expires_in": 5183000})
        return httpx.Response(200, json={"access_token": "user-short"})

    exchange = _fb(router, "/oauth/access_token", side_effect=token)
    required = meta_oauth.FACEBOOK_PAGE_SCOPES if network == "facebook" else meta_oauth.INSTAGRAM_FACEBOOK_SCOPES
    rows = [{"permission": p, "status": "declined" if p in declined else "granted"} for p in required]
    _fb(router, "/me/permissions", {"data": rows})
    _fb(router, "/me", {"id": "fb-person-1"})
    _fb(router, "/me/accounts", {"data": list(pages)})
    _fb(router, "/me/businesses", {"data": [{"id": b} for b in (businesses or {})]})
    for bid, edges in (businesses or {}).items():
        for edge in ("owned_pages", "client_pages"):
            _fb(router, f"/{bid}/{edge}", {"data": edges.get(edge, [])})
    return exchange


def mock_instagram_login(router, *, permissions=meta_oauth.INSTAGRAM_LOGIN_SCOPES, account_type="BUSINESS"):
    exchange = router.route(method="POST", host="api.instagram.com", path="/oauth/access_token").mock(
        return_value=httpx.Response(
            200, json={"access_token": "ig-short", "user_id": 17841400000000001, "permissions": list(permissions)}
        )
    )
    router.route(method="GET", host="graph.instagram.com", path="/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "ig-long", "expires_in": 5184000})
    )
    router.route(method="GET", host="graph.instagram.com", path="/v25.0/me").mock(
        return_value=httpx.Response(200, json={
            "id": "ig-scoped-9", "user_id": "17841400000000001", "username": "reveriestudio",
            "name": "Reverie Studio", "profile_picture_url": "https://img/ig.jpg",
            "account_type": account_type, "followers_count": 6100,
        })
    )
    return exchange


def _state(client, user, *, network="instagram", variant="instagram_login") -> str:
    url = IG_URL if network == "instagram" else FB_URL
    resp = client.get(url, params={"variant": variant} if network == "instagram" else None, headers=auth_headers(user))
    assert resp.status_code == 200, resp.text
    return resp.json()["state"]


def _callback(client, user, state, code="the-code"):
    return client.post(CALLBACK, json={"code": code, "state": state}, headers=auth_headers(user))


def _rows(db, user, platform):
    return db.query(SocialConnection).filter(
        SocialConnection.user_id == user.id, SocialConnection.platform == platform
    ).all()


@pytest.fixture
def admin(db):
    return make_user(db, is_admin=True)


# ─── auth URLs ─────────────────────────────────────────────────────────────


def test_instagram_login_url_asks_the_instagram_scopes(client, admin):
    body = client.get(IG_URL, params={"variant": "instagram_login"}, headers=auth_headers(admin)).json()
    url = urlparse(body["auth_url"])
    q = parse_qs(url.query)
    assert (url.netloc, url.path) == ("www.instagram.com", "/oauth/authorize")
    assert q["client_id"] == ["ig-app"] and q["state"] == [body["state"]]
    assert q["scope"] == [",".join(meta_oauth.INSTAGRAM_LOGIN_SCOPES)]
    assert q["redirect_uri"] == [settings.meta_redirect_uri_instagram]


def test_instagram_via_facebook_and_pages_urls_use_the_facebook_dialog(client, admin):
    ig = parse_qs(urlparse(client.get(
        IG_URL, params={"variant": "facebook_login"}, headers=auth_headers(admin)
    ).json()["auth_url"]).query)
    fb_body = client.get(FB_URL, headers=auth_headers(admin)).json()
    fb_url = urlparse(fb_body["auth_url"])
    fb = parse_qs(fb_url.query)
    assert fb_url.netloc == "www.facebook.com" and fb_url.path == "/v25.0/dialog/oauth"
    assert ig["client_id"] == fb["client_id"] == ["fb-app"]
    assert ig["scope"] == [",".join(meta_oauth.INSTAGRAM_FACEBOOK_SCOPES)]
    assert ig["redirect_uri"] == [settings.meta_redirect_uri_instagram]
    assert fb["scope"] == [",".join(meta_oauth.FACEBOOK_PAGE_SCOPES)]
    assert fb["redirect_uri"] == [settings.meta_redirect_uri_facebook]


def test_a_login_configuration_replaces_the_scope(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "meta_login_config_id", "cfg-1")
    q = parse_qs(urlparse(client.get(FB_URL, headers=auth_headers(admin)).json()["auth_url"]).query)
    assert q["config_id"] == ["cfg-1"] and "scope" not in q


def test_a_normal_user_connects_instagram_and_facebook(client, db):
    """Public since Meta's App Review approved them."""
    user = make_user(db)
    for url in (IG_URL, FB_URL):
        assert client.get(url, headers=auth_headers(user)).status_code == 200


def test_a_normal_user_is_refused_the_preview_networks(client, db, mock_http, meta_preview):
    user = make_user(db)
    for url in (IG_URL, FB_URL):
        resp = client.get(url, headers=auth_headers(user))
        assert resp.status_code == 403 and resp.json()["code"] == "network_not_available"
    # Even with a state in hand, the callback gates by the network the state names.
    state = issue_state(meta_oauth.META_STATE_PREFIX, user.id, {"network": "facebook", "variant": "facebook_login"})
    exchange = mock_facebook(mock_http)
    resp = _callback(client, user, state)
    assert resp.status_code == 403 and resp.json()["code"] == "network_not_available"
    assert not exchange.called


# ─── state ─────────────────────────────────────────────────────────────────


def test_a_foreign_or_unknown_state_is_refused_before_the_code_is_spent(client, db, admin, mock_http):
    other = make_user(db, is_admin=True)
    foreign = _state(client, other, network="facebook")
    exchange = mock_facebook(mock_http)
    for state in (foreign, "never-issued"):
        resp = _callback(client, admin, state)
        assert resp.status_code == 400 and resp.json()["code"] == "meta_state_invalid"
    assert not exchange.called
    assert _rows(db, admin, "facebook") == []


def test_a_state_is_single_use(client, admin, mock_http):
    mock_instagram_login(mock_http)
    state = _state(client, admin)
    assert _callback(client, admin, state).status_code == 200
    resp = _callback(client, admin, state)
    assert resp.status_code == 400 and resp.json()["code"] == "meta_state_invalid"


# ─── Instagram Login ───────────────────────────────────────────────────────


def test_instagram_login_connects_the_account(client, db, admin, mock_http):
    mock_instagram_login(mock_http)
    resp = _callback(client, admin, _state(client, admin))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "connected"
    assert [c["platform_username"] for c in body["connections"]] == ["reveriestudio"]
    (row,) = _rows(db, admin, "instagram")
    assert row.platform_user_id == "17841400000000001"
    assert row.access_token == "ig-long" and row.refresh_token is None
    assert row.token_status == "valid" and row.followers_count == 6100
    assert row.granted_scopes == " ".join(meta_oauth.INSTAGRAM_LOGIN_SCOPES)
    assert row.token_expires_at > datetime.now(timezone.utc) + timedelta(days=59)
    meta = json.loads(row.platform_auth_meta)
    assert meta == {"auth_variant": "instagram_login", "meta_user_id": "ig-scoped-9"}


def test_instagram_login_refuses_declined_permissions_and_a_personal_account(client, db, admin, mock_http):
    mock_instagram_login(mock_http, permissions=meta_oauth.INSTAGRAM_LOGIN_SCOPES[:2])
    resp = _callback(client, admin, _state(client, admin))
    assert resp.status_code == 400
    assert resp.json()["code"] == "meta_permissions_declined"
    assert resp.json()["missing"] == list(meta_oauth.INSTAGRAM_LOGIN_SCOPES[2:])

    mock_instagram_login(mock_http, account_type="PERSONAL")
    resp = _callback(client, admin, _state(client, admin))
    assert resp.status_code == 400 and resp.json()["code"] == "meta_not_professional"
    assert _rows(db, admin, "instagram") == []


# ─── Facebook Login ────────────────────────────────────────────────────────


def test_facebook_refuses_declined_permissions_naming_them(client, db, admin, mock_http):
    mock_facebook(mock_http, pages=[_page("p1", "One")], declined=("pages_manage_posts", "read_insights"))
    resp = _callback(client, admin, _state(client, admin, network="facebook"))
    assert resp.status_code == 400
    assert resp.json()["code"] == "meta_permissions_declined"
    assert resp.json()["missing"] == ["pages_manage_posts", "read_insights"]


def test_nothing_to_pick_says_why(client, admin, mock_http):
    mock_facebook(mock_http, pages=[])
    body = _callback(client, admin, _state(client, admin, network="facebook")).json()
    assert body == {"status": "select", "grant_id": None, "network": "facebook",
                    "candidates": [], "empty_reason": "no_pages"}

    mock_facebook(mock_http, network="instagram", pages=[_page("p1", "One")])
    body = _callback(client, admin, _state(client, admin, variant="facebook_login")).json()
    assert body["status"] == "select" and body["candidates"] == []
    assert body["empty_reason"] == "no_instagram_linked"


def test_one_page_connects_at_once(client, db, admin, mock_http):
    mock_facebook(mock_http, pages=[_page("p1", "Reverie Studio", username="reverie.example")])
    body = _callback(client, admin, _state(client, admin, network="facebook")).json()
    assert body["status"] == "connected"
    (row,) = _rows(db, admin, "facebook")
    assert row.platform_user_id == "p1" and row.platform_username == "reverie.example"
    assert row.access_token == "page-tok-p1" and row.refresh_token == "user-long"
    assert row.token_expires_at is None


def test_two_pages_picked_make_two_rows_and_spend_the_grant(client, db, admin, mock_http, fake_redis):  # noqa: F811
    mock_facebook(mock_http, pages=[_page("p1", "One"), _page("p2", "Two")])
    body = _callback(client, admin, _state(client, admin, network="facebook")).json()
    assert body["status"] == "select" and body["network"] == "facebook"
    assert [(c["id"], c["kind"], c["already_connected"]) for c in body["candidates"]] == [
        ("p1", "page", False), ("p2", "page", False)]
    assert "access_token" not in body["candidates"][0]
    key = f"{meta_connect.GRANT_PREFIX}{body['grant_id']}"
    assert 0 < fake_redis.ttl(key) <= meta_connect.GRANT_TTL_SECONDS
    assert "page-tok" not in fake_redis.get(key)  # encrypted at rest

    resp = client.post(SELECT, json={"grant_id": body["grant_id"], "ids": ["p1", "p2"]}, headers=auth_headers(admin))
    assert resp.status_code == 200, resp.text
    assert sorted(c["platform_user_id"] for c in resp.json()["connections"]) == ["p1", "p2"]
    rows = {r.platform_user_id: r for r in _rows(db, admin, "facebook")}
    assert rows["p2"].access_token == "page-tok-p2" and rows["p2"].refresh_token == "user-long"
    assert fake_redis.get(key) is None
    again = client.post(SELECT, json={"grant_id": body["grant_id"], "ids": ["p1"]}, headers=auth_headers(admin))
    assert again.status_code == 400 and again.json()["code"] == "meta_grant_invalid"


def test_business_pages_join_and_a_listing_with_a_token_wins(client, admin, mock_http):
    mock_facebook(
        mock_http,
        pages=[_page("p1", "One", token=None)],
        businesses={"b1": {"owned_pages": [_page("p1", "One"), _page("p3", "Three")],
                           "client_pages": [_page("p4", "No role", token=None)]}},
    )
    body = _callback(client, admin, _state(client, admin, network="facebook")).json()
    assert [c["id"] for c in body["candidates"]] == ["p1", "p3"]


def test_an_expired_or_foreign_grant_is_refused(client, db, admin, mock_http, fake_redis):  # noqa: F811
    mock_facebook(mock_http, pages=[_page("p1", "One"), _page("p2", "Two")])
    grant = _callback(client, admin, _state(client, admin, network="facebook")).json()["grant_id"]
    other = make_user(db, is_admin=True)
    resp = client.post(SELECT, json={"grant_id": grant, "ids": ["p1"]}, headers=auth_headers(other))
    assert resp.status_code == 400 and resp.json()["code"] == "meta_grant_invalid"
    resp = client.post(SELECT, json={"grant_id": grant, "ids": ["nope"]}, headers=auth_headers(admin))
    assert resp.status_code == 400 and resp.json()["code"] == "meta_candidate_unknown"
    fake_redis.delete(f"{meta_connect.GRANT_PREFIX}{grant}")  # what the 15-minute TTL does
    resp = client.post(SELECT, json={"grant_id": grant, "ids": ["p1"]}, headers=auth_headers(admin))
    assert resp.status_code == 400 and resp.json()["code"] == "meta_grant_invalid"
    assert _rows(db, admin, "facebook") == []


def test_the_slot_limit_stops_a_new_account_and_keeps_the_grant(client, db, admin, mock_http, monkeypatch, fake_redis):  # noqa: F811
    from app.services.plan_limits import LimitExceeded

    def cap_one(db_, user, platform_user_id=None, *, platform=None):
        held = db_.query(SocialConnection).filter(SocialConnection.user_id == user.id).count()
        if held >= 1:
            raise LimitExceeded("plan_limit", "social_accounts", held, 1, user.plan)

    monkeypatch.setattr("app.services.plan_limits.check_social_account_limit", cap_one)
    mock_facebook(mock_http, pages=[_page("p1", "One"), _page("p2", "Two")])
    grant = _callback(client, admin, _state(client, admin, network="facebook")).json()["grant_id"]
    resp = client.post(SELECT, json={"grant_id": grant, "ids": ["p1", "p2"]}, headers=auth_headers(admin))
    assert resp.status_code == 429
    assert [r.platform_user_id for r in _rows(db, admin, "facebook")] == ["p1"]
    assert fake_redis.get(f"{meta_connect.GRANT_PREFIX}{grant}") is not None  # a retry after a slot works


# ─── Instagram through Facebook ────────────────────────────────────────────


def test_instagram_accounts_behind_pages_are_the_candidates(client, admin, mock_http):
    ig = {"id": "17841400000000002", "username": "shop", "name": "Shop", "profile_picture_url": "https://img/s.jpg"}
    mock_facebook(mock_http, network="instagram", pages=[_page("p1", "One", ig=ig), _page("p2", "No IG"),
                                                         _page("p3", "Three", ig={**ig, "id": "178414000003"})])
    body = _callback(client, admin, _state(client, admin, variant="facebook_login")).json()
    assert body["network"] == "instagram"
    assert [(c["id"], c["kind"], c["page_name"], c["username"]) for c in body["candidates"]] == [
        ("17841400000000002", "instagram", "One", "shop"), ("178414000003", "instagram", "Three", "shop")]


def test_the_same_instagram_connected_the_other_way_updates_its_row(client, db, admin, mock_http):
    mock_instagram_login(mock_http)
    _callback(client, admin, _state(client, admin))
    ig = {"id": "17841400000000001", "username": "reveriestudio", "name": "Reverie Studio", "followers_count": 6200}
    mock_facebook(mock_http, network="instagram", pages=[_page("p1", "Reverie Studio", ig=ig)])
    body = _callback(client, admin, _state(client, admin, variant="facebook_login")).json()
    assert body["status"] == "connected"
    (row,) = _rows(db, admin, "instagram")
    assert row.access_token == "page-tok-p1" and row.refresh_token == "user-long"
    assert row.token_expires_at is None and row.followers_count == 6200
    meta = json.loads(row.platform_auth_meta)
    assert meta["auth_variant"] == "facebook_login" and meta["page_id"] == "p1"
    assert meta["meta_user_id"] == "fb-person-1"


def test_a_reconnect_revives_a_dead_row(client, db, admin, mock_http):
    make_connection(db, admin, platform="facebook", platform_user_id="p1", token_status="revoked", access_token="old")
    mock_facebook(mock_http, pages=[_page("p1", "One")])
    assert _callback(client, admin, _state(client, admin, network="facebook")).json()["status"] == "connected"
    (row,) = _rows(db, admin, "facebook")
    assert row.token_status == "valid" and row.access_token == "page-tok-p1"


# ─── tokens after connect ──────────────────────────────────────────────────


async def test_an_instagram_login_token_is_refreshed_in_its_window(db, admin, mock_http):
    from app.services.token_refresh import ensure_instagram_token_fresh

    now = datetime.now(timezone.utc)
    row = make_connection(db, admin, platform="instagram", platform_user_id="ig1", access_token="old",
                          token_expires_at=now + timedelta(days=3))
    row.token_refreshed_at = now - timedelta(days=57)
    db.commit()
    route = mock_http.route(method="GET", host="graph.instagram.com", path="/refresh_access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "new", "expires_in": 5184000}))
    assert await ensure_instagram_token_fresh(row, db) is True
    assert route.called and row.access_token == "new"
    assert row.token_expires_at > now + timedelta(days=59)


async def test_a_dead_instagram_token_marks_the_row_for_reconnect(db, admin, mock_http):
    from app.services.token_refresh import ensure_instagram_token_fresh

    now = datetime.now(timezone.utc)
    row = make_connection(db, admin, platform="instagram", platform_user_id="ig1",
                          token_expires_at=now + timedelta(days=3))
    row.token_refreshed_at = now - timedelta(days=57)
    db.commit()
    mock_http.route(method="GET", host="graph.instagram.com", path="/refresh_access_token").mock(
        return_value=httpx.Response(400, json={"error": {"code": 190, "type": "OAuthException"}}))
    assert await ensure_instagram_token_fresh(row, db) is False
    assert row.token_status == "revoked"


async def test_a_page_token_is_left_alone(db, admin, mock_http):
    from app.services.token_refresh import ensure_instagram_token_fresh

    row = make_connection(db, admin, platform="instagram", platform_user_id="ig1", token_expires_at=None)
    assert await ensure_instagram_token_fresh(row, db) is True
    assert not mock_http.calls


def test_meta_deauthorize_finds_rows_by_the_person_who_connected_them(client, db, admin, mock_http):
    from app.services.connectors import deauthorize_meta_account

    mock_facebook(mock_http, pages=[_page("p1", "One")])
    _callback(client, admin, _state(client, admin, network="facebook"))
    assert deauthorize_meta_account(db, "meta", "fb-person-1") == 1
    (row,) = _rows(db, admin, "facebook")
    assert row.token_status == "revoked"


def test_an_unconfigured_app_refuses_the_auth_url(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "instagram_app_id", None)
    resp = client.get(IG_URL, params={"variant": "instagram_login"}, headers=auth_headers(admin))
    assert resp.status_code == 503 and resp.json()["code"] == "meta_not_configured"
    assert client.get(FB_URL, headers=auth_headers(admin)).status_code == 200


# ─── Unified Login: a Meta app too new for Instagram Login ─────────────────


@pytest.fixture
def unified(monkeypatch):
    monkeypatch.setattr(settings, "instagram_app_id", None)
    monkeypatch.setattr(settings, "instagram_app_secret", None)
    monkeypatch.setattr(settings, "instagram_config_id", "ig-cfg")


def mock_unified(router, *accounts, scopes=("instagram_basic", "instagram_content_publish"), expires_at=0):
    _fb(router, "/oauth/access_token", {"access_token": "suat"})
    _fb(router, "/debug_token", {"data": {"scopes": list(scopes), "expires_at": expires_at, "user_id": "sys-1"}})
    return _fb(router, "/me/assigned_instagram_accounts", {"data": list(accounts)})


def test_instagram_login_runs_as_unified_login(client, db, admin, mock_http, unified):
    from app.services.connectors import deauthorize_meta_account
    from app.services.connectors.instagram_graph import auth_variant, graph_base

    body = client.get(IG_URL, params={"variant": "instagram_login"}, headers=auth_headers(admin)).json()
    q = parse_qs(urlparse(body["auth_url"]).query)
    assert q["config_id"] == ["ig-cfg"] and q["client_id"] == ["fb-app"] and "scope" not in q
    assert q["redirect_uri"] == [settings.meta_redirect_uri_instagram]

    mock_unified(mock_http, {"id": "ig-1", "username": "reveriestudio", "followers_count": 12})
    answer = _callback(client, admin, body["state"]).json()
    assert answer["status"] == "connected"
    # The tile a reconnect opens.
    assert answer["connections"][0]["auth_variant"] == "instagram_login"
    [row] = _rows(db, admin, "instagram")
    assert (row.platform_user_id, row.access_token, row.token_expires_at) == ("ig-1", "suat", None)
    assert auth_variant(row) == "unified_login" and graph_base(row).startswith("https://graph.facebook.com/")
    assert deauthorize_meta_account(db, "instagram", "ig-1") == 0
    assert deauthorize_meta_account(db, "meta", "sys-1") == 1


def test_unified_login_with_several_accounts_picks_one_and_keeps_the_tokens_end(client, db, admin, mock_http, unified):
    end = int(datetime.now(timezone.utc).timestamp()) + 60 * 86400
    mock_unified(mock_http, {"id": "ig-1", "username": "one"}, {"id": "ig-2", "username": "two"}, expires_at=end)
    answer = _callback(client, admin, _state(client, admin)).json()
    assert answer["status"] == "select" and [c["id"] for c in answer["candidates"]] == ["ig-1", "ig-2"]
    client.post(SELECT, json={"grant_id": answer["grant_id"], "ids": ["ig-2"]}, headers=auth_headers(admin))
    [row] = _rows(db, admin, "instagram")
    assert row.platform_user_id == "ig-2" and abs(row.token_expires_at.timestamp() - end) < 120


async def test_a_unified_login_token_near_its_end_is_not_sent_to_instagram_logins_refresh(db, admin, mock_http):
    from app.services.token_refresh import ensure_instagram_token_fresh

    now = datetime.now(timezone.utc)
    row = make_connection(db, admin, platform="instagram", platform_user_id="ig-u", token_status="valid",
                          platform_auth_meta='{"auth_variant": "unified_login"}',
                          token_expires_at=now + timedelta(days=1), token_refreshed_at=now - timedelta(days=59))
    assert await ensure_instagram_token_fresh(row, db) is True
    assert not mock_http.calls and row.token_status == "valid"


def test_unified_login_refuses_a_configuration_without_publishing(client, admin, mock_http, unified):
    mock_unified(mock_http, {"id": "ig-1"}, scopes=("instagram_basic",))
    answer = _callback(client, admin, _state(client, admin))
    assert answer.status_code == 400 and answer.json()["missing"] == ["instagram_content_publish"]


def test_unified_login_that_shared_no_account_says_so(client, admin, mock_http, unified):
    mock_unified(mock_http)
    answer = _callback(client, admin, _state(client, admin)).json()
    assert answer["status"] == "select" and answer["candidates"] == [] and answer["empty_reason"] is None


# ─── the row's way in, for a reconnect ─────────────────────────────


def test_each_row_says_its_way_in_so_a_reconnect_opens_the_same_tile(client, db, admin):
    from app.mcp.links import connect_url
    from app.mcp.reconnect import reconnect_action

    login = make_connection(db, admin, platform="instagram", platform_user_id="ig-a",
                            platform_auth_meta='{"auth_variant": "instagram_login"}')
    via_page = make_connection(db, admin, platform="instagram", platform_user_id="ig-b",
                               platform_auth_meta='{"auth_variant": "facebook_login", "page_id": "p1"}')
    page = make_connection(db, admin, platform="facebook", platform_user_id="p1",
                           platform_auth_meta='{"page_id": "p1"}', token_status="revoked")
    x = make_connection(db, admin, platform="x", platform_user_id="x1")
    db.commit()

    listed = client.get("/api/accounts", headers=auth_headers(admin)).json()["connectors"]
    ways = {row["id"]: row["auth_variant"] for row in listed}
    assert ways == {str(login.id): "instagram_login", str(via_page.id): "facebook_login",
                    str(page.id): None, str(x.id): None}
    home = client.get("/api/home/attention", headers=auth_headers(admin)).json()["accounts"]
    assert {a["connection_id"]: a["auth_variant"] for a in home} == ways

    assert connect_url("instagram", reconnect=True, auth_variant="instagram_login").endswith(
        "/settings/channels?connect=instagram_standalone&reconnect=1")
    assert connect_url("instagram", reconnect=True, auth_variant="facebook_login").endswith(
        "?connect=instagram&reconnect=1")
    assert reconnect_action("facebook")["reconnect_url"].endswith("?connect=facebook&reconnect=1")
