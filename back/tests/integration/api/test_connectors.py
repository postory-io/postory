"""`/api/accounts` — list, Threads OAuth callback and retry-analysis.

These routes are the front door to the connector layer: they authenticate the
caller, enforce tenant isolation and the plan-cap suspension model, and — on the
Threads callback — decide the single most subtle branch in the domain, *net-new
vs reconnect*, which gates the social-account cap. A regression here either
blocks a legitimate reconnect or lets a Free user connect past the cap.

Boundary: real router, real DB session, real Pydantic models, real
`get_current_active_user`. Only the Threads token exchange (respx) and the
post-response background analysis task (patched to a no-op) are faked.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect as sa_inspect

from app.models.social_connection import SocialConnection
from app.services.connectors import get_user_connections_for_list
from app.services.networks.catalog import connection_facts
from tests.factories import (
    auth_headers,
    make_linkedin_connection,
    make_paid_user,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.assertions import count_queries
from tests.support.fakes.http import mock_threads_graph

NOW = datetime.now(timezone.utc)


def _start_threads_flow(client, user) -> str:
    """Do what the connect button does: ask for the auth URL, keep the state.

    The callback is bound to the user who started the flow, so a test
    that posts a bare `code` is now testing the rejection path, not the connect.
    """
    resp = client.get("/api/accounts/threads/auth-url", headers=auth_headers(user))
    assert resp.status_code == 200
    return resp.json()["state"]


def _mock_threads_exchange(router, *, profile: dict, long_token: str = "long-tok-xyz") -> None:
    """Stub the three legs of `exchange_threads_token` (POST code, GET long-lived, GET /me)."""
    mock_threads_graph(router, "/oauth/access_token", {"access_token": "short-tok"}, method="POST")
    mock_threads_graph(router, "/access_token", {"access_token": long_token, "expires_in": 5184000})
    mock_threads_graph(router, "/v1.0/me", profile)


@pytest.fixture()
def _no_bg_analysis(monkeypatch):
    """Neutralise the Threads background-analysis task the callback schedules.

    Starlette's TestClient runs `background_tasks` synchronously after the
    response; unpatched it would open its own session and hit graph.threads.net,
    failing the respx guard. Records (user_id, connection_id, kwargs) so the
    "queued once" assertions can inspect it.
    """
    calls: list[tuple] = []

    async def _fake(user_id, connection_id, **kw):
        calls.append((user_id, connection_id, kw))

    monkeypatch.setattr("app.services.connectors.lifecycle.run_threads_background_analysis", _fake)
    return calls


@pytest.fixture()
def _spy_analytics(monkeypatch):
    """Capture connector analytics at the route seam (not through the product analytics SDK)."""
    events: list[dict] = []
    monkeypatch.setattr(
        "app.api.routes.connectors.analytics_capture",
        lambda **kw: events.append(kw),
    )
    return events


# ─── GET /api/accounts ──────────────────────────────────────────────────────


def test_list_accounts_requires_authentication(client):
    """No token → 401. The connector list must never serve anonymous callers."""
    assert client.get("/api/accounts").status_code == 401


def test_list_accounts_is_tenant_scoped(client, db):
    """A sees exactly A's connections — never B's, even though both exist."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    a_ids = {str(make_x_connection(db, a).id), str(make_threads_connection(db, a).id)}
    make_x_connection(db, b)
    make_threads_connection(db, b)

    resp = client.get("/api/accounts?include_paused=true", headers=auth_headers(a))
    assert resp.status_code == 200
    got = {c["id"] for c in resp.json()["connectors"]}
    assert got == a_ids


