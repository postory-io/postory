"""Who gets written off when a delivery fails on "authorization".

Two opposite mistakes, one file:

* **A dead X grant must mark the account.** When X rejects the *refresh* token
  at the OAuth endpoint (``invalid_request`` / "Value passed for the token was
  invalid"), ``token_refresh._refresh_x_under_row_lock`` classifies it
  ``x_refresh_grant_dead`` and the delivery fails with "Authentication failed —
  reconnect your X account". That path writes ``token_status='expired'``; this
  covers the chain end to end: the mark lands, ``connection_needs_reconnect`` flips, and the next
  ``preflight`` refuses with ``reconnect_required`` instead of answering ok and
  sending the agent back into the same failure.

* **Our own refusal of an AI-app delivery must NOT.** ``require_mcp_delivery``
  raises a 403 without ever touching the X token — the grant was revoked, the
  approved price moved, the owner paused access. A revoke must not take the
  platform-auth branch and tell the user to reconnect an X account that is not
  the problem (``tasks/publisher/failures.py``).

A transient failure marks nothing either way: rate limits and outages are not
evidence about a grant.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued
from tests.unit.tasks.test_publish_attempt_clock import platform  # noqa: F401

pytestmark = pytest.mark.db


def _stale(db, user, **kw):
    """An X connection whose access token has lapsed — the refresh runs."""
    return make_x_connection(
        db,
        user,
        token_status="valid",
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        **kw,
    )


# ─── X: the grant really is dead ─────────────────────────────────────────────


async def test_a_dead_x_refresh_token_marks_the_account_and_preflight_then_refuses(
    db, user, monkeypatch, fake_redis
):
    """The prod failure, end to end: refresh rejected → account written off →
    the next preflight refuses with the reconnect issue rather than ok."""
    from app.services import token_refresh, x_connector_publish
    from app.services.delivery_rearm import connection_needs_reconnect
    from app.services.publish.preflight import preflight

    conn = _stale(db, user)
    post = make_post(db, user, content="hello", social_connection_id=conn.id)

    async def dead(connection_id, refresh_token):
        # What `refresh_x_token` returns once X rejected the token twice.
        return {"dead": True}

    monkeypatch.setattr(token_refresh, "refresh_x_token", dead)

    with pytest.raises(HTTPException) as excinfo:
        await x_connector_publish.publish_to_x(
            db=db, user_id=user.id, text="hello", connection_id=conn.id
        )

    # Ours, not X's: no publish call was ever made.
    assert excinfo.value.status_code == 403

    db.refresh(conn)
    assert conn.token_status == "expired"
    assert connection_needs_reconnect(conn) is True

    result = preflight(db, user, post, conn)
    assert result.ok is False
    issue = next(i for i in result.issues if i.code == "reconnect_required")
    assert issue.field == "connection_id"
    assert issue.exc.status_code == 409

    # The MCP surface turns that code into the link and the instruction — the
    # only thing that actually fixes it (`mcp/reconnect`).
    from app.mcp.reconnect import reconnect_for_codes

    action = reconnect_for_codes([i.code for i in result.issues])
    assert action["reconnect_url"]
    assert "Reconnect" in action["hint"]


async def test_a_rate_limited_publish_leaves_the_account_alone(
    db, user, monkeypatch, mock_http
):
    """429 is the platform throttling this post, not evidence about the grant:
    marking would refuse every other publish on the account at the connector
    boundary and fail the whole queue with a reconnect alert."""
    from app.services import x_connector_publish

    conn = make_x_connection(db, user, token_status="valid")

    async def _fresh(connection, session):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", _fresh)
    tweets = mock_http.post("https://api.x.com/2/tweets").respond(
        429, json={"title": "Too Many Requests"}
    )

    with pytest.raises(HTTPException) as excinfo:
        await x_connector_publish.publish_to_x(
            db=db, user_id=user.id, text="hello", connection_id=conn.id
        )

    assert tweets.called
    # 502 → the publisher retries it; an auth branch would not.
    assert excinfo.value.status_code == 502
    db.refresh(conn)
    assert conn.token_status == "valid"


# ─── MCP: our refusal is not the platform's ──────────────────────────────────


def _revoke(db, grant_id):
    from app.models.mcp_oauth import McpOAuthGrant

    db.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).update(
        {McpOAuthGrant.revoked_at: datetime.now(timezone.utc)}
    )
    db.commit()


def test_a_revoked_ai_app_mid_thread_never_says_reconnect(
    db, solo, fake_redis, platform, monkeypatch
):
    """The twin of ``test_a_pause_mid_thread_fails_without_telling_the_user_to
    _reconnect``: a revoke is a different sentence, but it is just as much NOT a
    reason to reconnect X. The account stays untouched."""
    from app.tasks.publisher import publish_scheduled_post
    from app.services.publish.mcp_authorization import MCP_ACCESS_DENIED_ERROR

    user, conn, grant = solo
    _, row = queued(
        db, solo, scheduled=True,
        parts=[{"text": t, "media_ids": []} for t in ("One", "Two")],
    )
    row.status = "publishing"
    db.commit()
    calls = []

    async def publish(**kwargs):
        calls.append(kwargs["text"])
        _revoke(kwargs["db"], grant)
        return {"tweet_id": "one", "permalink": "https://x.com/me/status/one"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", publish)
    publish_scheduled_post.apply(args=[str(row.id)])

    db.expire_all()
    stored = db.get(ScheduledPost, row.id)
    assert calls == ["One"]
    # The live part ends the chain: ``published`` with the
    # delivered prefix, never a failure or a reconnect.
    assert stored.status == "published"
    assert [part["text"] for part in stored.resolved_parts] == ["One"]
    assert stored.last_error == MCP_ACCESS_DENIED_ERROR
    assert "reconnect" not in stored.last_error.lower()
    db.refresh(conn)
    assert conn.token_status == "valid"


def test_a_revoked_ai_app_on_a_direct_publish_never_says_reconnect(
    db, solo, fake_redis, platform, monkeypatch
):
    """Same on the ``publish_draft`` path, where the wording was worse: the
    handler wrote "Authentication failed — reconnect your X account" verbatim
    into the publish modal, the bell row, Telegram and the email, and
    ``public_delivery_error`` then mapped it to ``RECONNECT_ERROR`` — which was
    what ``mcp/reconnect.reconnect_for_delivery`` handed a reconnect link for."""
    from app.models.publish_task import PublishTask
    from app.services.publish.error_summary import (
        RECONNECT_ERROR,
        public_delivery_error,
    )
    from app.services.publish.mcp_authorization import MCP_ACCESS_DENIED_ERROR
    from app.tasks.publisher import publish_post_task

    user, conn, grant = solo
    post, row = queued(db, solo)
    _revoke(db, grant)

    publish_post_task.apply(
        args=[str(user.id), str(post.id), "x", str(conn.id), "Approved"],
        kwargs={"publish_task_id": str(row.id)},
    )

    db.expire_all()
    stored = db.get(PublishTask, row.id)
    assert stored.status == "failed"
    assert stored.last_error == MCP_ACCESS_DENIED_ERROR
    assert "reconnect" not in (stored.last_error or "").lower()
    assert stored.failure_code == "ai_app_not_authorized"
    assert public_delivery_error(stored.failure_code, stored.last_error, stored.status) != RECONNECT_ERROR
    db.refresh(conn)
    assert conn.token_status == "valid"
