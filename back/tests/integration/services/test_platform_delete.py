"""Delete a published post from its platform.

Every outbound call is stubbed: X through the autouse respx router (an
unmocked request fails the test), Bluesky at ``_pds_req``.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from app.models.platform_deletion import PlatformDeletion
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.integration

X_TWEET = "https://api.x.com/2/tweets/{}"


def _published(db, user, conn, ids, **kw):
    post = make_post(db, user, status="archived", is_thread=len(ids) > 1)
    row = make_scheduled_post(
        db, user, post, conn, status="published", platform_post_ids=ids,
        platform_post_id=ids[0], published_part_count=len(ids),
        published_at=datetime.now(timezone.utc), **kw,
    )
    db.commit()
    return post, row


def _delete(client, user, post_id, *conns):
    return client.post(
        f"/api/posts/{post_id}/delete-from-platform",
        json={"connection_ids": [str(c.id) for c in conns]},
        headers=auth_headers(user),
    )


def _records(db, delivery_id):
    return {
        r.platform_post_id: r
        for r in db.query(PlatformDeletion).filter(PlatformDeletion.delivery_id == delivery_id)
    }


def test_x_thread_with_comment_deletes_newest_first(client, db, user, mock_http):
    conn = make_x_connection(db, user)
    # Three parts, then the first comment: four platform ids in send order.
    ids = ["101", "102", "103", "104"]
    post, row = _published(db, user, conn, ids)
    calls: list[str] = []

    def _ok(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"data": {"deleted": True}})

    for pid in ids:
        mock_http.delete(X_TWEET.format(pid)).mock(side_effect=_ok)

    resp = _delete(client, user, post.id, conn)

    assert resp.status_code == 200, resp.text
    assert calls == ["104", "103", "102", "101"]
    (item,) = resp.json()["deliveries"]
    assert item["status"] == "deleted"
    assert (item["parts_total"], item["parts_deleted"]) == (4, 4)
    records = _records(db, row.id)
    assert {pid: (r.status, r.part_index) for pid, r in records.items()} == {
        "101": ("deleted", 0), "102": ("deleted", 1), "103": ("deleted", 2), "104": ("deleted", 3),
    }
    # The delivery row keeps what was published (no data loss).
    db.refresh(row)
    assert row.platform_post_ids == ids and row.status == "published"

    # A repeat sends nothing: every part is recorded done.
    again = _delete(client, user, post.id, conn)
    assert again.status_code == 200 and len(calls) == 4
    assert again.json()["deliveries"][0]["status"] == "deleted"


def test_x_404_is_already_deleted(client, db, user, mock_http):
    conn = make_x_connection(db, user)
    post, row = _published(db, user, conn, ["201"])
    mock_http.delete(X_TWEET.format("201")).mock(return_value=httpx.Response(404, json={"title": "Not Found"}))

    resp = _delete(client, user, post.id, conn)

    assert resp.status_code == 200
    assert resp.json()["deliveries"][0]["status"] == "deleted"
    assert _records(db, row.id)["201"].status == "already_gone"


def test_partial_failure_stops_and_a_retry_resumes(client, db, user, mock_http):
    conn = make_x_connection(db, user)
    post, row = _published(db, user, conn, ["301", "302", "303"])
    ok = httpx.Response(200, json={"data": {"deleted": True}})
    mock_http.delete(X_TWEET.format("303")).mock(return_value=ok)
    middle = mock_http.delete(X_TWEET.format("302")).mock(return_value=httpx.Response(503, text="down"))
    root = mock_http.delete(X_TWEET.format("301")).mock(return_value=ok)

    resp = _delete(client, user, post.id, conn)

    item = resp.json()["deliveries"][0]
    assert (item["status"], item["parts_deleted"], item["failure_code"]) == ("partly_deleted", 1, "platform_error")
    assert not root.called  # the root stays until its replies are gone
    records = _records(db, row.id)
    assert records["302"].status == "failed" and records["302"].failure_code == "platform_error"
    assert "301" not in records

    middle.mock(return_value=ok)
    retry = _delete(client, user, post.id, conn)

    assert retry.json()["deliveries"][0]["status"] == "deleted"
    db.expire_all()
    records = _records(db, row.id)
    assert records["302"].status == "deleted" and records["302"].attempts == 2
    assert records["303"].attempts == 1  # done parts are never re-sent


def test_x_401_marks_the_account_and_asks_to_reconnect(client, db, user, mock_http):
    conn = make_x_connection(db, user)
    post, _row = _published(db, user, conn, ["401"])
    mock_http.delete(X_TWEET.format("401")).mock(return_value=httpx.Response(401))

    item = _delete(client, user, post.id, conn).json()["deliveries"][0]

    assert item["failure_code"] == "auth"
    assert item["capability"] == "needs_reconnect"
    db.refresh(conn)
    assert conn.token_status == "expired"


def test_direct_publish_is_deleted_too(client, db, user, mock_http):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="archived")
    task = make_publish_task(
        db, user, status="success", post=post, connection=conn,
        platform_post_id="501", platform_post_ids=["501", "502"],
    )
    db.commit()
    calls = []
    for pid in ("501", "502"):
        mock_http.delete(X_TWEET.format(pid)).mock(
            side_effect=lambda r: calls.append(r.url.path) or httpx.Response(200, json={"data": {"deleted": True}})
        )

    item = _delete(client, user, post.id, conn).json()["deliveries"][0]

    assert item["delivery_kind"] == "direct" and item["delivery_id"] == str(task.id)
    assert item["status"] == "deleted"
    assert calls == ["/2/tweets/502", "/2/tweets/501"]


def test_bluesky_delete_record(client, db, user, monkeypatch):
    conn = make_bluesky_connection(db, user)
    did = conn.platform_user_id
    root, reply = f"at://{did}/app.bsky.feed.post/3kroot", f"at://{did}/app.bsky.feed.post/3kreply"
    post, row = _published(db, user, conn, [root, reply])
    sent: list[tuple[str, dict]] = []

    async def _fake_pds(connection, db_, method, path, *, body=None, **kw):
        sent.append((path, body))
        return {}

    async def _fresh(connection, db_, **kw):
        return True

    monkeypatch.setattr("app.services.bluesky.delete._pds_req", _fake_pds)
    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)

    item = _delete(client, user, post.id, conn).json()["deliveries"][0]

    assert item["status"] == "deleted"
    assert {path for path, _ in sent} == {"/xrpc/com.atproto.repo.deleteRecord"}
    assert [b for _, b in sent] == [
        {"repo": did, "collection": "app.bsky.feed.post", "rkey": "3kreply"},
        {"repo": did, "collection": "app.bsky.feed.post", "rkey": "3kroot"},
        # The root's reply and quote gates, after the post itself.
        {"repo": did, "collection": "app.bsky.feed.threadgate", "rkey": "3kroot"},
        {"repo": did, "collection": "app.bsky.feed.postgate", "rkey": "3kroot"},
    ]
    assert {r.status for r in _records(db, row.id).values()} == {"deleted"}


def test_threads_is_not_available_yet_and_sends_nothing(client, db, user):
    conn = make_threads_connection(db, user)
    post, row = _published(db, user, conn, ["th1"])

    resp = _delete(client, user, post.id, conn)  # an outbound call would fail the test

    item = resp.json()["deliveries"][0]
    assert (item["platform"], item["capability"], item["status"]) == ("threads", "not_available_yet", "published")
    assert _records(db, row.id) == {}
    listed = client.get(f"/api/posts/{post.id}/platform-deletions", headers=auth_headers(user)).json()
    assert listed["deliveries"][0]["capability"] == "not_available_yet"


def test_a_closed_preview_network_is_refused_403_and_sends_nothing(client, db, user, meta_preview):
    """A reviewer since demoted: the POST refuses the
    preview network as the edit does, before any call to Meta (Instagram put back in preview)."""
    from tests.factories import make_connection

    conn = make_connection(
        db, user, platform="instagram", platform_user_id="17841400000000009",
        auth_version="oauth2", token_expires_at=None, access_token="ig-tok",
    )
    post, row = _published(db, user, conn, ["18000000000000001"])

    resp = _delete(client, user, post.id, conn)  # an outbound call would fail the test

    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "network_not_available"
    assert _records(db, row.id) == {}


def test_only_the_named_accounts_are_deleted(client, db, user, mock_http):
    a, b = make_x_connection(db, user), make_x_connection(db, user)
    post = make_post(db, user, status="archived")
    make_scheduled_post(db, user, post, a, status="published", platform_post_ids=["601"], platform_post_id="601")
    make_scheduled_post(db, user, post, b, status="published", platform_post_ids=["602"], platform_post_id="602")
    db.commit()
    route = mock_http.delete(X_TWEET.format("601")).mock(
        return_value=httpx.Response(200, json={"data": {"deleted": True}})
    )

    items = _delete(client, user, post.id, a).json()["deliveries"]

    assert route.call_count == 1
    assert {i["connection_id"]: i["status"] for i in items} == {str(a.id): "deleted", str(b.id): "published"}


def test_only_the_ticked_delivery_on_an_account_is_deleted(client, db, user, mock_http):
    """One account, two published copies of the post: the unticked copy stays."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="archived")
    first = make_scheduled_post(db, user, post, conn, status="published", platform_post_ids=["701"], platform_post_id="701")
    make_scheduled_post(db, user, post, conn, status="published", platform_post_ids=["702"], platform_post_id="702")
    db.commit()
    kept = mock_http.delete(X_TWEET.format("702")).mock(
        return_value=httpx.Response(200, json={"data": {"deleted": True}})
    )
    gone = mock_http.delete(X_TWEET.format("701")).mock(
        return_value=httpx.Response(200, json={"data": {"deleted": True}})
    )

    items = client.post(
        f"/api/posts/{post.id}/delete-from-platform",
        json={"delivery_ids": [str(first.id)]},
        headers=auth_headers(user),
    ).json()["deliveries"]

    assert gone.call_count == 1
    assert kept.call_count == 0
    assert {i["delivery_id"]: i["status"] for i in items}[str(first.id)] == "deleted"
    assert sorted(i["status"] for i in items) == ["deleted", "published"]


