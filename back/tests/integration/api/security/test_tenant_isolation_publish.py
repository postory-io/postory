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

import copy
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


def test_every_session_route_on_a_foreign_session_is_404_and_changes_nothing(
    client, as_user, db, second_user, adk_sessions, monkeypatch
):
    from tests.support.turns import record_turns

    dispatched = record_turns(monkeypatch)
    session_id = str(uuid.uuid4())
    state = {
        "posts": [{"id": "p1", "post": "B's draft"}],
        "archived_posts": [{"id": "p1", "post": "B's archived draft"}],
    }
    theirs = adk_sessions.seed(owner=second_user, session_id=session_id, state=copy.deepcopy(state))

    for label, method, suffix, body in FOREIGN_SESSION_ROUTES:
        response = client.request(
            method, f"/api/sessions/{session_id}{suffix}", headers=as_user, json=body
        )
        assert response.status_code == 404, label

    assert dispatched == []
    assert adk_sessions._sessions[(str(second_user.id), session_id)] is theirs
    assert theirs.state == state


# --------------------------------------------------------------------------- #
# social connections (accounts)
# --------------------------------------------------------------------------- #
ACCOUNT_ROUTES = [
    ("get_settings", "GET", "/settings", None),
    ("update_settings", "PUT", "/settings", {"bio_override": "pwned", "writer_instructions": "pwned"}),
    ("disconnect", "DELETE", "", None),
    ("detail", "GET", "/detail", None),
]


def test_every_accounts_route_on_a_foreign_connection_is_404_and_leaves_it_whole(
    client, as_user, db, second_user
):
    foreign_connection = make_x_connection(db, second_user, access_token="B-secret-token", writer_instructions="b-original")
    connection_id = foreign_connection.id

    for label, method, suffix, body in ACCOUNT_ROUTES:
        response = client.request(
            method, f"/api/accounts/{connection_id}{suffix}", headers=as_user, json=body
        )
        assert response.status_code == 404, label

    db.expire_all()
    survivor = (
        db.query(SocialConnection).filter(SocialConnection.id == connection_id).first()
    )
    assert survivor is not None
    assert (survivor.access_token, survivor.bio_override, survivor.writer_instructions) == (
        "B-secret-token", None, "b-original")


# --------------------------------------------------------------------------- #
# direct publish with a foreign post_id ("attach B's media to A's tweet")
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("platform", ["x", "threads", "bluesky"])
def test_publish_with_a_foreign_post_id_is_404_and_never_calls_the_platform(
    client, as_user, db, user, second_user, mock_http, platform
):
    platform_api = mock_http.route()
    make = {"x": make_x_connection, "threads": make_threads_connection, "bluesky": make_bluesky_connection}[platform]
    # A comfortably-future expiry short-circuits Bluesky's lazy token refresh, which
    # would otherwise reach the PDS before the ownership check runs.
    own_connection = make(db, user, token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    foreign_post = make_post(db, second_user)

    response = client.post(
        f"/api/accounts/{platform}/publish",
        headers=as_user,
        json={
            "text": "hello",
            "connection_id": str(own_connection.id),
            "post_id": str(foreign_post.id),
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Post not found"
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


def test_publish_task_with_foreign_connection_is_404_and_queues_nothing(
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
    assert publish_dispatches == []
    assert db.query(PublishTask).count() == 0


def test_publish_task_with_foreign_post_is_404_and_queues_nothing(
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
    assert publish_dispatches == []
    assert db.query(PublishTask).count() == 0


def test_publish_batch_with_foreign_post_is_404_and_queues_nothing(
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
    assert publish_dispatches == []
    assert db.query(PublishTask).count() == 0


def test_publish_batch_with_foreign_connection_is_404_and_queues_nothing(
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
    assert publish_dispatches == []
    assert db.query(PublishTask).count() == 0
