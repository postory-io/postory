"""Deleting a Threads post: on an account whose connect asked for threads_delete;
one connected before must reconnect.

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
)
from tests.support.fakes.redis import fake_redis  # noqa: F401,F811  (fixture import)

pytestmark = pytest.mark.integration

WITH_DELETE = " ".join(THREADS_SCOPES)
WITHOUT_DELETE = " ".join(s for s in THREADS_SCOPES if s != "threads_delete")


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


def test_an_account_with_the_scope_deletes_newest_first(client, db, user, mock_http):
    conn = make_threads_connection(db, user, granted_scopes=WITH_DELETE)
    post, row = _published(db, user, conn, ["1801", "1802"])
    calls: list[str] = []

    def _ok(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        assert request.url.params["access_token"] == conn.access_token
        return httpx.Response(200, json={"success": True, "deleted_id": calls[-1]})

    for pid in ("1801", "1802"):
        mock_http.delete(f"{THREADS_API_BASE}/{pid}").mock(side_effect=_ok)

    assert _capability(client, user, conn) == "available"
    resp = _delete(client, user, post.id, conn)

    assert resp.status_code == 200, resp.text
    assert calls == ["1802", "1801"]
    (item,) = resp.json()["deliveries"]
    assert (item["capability"], item["status"], item["parts_deleted"]) == ("available", "deleted", 2)
    assert {pid: r.status for pid, r in _records(db, row.id).items()} == {"1801": "deleted", "1802": "deleted"}


def test_an_account_connected_before_must_reconnect_and_sends_nothing(client, db, user):
    conn = make_threads_connection(db, user, granted_scopes=WITHOUT_DELETE)
    post, row = _published(db, user, conn, ["1811"])

    assert _capability(client, user, conn) == "needs_reconnect"
    item = _delete(client, user, post.id, conn).json()["deliveries"][0]

    assert (item["capability"], item["status"]) == ("needs_reconnect", "published")
    assert _records(db, row.id) == {}


def test_an_expired_token_must_reconnect(db, user):
    from app.services.networks.registry import get_provider

    conn = make_threads_connection(db, user, granted_scopes=WITH_DELETE, token_status="expired")
    assert get_provider("threads").capability_state(conn, "delete") == "needs_reconnect"


async def test_the_connect_asks_for_threads_delete_and_records_it(client, db, user, monkeypatch, fake_redis):  # noqa: F811
    from fastapi import BackgroundTasks

    from app.services.connectors import lifecycle

    auth_url = client.get("/api/accounts/threads/auth-url", headers=auth_headers(user)).json()["auth_url"]
    asked = parse_qs(urlparse(auth_url).query)["scope"][0].split(",")
    assert "threads_delete" in asked

    async def _exchange(code):
        return {"access_token": "tok", "expires_in": 3600, "profile": {"id": "th-user-1", "username": "a"}}

    monkeypatch.setattr(lifecycle, "_consume_threads_state", lambda user_id, state: None)
    monkeypatch.setattr(lifecycle, "exchange_threads_token", _exchange)

    conn = await lifecycle.connect_threads(db, user.id, "code", BackgroundTasks(), state="s")

    assert conn.granted_scopes.split() == asked
    from app.services.networks.registry import get_provider

    assert get_provider("threads").capability_state(conn, "delete") == "available"


async def test_meta_codes_map_to_delete_outcomes(db, user, mock_http):
    from app.services.connectors.threads_delete import delete_from_threads
    from app.services.networks import deletion

    conn = make_threads_connection(db, user, granted_scopes=WITH_DELETE)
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