def test_a_delete_naming_nothing_is_refused(client, db, user):
    post, _row = _published(db, user, make_x_connection(db, user), ["801"])
    res = client.post(f"/api/posts/{post.id}/delete-from-platform", json={}, headers=auth_headers(user))
    assert res.status_code == 422


def test_another_users_post_is_404(client, db, user):
    conn = make_x_connection(db, user)
    post, _row = _published(db, user, conn, ["701"])
    stranger = make_user(db)
    db.commit()

    assert _delete(client, stranger, post.id, conn).status_code == 404
    got = client.get(f"/api/posts/{post.id}/platform-deletions", headers=auth_headers(stranger))
    assert got.status_code == 404


def test_web_only_no_mcp_tool_and_no_public_api_route(fastapi_app):
    from app.mcp.registry import TOOL_MANIFEST

    assert not [name for name in TOOL_MANIFEST if "delete" in name and "platform" in name]
    paths = [getattr(r, "path", "") for r in fastapi_app.routes]
    matching = [p for p in paths if "delete-from-platform" in p or "platform-deletions" in p]
    assert matching and all(p.startswith("/api/posts/") for p in matching)


async def test_threads_connect_records_the_scopes_it_asked(db, user, monkeypatch):
    """So the delete capability can flip per account once threads_delete is asked."""
    from fastapi import BackgroundTasks

    from app.services.connectors import lifecycle
    from app.services.connectors.threads_oauth import THREADS_SCOPES

    async def _exchange(code):
        return {"access_token": "tok", "expires_in": 3600, "profile": {"id": "th-scopes-1", "username": "u"}}

    monkeypatch.setattr(lifecycle, "_consume_threads_state", lambda user_id, state: None)
    monkeypatch.setattr(lifecycle, "exchange_threads_token", _exchange)

    conn = await lifecycle.connect_threads(db, user.id, "code", BackgroundTasks(), state="s")

    assert conn.granted_scopes.split() == list(THREADS_SCOPES)
    from app.services.networks.registry import get_provider

    assert get_provider("threads").capability_state(conn, "delete") == "not_available_yet"


def test_threads_delete_per_account_once_meta_grants_it():
    from dataclasses import replace
    from types import SimpleNamespace

    from app.services.networks.threads import ThreadsProvider

    granted = ThreadsProvider()
    granted.capabilities = replace(granted.capabilities, delete="available")
    assert granted.capability_state(SimpleNamespace(granted_scopes="threads_basic threads_delete"), "delete") == "available"
    assert granted.capability_state(SimpleNamespace(granted_scopes="threads_basic"), "delete") == "needs_reconnect"
    assert granted.capability_state(SimpleNamespace(granted_scopes=None), "delete") == "needs_reconnect"
