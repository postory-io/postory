"""Direct-publish routes `/api/accounts/{platform}/publish`.

These legacy synchronous publish endpoints are the ones that can double-post or
silently burn quota. Two invariants dominate: the direct-publish meter row is
written **exactly once on success and never on failure** (a failed publish must
not cost the user an allowance), and `require_connection_active` must fire
*before* the publish-cap check so a suspended account is refused for the right
reason. Metering is also strictly user-scoped.

Boundary: real router + DB. The platform publisher (`publish_to_threads` /
`publish_to_bluesky` / `publish_to_linkedin`) is patched at the connector facade for
the success/error paths; the ownership- and token-guard paths run the real
service (they refuse before any outbound HTTP, so respx sees nothing).
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.models.publish_task import PublishTask
from tests.factories import (
    auth_headers,
    make_connection,
    make_user,
    make_x_connection,
)
from tests.factories.credits import make_credit_purchase


def _funded_user(db):
    """Post-sunset the plan allowance is 0 — a bought pack pays the publish gate."""
    user = make_user(db)
    make_credit_purchase(db, user)
    return user


def _publish_tasks(db, user):
    return db.query(PublishTask).filter(PublishTask.user_id == user.id).all()


@pytest.fixture()
def _threads_publisher(monkeypatch):
    """Patch `publish_to_threads` at the connector facade; records calls."""
    calls: list[dict] = []

    async def _fake(*a, **kw):
        calls.append({"args": a, "kwargs": kw})
        return {"thread_id": "th-1", "permalink": "https://threads.net/t/1"}

    monkeypatch.setattr("app.services.connectors.publish_to_threads", _fake)
    return calls


# ─── Threads ─────────────────────────────────────────────────────────────────


def test_threads_publish_happy_writes_one_meter_row(client, db, _threads_publisher):
    """A successful publish writes exactly one success meter row for threads."""
    user = _funded_user(db)
    conn = make_x_connection(db, user, platform="threads", auth_version="oauth2")

    resp = client.post(
        "/api/accounts/threads/publish",
        json={"text": "hello", "connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    rows = _publish_tasks(db, user)
    assert len(rows) == 1
    assert rows[0].status == "success"
    assert rows[0].platform == "threads"
    assert len(_threads_publisher) == 1


def test_threads_publish_cross_tenant_connection_is_404(client, db):
    """Publishing to another user's connection → 404, nothing published, no meter row."""
    a = _funded_user(db)
    b = make_user(db)
    b_conn = make_x_connection(db, b, platform="threads", auth_version="oauth2")

    resp = client.post(
        "/api/accounts/threads/publish",
        json={"text": "x", "connection_id": str(b_conn.id)},
        headers=auth_headers(a),
    )
    assert resp.status_code == 404
    assert _publish_tasks(db, a) == []


def test_threads_publish_failure_writes_no_meter_row(client, db, monkeypatch):
    """A 502 from the publisher must not burn quota — no meter row."""
    user = _funded_user(db)
    conn = make_x_connection(db, user, platform="threads", auth_version="oauth2")

    async def _boom(*a, **kw):
        raise HTTPException(status_code=502, detail="Threads down")

    monkeypatch.setattr("app.services.connectors.publish_to_threads", _boom)
    resp = client.post(
        "/api/accounts/threads/publish",
        json={"text": "x", "connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 502
    assert _publish_tasks(db, user) == []


def test_threads_publish_session_only_post_meters_with_synthesized_id(client, db, _threads_publisher):
    """A session-only publish (post_id=None) still writes a meter row (NOT NULL satisfied)."""
    user = _funded_user(db)
    conn = make_x_connection(db, user, platform="threads", auth_version="oauth2")

    resp = client.post(
        "/api/accounts/threads/publish",
        json={"text": "x", "connection_id": str(conn.id)},  # no post_id
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    rows = _publish_tasks(db, user)
    assert len(rows) == 1
    assert rows[0].post_id is not None


# ─── Bluesky ─────────────────────────────────────────────────────────────────


def test_bluesky_publish_maps_uri_to_all_id_fields(client, db, monkeypatch):
    """Uri surfaces as uri == tweet_id (FE compat) and one bluesky meter row is written."""
    user = _funded_user(db)
    conn = make_x_connection(db, user, platform="bluesky", auth_version="atproto_oauth")

    async def _fake(*a, **kw):
        return {"uri": "at://did:plc:x/app.bsky.feed.post/abc", "permalink": "https://bsky.app/p/abc"}

    monkeypatch.setattr("app.services.bluesky_connector.publish_to_bluesky", _fake)
    resp = client.post(
        "/api/accounts/bluesky/publish",
        json={"text": "hi", "connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["uri"] == "at://did:plc:x/app.bsky.feed.post/abc"
    assert body["tweet_id"] == body["uri"]  # tweet_id falls back to uri
    rows = _publish_tasks(db, user)
    assert len(rows) == 1 and rows[0].platform == "bluesky"


def test_bluesky_publish_expired_token_is_403_without_meter(client, db):
    """An expired Bluesky token → 403 before any HTTP, and no meter row is written."""
    user = _funded_user(db)
    conn = make_x_connection(
        db, user, platform="bluesky", auth_version="atproto_oauth", token_status="expired"
    )

    resp = client.post(
        "/api/accounts/bluesky/publish",
        json={"text": "hi", "connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 403
    assert _publish_tasks(db, user) == []


# ─── LinkedIn + user scoping ─────────────────────────────────────────────────


def test_linkedin_publish_writes_linkedin_meter_row(client, db, monkeypatch):
    """The LinkedIn publish route (no connect-flag gate) meters a linkedin row on success."""
    user = _funded_user(db)
    conn = make_connection(db, user, platform="linkedin", auth_version="oauth2")

    async def _fake(*a, **kw):
        return {"post_id": "urn:li:share:1", "permalink": "https://linkedin.com/feed/update/urn:li:share:1"}

    monkeypatch.setattr("app.services.linkedin_connector.publish_to_linkedin", _fake)
    resp = client.post(
        "/api/accounts/linkedin/publish",
        json={"text": "hi", "connection_id": str(conn.id)},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200
    rows = _publish_tasks(db, user)
    assert len(rows) == 1 and rows[0].platform == "linkedin"