def test_list_accounts_field_contract(client, db):
    """requires_reauth only on the oauth1 X row; reply_permission echoed; token_status defaults valid."""
    user = make_paid_user(db, plan="pro")
    threads = make_threads_connection(db, user, reply_permission=True, token_status=None)
    x_legacy = make_x_connection(db, user, auth_version="oauth1")
    bsky = make_x_connection(db, user, platform="bluesky", auth_version="atproto_oauth")

    rows = {c["id"]: c for c in client.get("/api/accounts?include_paused=true", headers=auth_headers(user)).json()["connectors"]}
    assert rows[str(x_legacy.id)]["requires_reauth"] is True
    assert rows[str(threads.id)]["requires_reauth"] is False
    assert rows[str(bsky.id)]["requires_reauth"] is False
    assert rows[str(threads.id)]["reply_permission"] is True
    # token_status was NULL on the threads row → surfaced as the "valid" default.
    assert rows[str(threads.id)]["token_status"] == "valid"


def test_list_accounts_serves_every_field_from_the_projected_query(client, db):
    """The whole `ConnectorListItem` payload, from a row whose fat columns are
    never selected.

    The list query is column-projected (`get_user_connections_for_list`), so the
    response is assembled from ~20 named columns rather than the entity. Pinning the
    entire payload — not one field at a time — is what catches a projection edited
    without its consumer; every value here comes from a column that has to stay on
    that list, including the ones only a "fat" row exercises (`is_plan_paused`,
    a NULL `token_status`, a legacy `auth_version` behind
    `requires_reauth`). `replies_fetched_count` is asserted None **despite** the row
    carrying 200: the route never passes it to the schema, and that is today's
    behaviour, not an artefact of the projection.
    """
    user = make_paid_user(db, plan="pro")
    connected_at = NOW - timedelta(days=5)
    conn = make_x_connection(
        db,
        user,
        created_at=connected_at,
        auth_version="oauth1",  # legacy X → requires_reauth
        token_status=None,  # NULL → coalesced to "valid"
        platform_username="fat_row",
        platform_display_name="Fat Row",
        platform_avatar_url="https://cdn.test.postory/avatar.png",
        verified_type="blue",
        followers_count=1234,
        bio="ships things",
        processing_status="completed",
        processing_error="Some X post insights could not be refreshed.",
        processing_error_code="x_posts_partial",
        processing_stage=None,
        posts_fetched_count=300,
        replies_fetched_count=200,
        new_posts_trained=12,
        reply_permission=False,
        is_plan_paused=True,
        # The two columns the projection exists to skip.
        last_posts=[{"id": f"p{i}", "text": "x" * 200} for i in range(50)],
        last_replies=[{"id": f"r{i}", "text": "y" * 200} for i in range(50)],
        refresh_token="refresh-tok",
        platform_auth_meta="{}",
    )

    resp = client.get("/api/accounts", headers=auth_headers(user))
    assert resp.status_code == 200
    (body,) = resp.json()["connectors"]

    assert datetime.fromisoformat(body.pop("connected_at")) == connected_at
    # The heartbeat column: value is DB-managed (onupdate), pin presence only.
    assert datetime.fromisoformat(body.pop("updated_at")) is not None
    assert body == {
        "id": str(conn.id),
        "platform": "x",
        "platform_user_id": conn.platform_user_id,
        "platform_username": "fat_row",
        "platform_display_name": "Fat Row",
        "platform_avatar_url": "https://cdn.test.postory/avatar.png",
        "verified_type": "blue",
        "followers_count": 1234,
        # subscription_type is unset on this row.
        "subscription_type": None,
        "bio": "ships things",
        "processing_status": "completed",
        "processing_error": "Some X post insights could not be refreshed.",
        "processing_error_code": "x_posts_partial",
        "processing_stage": None,
        "posts_fetched_count": 300,
        "replies_fetched_count": None,
        "new_posts_trained": 12,
        "token_status": "valid",
        "requires_reauth": True,
        "reply_permission": False,
        "is_plan_paused": True,
        "suspended": False,
        # Instagram's connect way; None on every other network.
        "auth_variant": None,
        # Telegram's lost bot (None elsewhere); posting slots on unless turned off.
        "lost_reason": None,
        "slots_enabled": True,
        # X cards carry the account-data line (`attach_data_summaries`); this row
        # has an empty archive and no run, so every count is 0 and both stamps
        # (`card_digest`: "Data refreshed …", "Data from …") are None. `autoupdate`
        # is the retired schedule: always off, no interval.
        "data_summary": {
            "posts": 0,
            "replies": 0,
            "last_updated_at": None,
            "refreshed_at": None,
            "data_from": None,
            "autoupdate": {
                "enabled": False,
                "interval_days": None,
                "next_run_at": None,
                "paused_reason": None,
                "slowed": None,
            },
            "active_run": None,
            "last_status": None,
            "last_error_code": None,
            "last_error_message": None,
        },
        # The network registry's view of this account: a blue badge is Premium.
        "text_limits": {"limit": 25000, "publish_limit": 25000, "tier": "premium", "url_chars": None},
        "capability_states": connection_facts(conn)["capability_states"],
        "media_item_limit": 20,
        # Held on Postory Cloud, its address there; an account connected here has none.
        "manage_url": None,
    }


