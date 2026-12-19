"""Fixtures and helpers the publish and schedule tool tests share.

Both files drive the same funded X-only user — publish through the two-step
handshake, schedule in one call —
so the fixtures live here rather than twice — the split that produced them was
for the 500-line cap, not because the setup differs.

Import the fixtures by name (``noqa: F401``); pytest finds them through the
importing module's namespace, which is how ``fake_redis`` is already used here.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.unit.mcp._caller import as_caller


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


@pytest.fixture()
def dispatched(monkeypatch) -> list[str]:
    """``publish_post_task.delay`` recorded instead of queued.

    Returns the ``publish_task_id`` of every delivery handed to Celery, which is
    what the assertions below mean by "one delivery went out". The stand-in
    carries an ``.id`` because the dispatch writes it back as
    ``celery_task_id`` — the same shape the route tests use.
    """
    sent: list[str] = []

    def fake_delay(**kwargs):
        sent.append(kwargs["publish_task_id"])
        return SimpleNamespace(id=f"celery-{len(sent)}")

    monkeypatch.setattr(
        "app.tasks.publisher.publish_post_task.delay", fake_delay
    )
    return sent


@pytest.fixture()
def solo(db, monkeypatch):
    """A user with one X account, credits to spend, connected as an MCP caller."""
    user = make_user(db)
    # Publishing is metered (one plan, `publish_credit_cost` per delivery), so
    # without a balance every preflight below would fail on the credit gate.
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me"
    )
    grant_id = as_caller(monkeypatch, db, user)
    return user, connection, grant_id


def _soon(minutes: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


async def _token(post) -> str:
    """A spendable publish-now token (the only kind a post action mints since)."""
    from app.mcp.tools_publish import preflight_publish

    body = await preflight_publish(post_id=str(post.id))
    assert body["ok"] is True, body["issues"]
    if "approval_url" not in body:
        # Default mode (`users.mcp_require_browser_approval` off): the record is
        # stored approved via chat, so the token is spendable as returned.
        assert body["approval_required"] is False, body
        assert body["approval_status"] == "needs_chat_yes", body
        assert "approved_via" not in body, body
        return body["confirmation_token"]
    # Browser mode: the dispatch follows a separate human decision.
    # Pending/denied/auth-isolation cases live in test_mcp_approval_security.py.
    from urllib.parse import parse_qs, urlparse
    from sqlalchemy.orm import object_session
    from app.models.user import User
    from app.services.mcp_approvals import decide_approval

    proposal_id = parse_qs(urlparse(body["approval_url"]).query)["proposal"][0]
    db = object_session(post)
    user = db.get(User, post.user_id)
    approved = decide_approval(db, user, proposal_id, allow=True)
    assert approved["state"] == "approved", approved
    return body["confirmation_token"]
