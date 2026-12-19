"""Deleting a Threads post works for admins and app reviewers only; everyone
else keeps it as not_available_yet.

Every outbound call is stubbed through the autouse respx router (an unmocked
request fails the test).
"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.models.platform_deletion import PlatformDeletion
from app.services.connectors.errors import THREADS_API_BASE
from app.services.connectors.threads_oauth import THREADS_SCOPES
from tests.factories import (
    auth_headers,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401,F811  (fixture import)

pytestmark = pytest.mark.integration

WITH_DELETE = " ".join((*THREADS_SCOPES, "threads_delete"))
WITHOUT_DELETE = " ".join(THREADS_SCOPES)


def _published(db, owner, conn, ids):
    post = make_post(db, owner, status="archived", is_thread=len(ids) > 1)
    row = make_scheduled_post(
        db, owner, post, conn, status="published", platform_post_ids=ids,
        platform_post_id=ids[0], published_part_count=len(ids),
        published_at=datetime.now(timezone.utc),
    )
    db.commit()
    return post, row


def _delete(client, owner, post_id, conn):
    return client.post(
        f"/api/posts/{post_id}/delete-from-platform",
        json={"connection_ids": [str(conn.id)]},
        headers=auth_headers(owner),
    )


def _records(db, delivery_id):
    return {
        r.platform_post_id: r
        for r in db.query(PlatformDeletion).filter(PlatformDeletion.delivery_id == delivery_id)
    }


def _capability(client, owner, conn):
    listed = client.get("/api/accounts", headers=auth_headers(owner)).json()["connectors"]
    (item,) = [c for c in listed if c["id"] == str(conn.id)]
    return item["capability_states"]["delete"]


def test_admin_with_the_scope_deletes_newest_first(client, db, admin, mock_http):
    conn = make_threads_connection(db, admin, granted_scopes=WITH_DELETE)
    post, row = _published(db, admin, conn, ["1801", "1802"])
    calls: list[str] = []

    def _ok(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        assert request.url.params["access_token"] == conn.access_token
        return httpx.Response(200, json={"success": True, "deleted_id": calls[-1]})

    for pid in ("1801", "1802"):
        mock_http.delete(f"{THREADS_API_BASE}/{pid}").mock(side_effect=_ok)

    assert _capability(client, admin, conn) == "available"
    resp = _delete(client, admin, post.id, conn)

    assert resp.status_code == 200, resp.text
    assert calls == ["1802", "1801"]
    (item,) = resp.json()["deliveries"]
    assert (item["capability"], item["status"], item["parts_deleted"]) == ("available", "deleted", 2)
    assert {pid: r.status for pid, r in _records(db, row.id).items()} == {"1801": "deleted", "1802": "deleted"}


def test_admin_without_the_scope_must_reconnect_and_sends_nothing(client, db, admin):
    conn = make_threads_connection(db, admin, granted_scopes=WITHOUT_DELETE)
    post, row = _published(db, admin, conn, ["1811"])

    assert _capability(client, admin, conn) == "needs_reconnect"
    item = _delete(client, admin, post.id, conn).json()["deliveries"][0]

    assert (item["capability"], item["status"]) == ("needs_reconnect", "published")
    assert _records(db, row.id) == {}


def test_non_admin_keeps_not_available_yet_even_with_the_scope(client, db, user):
    conn = make_threads_connection(db, user, granted_scopes=WITH_DELETE)
    post, row = _published(db, user, conn, ["1821"])

    assert _capability(client, user, conn) == "not_available_yet"
    item = _delete(client, user, post.id, conn).json()["deliveries"][0]

    assert (item["capability"], item["status"]) == ("not_available_yet", "published")
    assert _records(db, row.id) == {}


def test_app_reviewer_with_the_scope_may_delete(client, db, fake_redis):
    reviewer = make_user(db, is_app_reviewer=True)
    db.commit()
    conn = make_threads_connection(db, reviewer, granted_scopes=WITH_DELETE)
    db.commit()

    assert _capability(client, reviewer, conn) == "available"
    of_reviewer = client.get("/api/accounts/threads/auth-url", headers=auth_headers(reviewer)).json()
    assert _scopes(of_reviewer["auth_url"]) == [*THREADS_SCOPES, "threads_delete"]


def test_platform_wide_state_stays_not_available_yet(client, user):
    from app.services.networks.registry import get_provider

    assert get_provider("threads").capability_state(None, "delete") == "not_available_yet"


def test_admin_whose_token_expired_must_reconnect(db, admin):
    from app.services.networks.registry import get_provider

    conn = make_threads_connection(db, admin, granted_scopes=WITH_DELETE, token_status="expired")
    assert get_provider("threads").capability_state(conn, "delete") == "needs_reconnect"


def _scopes(auth_url: str) -> list[str]:
    return parse_qs(urlparse(auth_url).query)["scope"][0].split(",")


def test_auth_url_asks_threads_delete_of_admins_only(client, admin, user, fake_redis):
    of_admin = client.get("/api/accounts/threads/auth-url", headers=auth_headers(admin)).json()
    of_user = client.get("/api/accounts/threads/auth-url", headers=auth_headers(user)).json()

    assert _scopes(of_admin["auth_url"]) == [*THREADS_SCOPES, "threads_delete"]
    assert _scopes(of_user["auth_url"]) == list(THREADS_SCOPES)


async def test_admin_connect_records_threads_delete(db, admin, monkeypatch):
    from fastapi import BackgroundTasks

    from app.services.connectors import lifecycle

    async def _exchange(code):
        return {"access_token": "tok", "expires_in": 3600, "profile": {"id": "th-admin-1", "username": "a"}}

    monkeypatch.setattr(lifecycle, "_consume_threads_state", lambda user_id, state: None)
    monkeypatch.setattr(lifecycle, "exchange_threads_token", _exchange)

    conn = await lifecycle.connect_threads(db, admin.id, "code", BackgroundTasks(), state="s")

    assert conn.granted_scopes == WITH_DELETE
    from app.services.networks.registry import get_provider

    assert get_provider("threads").capability_state(conn, "delete") == "available"


async def test_meta_codes_map_to_delete_outcomes(db, admin, mock_http):
    from app.services.connectors.threads_delete import delete_from_threads
    from app.services.networks import deletion

    conn = make_threads_connection(db, admin, granted_scopes=WITH_DELETE)
    gone = {"error": {"code": 100, "error_subcode": 33, "message": "Object does not exist"}}
    mock_http.delete(f"{THREADS_API_BASE}/1831").mock(return_value=httpx.Response(400, json=gone))
    mock_http.delete(f"{THREADS_API_BASE}/1832").mock(
        return_value=httpx.Response(400, json={"error": {"code": 190, "message": "expired"}})
    )
    mock_http.delete(f"{THREADS_API_BASE}/1833").mock(
        return_value=httpx.Response(400, json={"error": {"code": 4, "message": "limit"}})
    )

    assert await delete_from_threads(db, conn, "1831") == deletion.ALREADY_GONE
    with pytest.raises(deletion.DeleteFailed) as rate:
        await delete_from_threads(db, conn, "1833")
    assert rate.value.code == deletion.RATE_LIMITED
    with pytest.raises(deletion.DeleteFailed) as auth:
        await delete_from_threads(db, conn, "1832")
    assert auth.value.code == deletion.AUTH
    db.refresh(conn)
    assert conn.token_status == "expired"
    with pytest.raises(deletion.DeleteFailed) as bad:
        await delete_from_threads(db, conn, "../me")
    assert bad.value.code == deletion.PLATFORM_ERROR