#: Columns `/api/accounts` must never pull: ~850 KB of JSON per X connection plus a
#: Fernet decrypt each, fetched and discarded on an endpoint nearly every protected
#: page hits on mount and `/accounts` polls at 1 Hz while a connection trains.
_UNWANTED_LIST_COLUMNS = frozenset(
    {"last_posts", "last_replies", "access_token", "refresh_token", "platform_auth_meta"}
)

#: Columns `/api/accounts` must always pull. Every one is read while building the
#: response (`_connection_to_list_item`, `x_requires_reauth`) or by
#: `suspended_connection_ids`, so dropping one from the projection does NOT change
#: the payload — it silently turns the endpoint into 1 + N statements.
_REQUIRED_LIST_COLUMNS = frozenset(
    {
        "id", "platform", "platform_user_id", "platform_username",
        "platform_display_name", "platform_avatar_url", "verified_type", "bio",
        "processing_status", "processing_error", "processing_stage",
        "posts_fetched_count", "replies_fetched_count", "new_posts_trained",
        "created_at", "token_status", "auth_version", "reply_permission",
        "is_plan_paused",
    }
)


async def test_list_query_never_loads_the_fat_or_encrypted_columns(db):
    """The perf property itself. Nothing else fails when these columns creep back —
    the payload stays byte-identical — so without this the fix silently rots the next
    time someone extends the projection.

    `created_at` is asserted *loaded* on purpose: `suspended_connection_ids` sorts the
    returned rows by it in Python, so deferring it would turn the route into one lazy
    SELECT per connection.
    """
    user = make_paid_user(db, plan="pro")
    make_x_connection(
        db,
        user,
        last_posts=[{"id": "p1", "text": "x" * 500}],
        last_replies=[{"id": "r1", "text": "y" * 500}],
        refresh_token="refresh-tok",
        platform_auth_meta="{}",
    )
    make_threads_connection(db, user)
    user_id = user.id
    # Rows already in the identity map report every attribute loaded, which would
    # make the deferral assertions vacuous.
    db.expunge_all()

    with count_queries(db) as queries:
        # Settings → Channels' read: the default one adds the paused lookup's own query.
        rows = await get_user_connections_for_list(db, user_id, include_paused=True)

    (statement,) = queries.matching("FROM social_connections")
    for column in _UNWANTED_LIST_COLUMNS:
        assert column not in statement, f"{column} is still selected: {statement}"

    assert len(rows) == 2
    for connection in rows:
        unloaded = sa_inspect(connection).unloaded
        assert _UNWANTED_LIST_COLUMNS <= unloaded
        # Both directions: a column dropped from the projection leaves the payload
        # byte-identical and lazy-loads instead, so only this side catches it.
        assert unloaded.isdisjoint(_REQUIRED_LIST_COLUMNS), sorted(
            unloaded & _REQUIRED_LIST_COLUMNS
        )


