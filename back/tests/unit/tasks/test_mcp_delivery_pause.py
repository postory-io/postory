"""An AI-queued delivery refused because the owner paused AI access says so.

Pausing is not revoking: the app keeps its permissions, so neither the skipped
row, its notification nor a publish the pause interrupts may say the app lost
permission or that the account needs reconnecting. A revoke keeps its own
wording ("AI app access revoked/paused") — and, since it is equally not a
reason to reconnect X, it no longer takes the publisher's auth branch either
(``tests/test_publish_reconnect_marking.py``).

**Both pauses, everywhere.** Since Wave 4-B a user can pause ONE app
(``mcp_oauth_grants.paused_at``) as well as all of them
(``users.mcp_access_paused_at``). They make the same promise, so every test here
runs against both: ``grant_denial`` answers ``"paused"`` for either, and that is
the whole reason ``tasks/publisher/`` needed no branch of its own. A twin that
went green only for the account-wide column would be the bug.
"""
from datetime import datetime, timezone

import pytest

from app.models.mcp_oauth import McpOAuthGrant
from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.services.publish.mcp_authorization import (
    MCP_ACCESS_PAUSED_ERROR,
    MCP_ACCESS_PAUSED_SKIPPED,
    mcp_delivery_error,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued
from tests.unit.tasks.test_publish_attempt_clock import platform  # noqa: F401

pytestmark = pytest.mark.db


#: The two ways to pause, by the column each one writes. Every test below is
#: parametrized over both — see the module docstring.
PAUSES = ["account", "app"]


def _pause(db, user_id, grant_id=None, *, scope="account"):
    """Pause all of the user's apps, or just this one."""
    now = datetime.now(timezone.utc)
    if scope == "account":
        db.query(User).filter(User.id == user_id).update(
            {User.mcp_access_paused_at: now})
    else:
        db.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).update(
            {McpOAuthGrant.paused_at: now})
    db.commit()


def _revoke(db, grant_id):
    db.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).update(
        {McpOAuthGrant.revoked_at: datetime.now(timezone.utc)})
    db.commit()


def test_the_skipped_sentence_is_true_for_one_paused_app_too():
    """``grant_denial`` answers ``"paused"`` for a single paused app as well as
    for the account-wide switch, so the sentence the skipped row carries may not
    claim the whole account was paused — the user's other apps kept working."""
    assert MCP_ACCESS_PAUSED_SKIPPED == (
        "Skipped: AI access was paused when this post was due."
    )
    assert MCP_ACCESS_PAUSED_ERROR == (
        "Stopped: AI access was paused before this post finished publishing."
    )
    # The same sentence reaches the user a third way, as the body of the
    # "not published" notification (`publish/notify.notify_mcp_schedule_skipped`).
    for sentence in (MCP_ACCESS_PAUSED_SKIPPED, MCP_ACCESS_PAUSED_ERROR):
        assert "your Postory account" not in sentence


@pytest.mark.parametrize("scope", PAUSES)
def test_a_pause_alone_is_told_apart_from_a_revoke(db, solo, scope):
    user, _, grant = solo
    _, row = queued(db, solo, scheduled=True)
    _pause(db, user.id, grant, scope=scope)
    assert mcp_delivery_error(db, row) == MCP_ACCESS_PAUSED_ERROR
    # Paused AND revoked: resuming would not restore it, so it is a revoke.
    _revoke(db, grant)
    assert mcp_delivery_error(db, row) == "AI app access revoked/paused"


@pytest.mark.parametrize("change", ["pause", "app_pause", "revoke"])
def test_a_skipped_scheduled_delivery_names_its_reason(db, solo, fake_redis, platform, change):
    from app.tasks.publisher import publish_scheduled_post

    user, _, grant = solo
    _, row = queued(db, solo, scheduled=True)
    row.status = "publishing"
    db.commit()
    if change == "revoke":
        _revoke(db, grant)
    else:
        _pause(db, user.id, grant,
               scope="account" if change == "pause" else "app")

    publish_scheduled_post.apply(args=[str(row.id)])

    db.expire_all()
    stored = db.get(ScheduledPost, row.id)
    assert platform == []
    assert stored.status == "skipped"
    (note,) = db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "mcp_schedule_skipped").all()
    if change in ("pause", "app_pause"):
        assert stored.last_error == MCP_ACCESS_PAUSED_SKIPPED
        assert "paused" in note.body and "permission" not in note.body
    else:
        assert stored.last_error == "AI app access revoked/paused"
        assert "no longer has permission" in note.body


@pytest.mark.parametrize("scope", PAUSES)
def test_a_pause_mid_thread_fails_without_telling_the_user_to_reconnect(
    db, solo, fake_redis, platform, monkeypatch, scope
):
    from app.tasks.publisher import publish_scheduled_post

    user, _, grant = solo
    _, row = queued(db, solo, scheduled=True, parts=[{"text": t, "media_ids": []} for t in ("One", "Two")])
    row.status = "publishing"
    db.commit()
    calls = []

    async def publish(**kwargs):
        calls.append(kwargs["text"])
        _pause(kwargs["db"], user.id, grant, scope=scope)
        return {"tweet_id": "one", "permalink": "https://x.com/me/status/one"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", publish)
    alerts = []
    monkeypatch.setattr("app.services.publish_failure_alert.notify_publish_failure",
                        lambda *a, **kw: alerts.append(kw))
    publish_scheduled_post.apply(args=[str(row.id)])

    db.expire_all()
    stored = db.get(ScheduledPost, row.id)
    assert calls == ["One"]
    # A live part ends the chain with what went out.
    assert stored.status == "published"
    assert stored.published_part_count == 1
    assert stored.last_error == MCP_ACCESS_PAUSED_ERROR
    assert "reconnect" not in stored.last_error
    # Told by its code, on every surface (list_scheduled, the calendar, the bell).
    assert stored.failure_code == "ai_app_not_authorized"
    assert [(a["failure_code"], a["published_part_count"], a["part_count"], a["dedup_key"]) for a in alerts] == [
        ("ai_app_not_authorized", 1, 2, f"scheduled_post:{row.id}"),
    ]
    assert not db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "mcp_publish").count()


@pytest.mark.parametrize(("grant_kind", "skipped", "revoked", "cancelled"), [
    ("api_key", "Skipped: API access was paused when this post was due.",
     "API key access revoked/paused", "API key revoked before this delivery went out."),
])
def test_a_key_delivery_names_the_key_not_an_ai_app(
    db, solo, grant_kind, skipped, revoked, cancelled
):
    """A ``pst_`` key is no AI app: the row's sentence names it, as
    its "not published" notification does (``notify_mcp_schedule_skipped``)."""
    from app.services.publish.mcp_authorization import grant_client_kind, paused_skipped_error
    from app.services.publish.mcp_cancel import cancel_reason

    user, _, grant = solo
    db.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant).update({McpOAuthGrant.kind: grant_kind})
    db.commit()
    db.info.pop("_mcp_grant_identities", None)  # the identity cache of the session
    _, row = queued(db, solo, scheduled=True)

    assert grant_client_kind(db, grant) == grant_kind
    assert paused_skipped_error(grant_kind) == skipped
    _pause(db, user.id, grant, scope="app")
    assert "AI" not in mcp_delivery_error(db, row)
    _revoke(db, grant)
    assert mcp_delivery_error(db, row) == revoked
    assert cancel_reason(db, grant, "user") == cancelled
    # An AI app keeps its words.
    assert paused_skipped_error(None) == MCP_ACCESS_PAUSED_SKIPPED
