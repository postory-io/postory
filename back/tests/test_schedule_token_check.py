"""Schedule post checks the account's token before anything is saved.

Stored state on every path (create, delivery plan, PATCH); the free live half per
platform: X refresh-if-due only (no billed v2 read), Threads ``/me`` probe, Bluesky
refresh-if-due. A provider outage never refuses a schedule.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import schedule_token_check
from app.services.profile_refresh import THREADS_ME_URL
from app.services.token_refresh import X_TOKEN_URL
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_connection,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

PLANS = "/api/v1/scheduled-posts/plans/{}"
CREATE = "/api/v1/scheduled-posts/"


@pytest.fixture()
def owner(db: Session):
    # Admins skip the credit gate, so a refusal here is the token check's.
    return make_user(db, is_admin=True)


@pytest.fixture()
def post(db: Session, owner) -> Post:
    row = Post(id=uuid.uuid4(), user_id=owner.id, content="token check", status="draft")
    db.add(row)
    db.flush()
    return row


@pytest.fixture(autouse=True)
def _no_cached_proofs(monkeypatch):
    """Each test decides whether a live proof is cached; never the shared Redis."""
    proven: set = set()
    monkeypatch.setattr(schedule_token_check, "_recently_proven", lambda cid: cid in proven)
    monkeypatch.setattr(schedule_token_check, "_remember_live", proven.add)
    return proven


def _when() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()


def _plan(client, db, owner, post, connection, mode="auto"):
    # Committed: a refused request rolls the shared test session back.
    db.commit()
    return client.put(
        PLANS.format(post.id),
        headers=auth_headers(owner),
        json={
            "create": [
                {"social_connection_id": str(connection.id), "scheduled_at": _when(), "mode": mode}
            ],
            "update": [],
            "remove_ids": [],
        },
    )


def _rows(db, post) -> int:
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count()


# --- stored state: no network ---------------------------------------------------


@pytest.mark.parametrize("token_status", ["revoked", "expired", "refresh_failed"])
def test_plan_refuses_a_dead_account_in_auto_and_saves_it_as_a_reminder(
    client, db, owner, post, token_status
):
    connection = make_threads_connection(
        db, owner, token_status=token_status, platform_username="dead_handle"
    )

    refused = _plan(client, db, owner, post, connection)

    assert refused.status_code == 409
    body = refused.json()
    assert body["code"] == "reconnect_required"
    assert body["handle"] == "dead_handle"
    assert body["platform"] == "threads"
    assert _rows(db, post) == 0

    saved = _plan(client, db, owner, post, connection, mode="reminder")
    assert saved.status_code == 200, saved.text
    assert _rows(db, post) == 1


def test_create_refuses_a_dead_account_in_auto_and_saves_a_reminder(client, db, owner, post):
    connection = make_x_connection(db, owner, token_status="expired")
    payload = {
        "post_id": str(post.id),
        "entries": [{"social_connection_id": str(connection.id), "scheduled_at": _when()}],
    }

    db.commit()
    refused = client.post(CREATE, headers=auth_headers(owner), json={**payload, "mode": "auto"})
    assert refused.status_code == 409
    assert refused.json()["code"] == "reconnect_required"
    assert _rows(db, post) == 0

    saved = client.post(CREATE, headers=auth_headers(owner), json={**payload, "mode": "reminder"})
    assert saved.status_code == 201, saved.text
    assert _rows(db, post) == 1


def test_plan_is_all_or_nothing_when_one_account_is_dead(client, db, owner, post, respx_mock_router):
    respx_mock_router.get(THREADS_ME_URL).mock(return_value=httpx.Response(200, json={"id": "1"}))
    healthy = make_threads_connection(db, owner)
    dead = make_bluesky_connection(db, owner, token_status="expired")

    db.commit()
    response = client.put(
        PLANS.format(post.id),
        headers=auth_headers(owner),
        json={
            "create": [
                {"social_connection_id": str(c.id), "scheduled_at": _when(), "mode": "auto"}
                for c in (healthy, dead)
            ],
            "update": [],
            "remove_ids": [],
        },
    )

    assert response.status_code == 409
    assert response.json()["platform"] == "bluesky"
    assert _rows(db, post) == 0


def test_legacy_x_account_gets_the_x_reauth_body(client, db, owner, post):
    connection = make_x_connection(db, owner, auth_version="oauth1")

    response = _plan(client, db, owner, post, connection)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "x_reauth_required"


def test_patch_flip_to_auto_refuses_a_dead_account(client, db, owner, post):
    connection = make_threads_connection(db, owner, token_status="revoked")
    row = ScheduledPost(
        post_id=post.id,
        social_connection_id=connection.id,
        user_id=owner.id,
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
        status="pending",
        mode="reminder",
    )
    db.add(row)
    db.commit()

    response = client.patch(
        f"/api/v1/scheduled-posts/{row.id}", headers=auth_headers(owner), json={"mode": "auto"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "reconnect_required"
    db.expire_all()
    assert db.get(ScheduledPost, row.id).mode == "reminder"


# --- a network in preview its owner may no longer use --------------------------


@pytest.mark.parametrize("path", ["create", "plan", "patch"])
def test_auto_schedule_on_a_preview_network_is_refused_to_an_ex_reviewer(client, db, path):
    """Refused at the save, as over the API and MCP, never found at send time."""
    user = make_user(db, is_app_reviewer=False)
    post = Post(id=uuid.uuid4(), user_id=user.id, content="hello", status="draft")
    db.add(post)
    db.flush()
    connection = make_connection(db, user, platform="snapchat", platform_user_id="snap-1")
    if path == "patch":
        row = ScheduledPost(
            post_id=post.id, social_connection_id=connection.id, user_id=user.id, status="pending",
            mode="reminder", scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3),
        )
        db.add(row)
        db.commit()
        response = client.patch(
            f"/api/v1/scheduled-posts/{row.id}", headers=auth_headers(user), json={"mode": "auto"}
        )
    elif path == "plan":
        response = _plan(client, db, user, post, connection)
    else:
        db.commit()
        response = client.post(CREATE, headers=auth_headers(user), json={
            "post_id": str(post.id), "mode": "auto",
            "entries": [{"social_connection_id": str(connection.id), "scheduled_at": _when()}],
        })

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "network_not_available"


@pytest.mark.parametrize("url", ["/api/publish-tasks/", "/api/publish-tasks/batch"])
def test_publish_now_on_a_preview_network_is_refused_to_an_ex_reviewer(client, db, url):
    user = make_user(db, is_app_reviewer=False)
    post = Post(id=uuid.uuid4(), user_id=user.id, content="hello", status="draft")
    db.add(post)
    db.flush()
    connection = make_connection(db, user, platform="snapchat", platform_user_id="snap-1")
    db.commit()
    body = {"post_id": str(post.id)}
    if url.endswith("batch"):
        body["connection_ids"] = [str(connection.id)]
    else:
        body |= {"connection_id": str(connection.id), "platform": "snapchat", "text": "hello"}

    response = client.post(url, headers=auth_headers(user), json=body)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "network_not_available"


# --- Threads: the free Graph probe ---------------------------------------------


@pytest.fixture()
def respx_mock_router(_no_unmocked_http):
    return _no_unmocked_http


def test_threads_probe_190_refuses_and_marks_the_token_expired(
    client, db, owner, post, respx_mock_router
):
    connection = make_threads_connection(db, owner)
    probe = respx_mock_router.get(THREADS_ME_URL).mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 190, "type": "OAuthException", "message": "x"}}
        )
    )

    response = _plan(client, db, owner, post, connection)

    assert probe.call_count == 1
    assert response.status_code == 409
    assert response.json()["code"] == "reconnect_required"
    assert _rows(db, post) == 0
    db.expire_all()
    assert connection.token_status == "expired"


@pytest.mark.parametrize(
    "outcome",
    [httpx.Response(500, json={"error": {"code": 2, "is_transient": True}}), httpx.ReadTimeout("slow")],
    ids=["5xx", "timeout"],
)
def test_threads_outage_still_schedules(client, db, owner, post, respx_mock_router, outcome):
    connection = make_threads_connection(db, owner)
    route = respx_mock_router.get(THREADS_ME_URL)
    if isinstance(outcome, Exception):
        route.mock(side_effect=outcome)
    else:
        route.mock(return_value=outcome)

    response = _plan(client, db, owner, post, connection)

    assert route.call_count == 1
    assert response.status_code == 200, response.text
    assert _rows(db, post) == 1
    db.expire_all()
    assert connection.token_status == "valid"


def test_threads_live_proof_is_cached_and_no_lock_is_held_during_the_probe(
    client, db, owner, post, respx_mock_router, _no_cached_proofs
):
    connection = make_threads_connection(db, owner)
    advisory_locks_during_probe: list[int] = []

    def _probe(request):
        advisory_locks_during_probe.append(
            db.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND pid = pg_backend_pid()"
                )
            ).scalar()
        )
        return httpx.Response(200, json={"id": "1"})

    probe = respx_mock_router.get(THREADS_ME_URL).mock(side_effect=_probe)

    assert _plan(client, db, owner, post, connection).status_code == 200
    assert advisory_locks_during_probe == [0]
    assert connection.id in _no_cached_proofs

    # A second save within the proof window does not call Threads again.
    other = Post(id=uuid.uuid4(), user_id=owner.id, content="again", status="draft")
    db.add(other)
    db.flush()
    assert _plan(client, db, owner, other, connection).status_code == 200
    assert probe.call_count == 1


# --- X: refresh-if-due through the token endpoint, never a billed read --------


@pytest.fixture()
def x_reads(respx_mock_router):
    """Any X API v2 call that is not the OAuth token endpoint — each is billed."""
    return respx_mock_router.route(
        host="api.x.com", path__regex=r"^/2/(?!oauth2/token)"
    ).mock(return_value=httpx.Response(200, json={}))


def test_healthy_x_makes_no_call_at_all(client, db, owner, post, x_reads, respx_mock_router):
    token = respx_mock_router.post(X_TOKEN_URL).mock(return_value=httpx.Response(500))
    connection = make_x_connection(db, owner)  # 24h of runway

    assert _plan(client, db, owner, post, connection).status_code == 200
    assert token.call_count == 0
    assert x_reads.call_count == 0


def test_expired_x_token_is_refreshed_through_the_token_endpoint_only(
    client, db, owner, post, x_reads, respx_mock_router
):
    token = respx_mock_router.post(X_TOKEN_URL).mock(
        return_value=httpx.Response(
            200, json={"access_token": "fresh", "refresh_token": "next", "expires_in": 7200}
        )
    )
    connection = make_x_connection(
        db, owner, token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5)
    )

    response = _plan(client, db, owner, post, connection)

    assert response.status_code == 200, response.text
    assert token.call_count == 1
    assert x_reads.call_count == 0
    db.expire_all()
    assert connection.access_token == "fresh"
    assert connection.token_expires_at > datetime.now(timezone.utc)


def test_x_refresh_invalid_grant_refuses_with_reconnect(
    client, db, owner, post, x_reads, respx_mock_router, monkeypatch
):
    from app.services import token_refresh

    monkeypatch.setattr(token_refresh, "X_REFRESH_RETRY_DELAY_SECONDS", 0)
    respx_mock_router.post(X_TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_request"})
    )
    connection = make_x_connection(
        db, owner, token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5)
    )

    response = _plan(client, db, owner, post, connection)

    assert response.status_code == 409
    assert response.json()["code"] == "reconnect_required"
    assert x_reads.call_count == 0
    assert _rows(db, post) == 0
    db.expire_all()
    assert connection.token_status == "expired"


def test_x_refresh_outage_still_schedules(
    client, db, owner, post, x_reads, respx_mock_router
):
    respx_mock_router.post(X_TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("down"))
    connection = make_x_connection(
        db, owner, token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5)
    )

    response = _plan(client, db, owner, post, connection)

    assert response.status_code == 200, response.text
    assert x_reads.call_count == 0
    db.expire_all()
    assert connection.token_status == "valid"


# --- Bluesky and mixed healthy plans --------------------------------------------


def test_healthy_accounts_on_all_three_platforms_schedule(
    client, db, owner, post, x_reads, respx_mock_router
):
    respx_mock_router.get(THREADS_ME_URL).mock(return_value=httpx.Response(200, json={"id": "1"}))
    accounts = [
        make_x_connection(db, owner),
        make_threads_connection(db, owner),
        # One hour of runway: past Bluesky's 40-minute buffer, so no rotation.
        make_bluesky_connection(db, owner),
    ]

    db.commit()
    response = client.put(
        PLANS.format(post.id),
        headers=auth_headers(owner),
        json={
            "create": [
                {"social_connection_id": str(c.id), "scheduled_at": _when(), "mode": "auto"}
                for c in accounts
            ],
            "update": [],
            "remove_ids": [],
        },
    )

    assert response.status_code == 200, response.text
    assert _rows(db, post) == 3
    assert x_reads.call_count == 0


def test_bluesky_dead_refresh_grant_refuses(client, db, owner, post, monkeypatch):
    from app.services.bluesky import token_refresh as bluesky_refresh

    async def _dead(_connection):
        return {"dead": True}

    monkeypatch.setattr(bluesky_refresh, "refresh_bluesky_token", _dead)
    connection = make_bluesky_connection(
        db, owner, token_expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)
    )

    response = _plan(client, db, owner, post, connection)

    assert response.status_code == 409
    assert response.json()["platform"] == "bluesky"
    db.expire_all()
    assert connection.token_status == "expired"


# --- LinkedIn Personal: no refresh grant, the stored expiry decides -------------


def test_plan_schedules_a_live_linkedin_account_without_a_network_call(
    client, db, owner, post, mock_http
):
    connection = make_linkedin_connection(
        db, owner, token_expires_at=datetime.now(timezone.utc) + timedelta(days=30)
    )

    saved = _plan(client, db, owner, post, connection)

    assert saved.status_code == 200, saved.text
    assert _rows(db, post) == 1
    assert len(mock_http.calls) == 0


def test_plan_refuses_a_linkedin_token_past_its_expiry(client, db, owner, post, mock_http):
    connection = make_linkedin_connection(
        db, owner, platform_username="Jo Smith",
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )

    refused = _plan(client, db, owner, post, connection)

    assert refused.status_code == 409
    assert refused.json()["code"] == "reconnect_required"
    assert refused.json()["platform"] == "linkedin"
    assert _rows(db, post) == 0
    assert len(mock_http.calls) == 0


# --- Instagram: only an Instagram Login token expires (60 days) -----------------


def _instagram(db, owner, variant: str, **kw):
    from tests.factories import make_connection

    return make_connection(
        db, owner, platform="instagram", platform_user_id=f"ig{uuid.uuid4().hex[:8]}",
        platform_auth_meta=f'{{"auth_variant": "{variant}"}}', **kw,
    )


# A schedule save of an Instagram post with no media is refused after the token
# check (400 "needs a photo or a video"), so the live half is called directly
# where it lets the save through.


def test_instagram_login_token_near_expiry_is_refreshed_before_scheduling(
    db, owner, respx_mock_router
):
    from app.services.token_refresh_instagram import INSTAGRAM_REFRESH_URL

    now = datetime.now(timezone.utc)
    refresh = respx_mock_router.get(INSTAGRAM_REFRESH_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "ig-fresh", "expires_in": 5184000})
    )
    connection = _instagram(
        db, owner, "instagram_login",
        token_expires_at=now + timedelta(days=2), token_refreshed_at=now - timedelta(days=58),
    )

    db.commit()

    schedule_token_check.verify_schedule_tokens(db, [connection])

    assert refresh.call_count == 1
    db.expire_all()
    assert connection.access_token == "ig-fresh"
    assert connection.token_expires_at > now + timedelta(days=50)


def test_instagram_login_refresh_190_refuses_and_marks_the_row_revoked(
    client, db, owner, post, respx_mock_router
):
    from app.services.token_refresh_instagram import INSTAGRAM_REFRESH_URL

    now = datetime.now(timezone.utc)
    respx_mock_router.get(INSTAGRAM_REFRESH_URL).mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 190, "type": "OAuthException", "message": "x"}}
        )
    )
    connection = _instagram(
        db, owner, "instagram_login",
        token_expires_at=now + timedelta(days=2), token_refreshed_at=now - timedelta(days=58),
    )

    refused = _plan(client, db, owner, post, connection)

    assert refused.status_code == 409
    assert refused.json()["code"] == "reconnect_required"
    assert refused.json()["platform"] == "instagram"
    assert _rows(db, post) == 0
    db.expire_all()
    assert connection.token_status == "revoked"


def test_instagram_via_facebook_page_token_passes_without_a_call(db, owner, mock_http):
    connection = _instagram(db, owner, "facebook_login", token_expires_at=None)
    db.commit()

    schedule_token_check.verify_schedule_tokens(db, [connection])

    assert len(mock_http.calls) == 0


# --- Google (YouTube), Pinterest: the refresh's coded 503 is unknown, never a refusal


def _youtube(db, owner):
    import json

    from app.services.connectors import youtube as yt
    from tests.factories import make_connection

    return make_connection(
        db, owner, platform="youtube", platform_user_id=f"UC{uuid.uuid4().hex[:8]}",
        access_token="at-yt", refresh_token="rt-yt", granted_scopes=" ".join(yt.SCOPES),
        platform_auth_meta=json.dumps({"consent": "g-1"}),
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )


@pytest.fixture()
def google_app(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "youtube_client_id", "yt-client")
    monkeypatch.setattr(settings, "youtube_client_secret", "yt-secret")


def test_youtube_refresh_outage_still_schedules(db, owner, google_app, mock_http):
    from app.services.connectors import youtube as yt

    token = mock_http.post(yt.TOKEN_URL).mock(return_value=httpx.Response(500, json={}))
    connection = _youtube(db, owner)
    db.commit()

    schedule_token_check.verify_schedule_tokens(db, [connection])

    assert token.call_count == 1
    db.expire_all()
    assert connection.token_status == "valid"


def test_youtube_refresh_invalid_grant_refuses_and_marks_the_row_revoked(
    db, owner, google_app, mock_http
):
    from fastapi import HTTPException

    from app.services.connectors import youtube as yt

    mock_http.post(yt.TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    connection = _youtube(db, owner)
    db.commit()

    with pytest.raises(HTTPException) as refused:
        schedule_token_check.verify_schedule_tokens(db, [connection])

    assert refused.value.status_code == 409
    db.expire_all()
    assert connection.token_status == "revoked"


def test_a_refresh_error_with_another_code_still_raises(db, owner, monkeypatch):
    from app.services import token_refresh_youtube
    from app.services.coded_http_error import CodedHTTPException

    async def _not_configured(_connection, _db):
        raise CodedHTTPException(503, detail="x", code="youtube_not_configured")

    monkeypatch.setattr(token_refresh_youtube, "ensure_youtube_token_fresh", _not_configured)
    connection = _youtube(db, owner)
    db.commit()

    with pytest.raises(CodedHTTPException) as raised:
        schedule_token_check.verify_schedule_tokens(db, [connection])

    assert raised.value.code == "youtube_not_configured"


PINTEREST_API = "https://api.pinterest.test/v5"


@pytest.fixture()
def pinterest_app(monkeypatch, fake_redis):  # noqa: F811
    from app.config import settings

    monkeypatch.setattr(settings, "pinterest_client_id", "client-id")
    monkeypatch.setattr(settings, "pinterest_client_secret", "test-only")
    monkeypatch.setattr(settings, "pinterest_api_base", PINTEREST_API)


def _pinterest(db, owner):
    from tests.factories import make_connection

    return make_connection(
        db, owner, platform="pinterest", platform_user_id=f"p{uuid.uuid4().hex[:8]}",
        access_token="pina_live", refresh_token="pinr_live",
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )


def test_pinterest_refresh_outage_still_schedules(db, owner, pinterest_app, mock_http):
    token = mock_http.post(f"{PINTEREST_API}/oauth/token").mock(return_value=httpx.Response(503))
    connection = _pinterest(db, owner)
    db.commit()

    schedule_token_check.verify_schedule_tokens(db, [connection])

    assert token.call_count == 1
    db.expire_all()
    assert connection.token_status == "valid"


def test_pinterest_refused_refresh_refuses(db, owner, pinterest_app, mock_http):
    from fastapi import HTTPException

    mock_http.post(f"{PINTEREST_API}/oauth/token").mock(
        return_value=httpx.Response(400, json={"code": 1, "message": "x"})
    )
    connection = _pinterest(db, owner)
    db.commit()

    with pytest.raises(HTTPException) as refused:
        schedule_token_check.verify_schedule_tokens(db, [connection])

    assert refused.value.status_code == 409
    db.expire_all()
    assert connection.token_status == "refresh_failed"