def test_list_accounts_rejects_unverified_email(client, db):
    """Unverified email → 401 'Email not verified' (active-user gate, not the token)."""
    user = make_user(db, is_email_verified=False)
    resp = client.get("/api/accounts", headers=auth_headers(user))
    assert resp.status_code == 401
    assert "Email not verified" in resp.json()["detail"]


def test_list_accounts_rejects_banned_user(client, db):
    """Banned user → 403 with a machine-readable type the FE keys off."""
    user = make_user(db, status="banned")
    resp = client.get("/api/accounts", headers=auth_headers(user))
    assert resp.status_code == 403
    assert resp.json()["detail"]["type"] == "banned"


# ─── GET /api/accounts/threads/auth-url ─────────────────────────────────────


def test_threads_auth_url_carries_every_scope(client, as_user):
    """The OAuth URL must request all five scopes, incl. the two reply scopes."""
    resp = client.get("/api/accounts/threads/auth-url", headers=as_user)
    assert resp.status_code == 200
    body = resp.json()
    url = body["auth_url"]
    for scope in (
        "threads_basic",
        "threads_manage_insights",
        "threads_content_publish",
        "threads_manage_replies",
        "threads_read_replies",
    ):
        assert scope in url
    # Threads shipped with NO state at all — a pure CSRF sink.
    assert body["state"]
    assert f"state={body['state']}" in url


# ─── POST /api/accounts/threads/callback ────────────────────────────────────


def test_threads_callback_creates_new_connection(client, db, mock_http, _no_bg_analysis):
    """net-new callback persists a processing row in the fetching_posts stage."""
    user = make_user(db, plan="free")
    _mock_threads_exchange(mock_http, profile={"id": "tid-new", "username": "newbie", "name": "New"})

    state = _start_threads_flow(client, user)
    resp = client.post(
        "/api/accounts/threads/callback",
        json={"code": "authcode", "state": state},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["platform"] == "threads"
    assert body["processing_status"] == "processing"
    assert body["processing_stage"] == "fetching_posts"

    row = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user.id, SocialConnection.platform_user_id == "tid-new")
        .one()
    )
    assert row.platform == "threads"
    # The background analysis was scheduled exactly once for the new row.
    assert _no_bg_analysis == [
        (user.id, row.id, {"skip_profile_fetch": True, "capture_analytics": True})
    ]


def test_threads_callback_emits_connected_event_not_reconnect(
    client, db, mock_http, _no_bg_analysis, _spy_analytics
):
    """A fresh connect fires social_account_connected once, is_reconnect=False, entry_point echoed."""
    user = make_user(db, plan="free")
    _mock_threads_exchange(mock_http, profile={"id": "tid-1", "username": "u", "name": "U"})

    state = _start_threads_flow(client, user)
    client.post(
        "/api/accounts/threads/callback",
        json={"code": "c", "state": state, "entry_point": "accounts_page"},
        headers=auth_headers(user),
    )
    connected = [e for e in _spy_analytics if e["event"] == "social_account_connected"]
    assert len(connected) == 1
    props = connected[0]["properties"]
    assert props["is_reconnect"] is False
    assert props["entry_point"] == "accounts_page"
    # No platform user data reaches product analytics: the row's id joins it.
    assert "platform_user_id" not in props and "platform_username" not in props


def test_threads_callback_reconnect_preserves_posts_and_rotates_token(
    client, db, mock_http, _no_bg_analysis, _spy_analytics
):
    """Reconnecting an existing account keeps its last_posts, rotates the token, is_reconnect=True."""
    user = make_paid_user(db, plan="pro")
    existing = make_threads_connection(
        db,
        user,
        platform_user_id="tid-reco",
        access_token="stale-token",
        last_posts=[{"id": "p1", "text": "old"}],
    )
    _mock_threads_exchange(
        mock_http,
        profile={"id": "tid-reco", "username": "u", "name": "U"},
        long_token="fresh-token-999",
    )

    state = _start_threads_flow(client, user)
    resp = client.post(
        "/api/accounts/threads/callback",
        json={"code": "c", "state": state},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == str(existing.id)

    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == existing.id).one()
    assert row.last_posts == [{"id": "p1", "text": "old"}]  # untouched
    assert row.access_token == "fresh-token-999"            # rotated
    connected = [e for e in _spy_analytics if e["event"] == "social_account_connected"]
    assert connected[0]["properties"]["is_reconnect"] is True


