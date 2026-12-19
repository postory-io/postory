"""Tenant isolation on the chat-session, accounts and publish surfaces.

Every test here is a genuine peer tenant: `user` (A) is the caller, `second_user` (B)
owns the row. B is never the admin — three code paths deliberately let admins read
across tenants, which would silently invert the assertion.

The expected denial is **404, never 403**: a 403 on a resource the caller does not own
confirms the id exists, which is the enumeration oracle these routes must not become.

Two families of assertion appear throughout, and the second is the one that matters:

* the status code, and
* the state of B's row afterwards. A route that returns 404 *after* mutating (a
  disconnect dropping B's connection, a publish reaching the platform, a task row
  landing in the queue) is still a breach, and the status code alone would never
  catch it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.services.publish import session_direct as publish_tasks_routes
from app.models.publish_task import PublishTask
from app.models.social_connection import SocialConnection
from app.services import adk_session
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_threads_connection,
    make_x_connection,
)


# --------------------------------------------------------------------------- #
# ADK chat sessions
# --------------------------------------------------------------------------- #
class _FakeAdkSession:
    def __init__(self, session_id: str, state: dict):
        self.id = session_id
        self.state = state
        self.events: list = []


class _FakeAdkSessionService:
    """In-memory stand-in for ADK's ``DatabaseSessionService``.

    ADK keys every session on ``(app_name, user_id, session_id)`` and returns ``None``
    for a lookup carrying the wrong ``user_id``. That composite key IS the tenant
    boundary all eight session routes rely on, so the fake reproduces exactly that and
    nothing else — no network, no ADK-managed tables (they are not in the Alembic
    chain, so they do not exist in the test database).
    """

    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], _FakeAdkSession] = {}

    def seed(self, *, owner, session_id: str, state: dict | None = None) -> _FakeAdkSession:
        session = _FakeAdkSession(session_id, dict(state or {}))
        self._sessions[(str(owner.id), session_id)] = session
        return session

    async def get_session(self, *, app_name, user_id, session_id, config=None):
        return self._sessions.get((str(user_id), session_id))

    async def delete_session(self, *, app_name, user_id, session_id):
        self._sessions.pop((str(user_id), session_id), None)


@pytest.fixture()
def adk_sessions(monkeypatch):
    """Point `app.services.adk_session` at the in-memory service for this test."""
    service = _FakeAdkSessionService()
    monkeypatch.setattr(adk_session, "get_session_service", lambda: service)
    return service


# The eight routes that resolve a session through `get_session(current_user.id, ...)`.
FOREIGN_SESSION_ROUTES = [
    ("get_session", "GET", "", None),
    ("delete_session", "DELETE", "", None),
    ("send_message", "POST", "/messages", {"message": "show me the transcript"}),
    ("select_post", "POST", "/select-post", {"post_id": "p1"}),
    ("update_post", "PUT", "/posts/p1", {"post": "edited"}),
    ("delete_post", "DELETE", "/posts/p1", None),
    ("restore_post", "POST", "/posts/p1/restore", None),
    ("delete_archived_post", "DELETE", "/posts/p1/archived", None),
]


@pytest.mark.parametrize(
    "method, suffix, body",
    [route[1:] for route in FOREIGN_SESSION_ROUTES],
    ids=[route[0] for route in FOREIGN_SESSION_ROUTES],
)
def test_session_route_on_foreign_session_returns_404(
    client, as_user, db, second_user, adk_sessions, method, suffix, body
):
    session_id = str(uuid.uuid4())
    adk_sessions.seed(
        owner=second_user,
        session_id=session_id,
        state={
            "posts": [{"id": "p1", "post": "B's draft"}],
            "archived_posts": [{"id": "p1", "post": "B's archived draft"}],
        },
    )

    response = client.request(
        method, f"/api/sessions/{session_id}{suffix}", headers=as_user, json=body
    )

    assert response.status_code == 404


def test_send_message_to_foreign_session_dispatches_no_agent_task(
    client, as_user, db, second_user, adk_sessions, monkeypatch
):
    from tests.support.turns import record_turns

    dispatched = record_turns(monkeypatch)
    session_id = str(uuid.uuid4())
    adk_sessions.seed(owner=second_user, session_id=session_id)

    client.post(
        f"/api/sessions/{session_id}/messages",
        headers=as_user,
        json={"message": "continue B's chat"},
    )

    assert dispatched == []


# --------------------------------------------------------------------------- #
# social connections (accounts)
# --------------------------------------------------------------------------- #
ACCOUNT_ROUTES = [
    ("get_settings", "GET", "/settings", None),
    ("update_settings", "PUT", "/settings", {"bio_override": "pwned"}),
    ("disconnect", "DELETE", "", None),
    ("detail", "GET", "/detail", None),
]


@pytest.mark.parametrize(
    "method, suffix, body",
    [route[1:] for route in ACCOUNT_ROUTES],
    ids=[route[0] for route in ACCOUNT_ROUTES],
)
def test_accounts_route_on_foreign_connection_returns_404(
    client, as_user, db, second_user, method, suffix, body
):
    foreign_connection = make_x_connection(db, second_user)

    response = client.request(
        method,
        f"/api/accounts/{foreign_connection.id}{suffix}",
        headers=as_user,
        json=body,
    )

    assert response.status_code == 404


def test_foreign_connection_survives_every_accounts_route(
    client, as_user, db, second_user
):
    foreign_connection = make_x_connection(db, second_user, access_token="B-secret-token")
    connection_id = foreign_connection.id

    for _label, method, suffix, body in ACCOUNT_ROUTES:
        client.request(
            method, f"/api/accounts/{connection_id}{suffix}", headers=as_user, json=body
        )

    db.expire_all()
    survivor = (
        db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
    )
    assert survivor is not None
    assert survivor.access_token == "B-secret-token"


# --------------------------------------------------------------------------- #
# direct publish with a foreign post_id ("attach B's media to A's tweet")
# --------------------------------------------------------------------------- #
def test_x_publish_with_foreign_post_id_returns_404(
    client, as_user, db, user, second_user
):
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    response = client.post(
        "/api/accounts/x/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Post not found"


def test_x_publish_with_foreign_post_id_never_calls_the_platform(
    client, as_user, db, user, second_user, mock_http
):
    platform_api = mock_http.route()
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    client.post(
        "/api/accounts/x/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert platform_api.call_count == 0


def test_threads_publish_with_foreign_post_id_returns_404(
    client, as_user, db, user, second_user
):
    own_connection = make_threads_connection(db, user)
    foreign_post = make_post(db, second_user)

    response = client.post(
        "/api/accounts/threads/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Post not found"


def test_threads_publish_with_foreign_post_id_never_calls_the_platform(
    client, as_user, db, user, second_user, mock_http
):
    platform_api = mock_http.route()
    own_connection = make_threads_connection(db, user)
    foreign_post = make_post(db, second_user)

    client.post(
        "/api/accounts/threads/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert platform_api.call_count == 0


def test_bluesky_publish_with_foreign_post_id_returns_404(
    client, as_user, db, user, second_user
):
    # A comfortably-future expiry short-circuits the lazy token refresh, which
    # would otherwise reach the PDS before the ownership check runs.
    own_connection = make_bluesky_connection(
        db, user, token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
    )
    foreign_post = make_post(db, second_user)

    response = client.post(
        "/api/accounts/bluesky/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Post not found"


def test_bluesky_publish_with_foreign_post_id_never_calls_the_platform(
    client, as_user, db, user, second_user, mock_http
):
    platform_api = mock_http.route()
    own_connection = make_bluesky_connection(
        db, user, token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
    )
    foreign_post = make_post(db, second_user)

    client.post(
        "/api/accounts/bluesky/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert platform_api.call_count == 0


# --------------------------------------------------------------------------- #
# background publish tasks
# --------------------------------------------------------------------------- #
@pytest.fixture()
def publish_dispatches(monkeypatch) -> list:
    """Record every `publish_post_task.delay` instead of hitting the broker."""
    calls: list = []

    def _delay(*args, **kwargs):
        calls.append(kwargs)
        raise AssertionError("publish_post_task.delay must not be reached")

    monkeypatch.setattr(publish_tasks_routes.publish_post_task, "delay", _delay)
    return calls


def test_publish_task_with_foreign_connection_returns_404(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_post = make_post(db, user)
    foreign_connection = make_x_connection(db, second_user)

    response = client.post(
        "/api/publish-tasks/",
        headers=as_user,
        json={
            "post_id": str(own_post.id),
            "connection_id": str(foreign_connection.id),
            "text": "hello",
            "platform": "x",
        },
    )

    assert response.status_code == 404


def test_publish_task_with_foreign_post_returns_404(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    response = client.post(
        "/api/publish-tasks/",
        headers=as_user,
        json={
            "post_id": str(foreign_post.id),
            "connection_id": str(own_connection.id),
            "text": "hello",
            "platform": "x",
        },
    )

    assert response.status_code == 404


def test_publish_task_with_foreign_post_dispatches_nothing(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    client.post(
        "/api/publish-tasks/",
        headers=as_user,
        json={
            "post_id": str(foreign_post.id),
            "connection_id": str(own_connection.id),
            "text": "hello",
            "platform": "x",
        },
    )

    assert publish_dispatches == []


def test_publish_task_with_foreign_post_creates_no_task_row(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    client.post(
        "/api/publish-tasks/",
        headers=as_user,
        json={
            "post_id": str(foreign_post.id),
            "connection_id": str(own_connection.id),
            "text": "hello",
            "platform": "x",
        },
    )

    assert db.query(PublishTask).count() == 0


def test_publish_batch_with_foreign_post_returns_404(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_connection = make_x_connection(db, user)
    foreign_post = make_post(db, second_user)

    response = client.post(
        "/api/publish-tasks/batch",
        headers=as_user,
        json={
            "post_id": str(foreign_post.id),
            "connection_ids": [str(own_connection.id)],
        },
    )

    assert response.status_code == 404


def test_publish_batch_with_foreign_connection_returns_404(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_post = make_post(db, user)
    foreign_connection = make_x_connection(db, second_user)

    response = client.post(
        "/api/publish-tasks/batch",
        headers=as_user,
        json={
            "post_id": str(own_post.id),
            "connection_ids": [str(foreign_connection.id)],
        },
    )

    assert response.status_code == 404


def test_publish_batch_with_foreign_connection_creates_no_task_row(
    client, as_user, db, user, second_user, publish_dispatches
):
    own_post = make_post(db, user)
    foreign_connection = make_x_connection(db, second_user)

    client.post(
        "/api/publish-tasks/batch",
        headers=as_user,
        json={
            "post_id": str(own_post.id),
            "connection_ids": [str(foreign_connection.id)],
        },
    )

    assert db.query(PublishTask).count() == 0
