"""A paused network refuses a NEW automatic delivery with 409 ``network_paused``
before any credential check, token refresh or provider probe: a
paused network never reads as a reconnect. An automatic delivery already accepted
that only moves keeps its admission (``registry.require_publishing_enabled``).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import schedule_token_check
from app.services.networks.registry import PROVIDERS
from tests.factories import auth_headers, make_threads_connection, make_user, make_x_connection

SCHEDULED = "/api/v1/scheduled-posts"


@pytest.fixture()
def owner(db: Session):
    # Admins skip the credit gate, so a refusal here is the admission's.
    return make_user(db, is_admin=True)


@pytest.fixture()
def post(db: Session, owner) -> Post:
    row = Post(id=uuid.uuid4(), user_id=owner.id, content="paused network", status="draft")
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def calls(monkeypatch):
    """Every refresh and probe the schedule check makes (none reaches a provider)."""
    made: list = []

    async def refresh(db, connection):
        made.append(("refresh", connection.platform))
        return None

    async def probe(connection_id, token):
        made.append(("probe", connection_id))
        return "live"

    monkeypatch.setattr(schedule_token_check, "_refresh_if_due", refresh)
    monkeypatch.setattr(schedule_token_check, "_probe_threads", probe)
    monkeypatch.setattr(schedule_token_check, "_recently_proven", lambda cid: False)
    monkeypatch.setattr(schedule_token_check, "_remember_live", lambda cid: None)
    return made


def _pause(monkeypatch, platform: str) -> None:
    monkeypatch.setattr(PROVIDERS[platform], "paused", True)


def _code(response) -> str | None:
    body = response.json()
    detail = body.get("detail")
    return body.get("code") or (detail.get("code") if isinstance(detail, dict) else None)


def _when(hours: int = 2) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _row(db, owner, post, connection, *, mode: str, status: str = "pending") -> ScheduledPost:
    row = ScheduledPost(
        post_id=post.id, social_connection_id=connection.id, user_id=owner.id,
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=3), status=status, mode=mode,
    )
    db.add(row)
    db.commit()
    return row


def test_create_on_a_paused_network_refuses_before_the_reconnect_check(client, db, owner, post, calls, monkeypatch):
    _pause(monkeypatch, "threads")
    connection = make_threads_connection(db, owner, token_status="revoked")
    db.commit()

    response = client.post(f"{SCHEDULED}/", headers=auth_headers(owner), json={
        "post_id": str(post.id), "mode": "auto",
        "entries": [{"social_connection_id": str(connection.id), "scheduled_at": _when()}],
    })

    assert response.status_code == 409, response.text
    assert _code(response) == "network_paused"  # never reconnect_required
    assert calls == []
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 0


def test_plan_on_a_paused_x_refuses_before_the_x_reauth_gate(client, db, owner, post, calls, monkeypatch):
    _pause(monkeypatch, "x")
    connection = make_x_connection(db, owner, auth_version="oauth1")
    db.commit()

    response = client.put(f"{SCHEDULED}/plans/{post.id}", headers=auth_headers(owner), json={
        "create": [{"social_connection_id": str(connection.id), "scheduled_at": _when(), "mode": "auto"}],
        "update": [], "remove_ids": [],
    })

    assert response.status_code == 409, response.text
    assert _code(response) == "network_paused"  # never x_reauth_required
    assert calls == []


def test_patch_flipping_a_reminder_to_auto_on_a_paused_network_makes_no_probe(client, db, owner, post, calls, monkeypatch):
    _pause(monkeypatch, "threads")
    connection = make_threads_connection(db, owner, token_status="revoked")
    row = _row(db, owner, post, connection, mode="reminder")

    response = client.patch(f"{SCHEDULED}/{row.id}", headers=auth_headers(owner), json={"mode": "auto"})

    assert response.status_code == 409, response.text
    assert _code(response) == "network_paused"
    assert calls == []
    db.expire_all()
    assert db.get(ScheduledPost, row.id).mode == "reminder"


def test_an_accepted_auto_delivery_only_moving_keeps_its_admission(client, db, owner, post, calls, monkeypatch):
    _pause(monkeypatch, "threads")
    connection = make_threads_connection(db, owner)
    row = _row(db, owner, post, connection, mode="auto")

    moved = client.patch(f"{SCHEDULED}/{row.id}", headers=auth_headers(owner), json={"scheduled_at": _when(5)})
    assert moved.status_code == 200, moved.text
    planned = client.put(f"{SCHEDULED}/plans/{post.id}", headers=auth_headers(owner), json={
        "create": [], "update": [{"scheduled_post_id": str(row.id), "scheduled_at": _when(6)}], "remove_ids": [],
    })
    assert planned.status_code == 200, planned.text
    # Its credentials are still checked as before: the paused network did not refuse it.
    assert ("refresh", "threads") in calls


def test_plan_classifies_a_revived_row_as_new_and_a_pending_auto_row_as_retimed(db, owner, post):
    from types import SimpleNamespace

    moving = make_threads_connection(db, owner)
    reviving = make_threads_connection(db, owner)
    flipping = make_threads_connection(db, owner)
    pending = _row(db, owner, post, moving, mode="auto")
    failed = _row(db, owner, post, reviving, mode="auto", status="failed")
    reminder = _row(db, owner, post, flipping, mode="reminder")
    at = datetime.now(timezone.utc) + timedelta(hours=4)
    body = SimpleNamespace(create=[], update=[
        SimpleNamespace(scheduled_post_id=pending.id, scheduled_at=at, mode=None),
        SimpleNamespace(scheduled_post_id=failed.id, scheduled_at=at, mode=None),
        SimpleNamespace(scheduled_post_id=reminder.id, scheduled_at=None, mode="auto"),
    ])

    connections, retimed = schedule_token_check.plan_auto_connections(db, owner, post.id, body)

    assert {c.id for c in connections} == {moving.id, reviving.id, flipping.id}
    assert retimed == {moving.id}


def test_publish_now_of_a_reminder_on_a_paused_network_refuses_before_the_reconnect_check(
    client, db, owner, post, monkeypatch,
):
    _pause(monkeypatch, "threads")
    connection = make_threads_connection(db, owner, token_status="revoked")
    row = _row(db, owner, post, connection, mode="reminder")

    response = client.post(f"{SCHEDULED}/{row.id}/publish-now", headers=auth_headers(owner))

    assert response.status_code == 409, response.text
    assert _code(response) == "network_paused"


def test_a_direct_publish_to_a_paused_x_refuses_before_the_x_reauth_gate(client, db, owner, post, monkeypatch):
    _pause(monkeypatch, "x")
    connection = make_x_connection(db, owner, auth_version="oauth1")
    db.commit()

    response = client.post("/api/publish-tasks/", headers=auth_headers(owner), json={
        "post_id": str(post.id), "connection_id": str(connection.id), "text": "hi", "platform": "x",
    })

    assert response.status_code == 409, response.text
    assert _code(response) == "network_paused"