def test_threads_callback_reconnect_never_blocked_at_cap(client, db, mock_http, _no_bg_analysis):
    """Reconnecting an account you already own is exempt from the cap check → 200."""
    user = make_user(db, plan="free")
    existing = make_threads_connection(db, user, platform_user_id="tid-owned")
    _mock_threads_exchange(mock_http, profile={"id": "tid-owned", "username": "u", "name": "U"})

    state = _start_threads_flow(client, user)
    resp = client.post(
        "/api/accounts/threads/callback",
        json={"code": "c", "state": state},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == str(existing.id)


def test_threads_callback_upstream_400_writes_nothing(client, db, mock_http, _no_bg_analysis, _spy_analytics):
    """Token exchange 400 → 400 to the caller, no connection row, no analytics."""
    user = make_user(db, plan="free")
    mock_threads_graph(mock_http, "/oauth/access_token", {"error": "bad"}, method="POST", status_code=400)

    state = _start_threads_flow(client, user)
    resp = client.post(
        "/api/accounts/threads/callback",
        json={"code": "c", "state": state},
        headers=auth_headers(user),
    )
    assert resp.status_code == 400
    assert db.query(SocialConnection).filter(SocialConnection.user_id == user.id).count() == 0
    assert _spy_analytics == []


# ─── POST /api/accounts/threads/retry-analysis ──────────────────────────────


def test_retry_analysis_cross_tenant_is_404(client, db, _no_bg_analysis):
    """A cannot retry B's connection — 404, and B's row is untouched."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    b_conn = make_threads_connection(db, b, processing_status="completed")

    resp = client.post(
        "/api/accounts/threads/retry-analysis",
        json={"connection_id": str(b_conn.id)},
        headers=auth_headers(a),
    )
    assert resp.status_code == 404
    db.expire_all()
    assert db.query(SocialConnection).filter(SocialConnection.id == b_conn.id).one().processing_status == "completed"


def test_retry_analysis_without_token_is_400(client, db, _no_bg_analysis):
    """A connection with no access token needs a reconnect → 400, not a silent retry."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, access_token=None)
    resp = client.post(
        "/api/accounts/threads/retry-analysis",
        json={"connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 400
    assert "reconnect" in resp.json()["detail"].lower()


@pytest.mark.parametrize("network", ["threads", "x", "bluesky"])
def test_retry_analysis_on_another_networks_connection_is_404(client, db, _no_bg_analysis, network):
    """A LinkedIn card's Refresh Data posted its id to the Threads
    retry, which ran Threads analysis on the LinkedIn token and marked the row
    expired. Each network's retry answers only its own rows: 404, row untouched."""
    user = make_paid_user(db, plan="pro")
    conn = make_linkedin_connection(db, user, processing_status="completed")

    resp = client.post(
        f"/api/accounts/{network}/retry-analysis",
        json={"connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 404
    assert _no_bg_analysis == []
    db.expire_all()
    row = db.query(SocialConnection).filter(SocialConnection.id == conn.id).one()
    assert row.processing_status == "completed"
    assert row.token_status == "valid"
    assert row.processing_error is None


def test_retry_analysis_happy_path_queues_task_once(client, db, _no_bg_analysis):
    """A valid retry re-arms the row (processing / 0 posts) and queues the task exactly once."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user, processing_status="completed", posts_fetched_count=42)

    resp = client.post(
        "/api/accounts/threads/retry-analysis",
        json={"connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "processing"
    assert body["posts_fetched_count"] == 0
    assert len(_no_bg_analysis) == 1
    assert _no_bg_analysis[0][1] == conn.id

