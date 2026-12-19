"""Authorization and immutable audience survive queue delays and partial sends."""
from datetime import datetime, timezone

import pytest

from app.models.mcp_oauth import McpOAuthGrant
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.publish.mcp_authorization import mcp_delivery_allowed
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_publish_attempt_clock import platform, _run  # noqa: F401

pytestmark = pytest.mark.db


def queued(db, solo, *, scheduled=False, parts=None):
    from app.services.publish_credits import publish_cost

    user, conn, grant = solo
    post = make_post(db, user, content="Approved", social_connection_id=conn.id,
                     community_id="111", share_with_followers=False)
    factory = make_scheduled_post if scheduled else make_publish_task
    extra = {"parts_confirmed_at": datetime.now(timezone.utc)} if scheduled else {}
    row = factory(db, user, post=post, connection=conn, created_via="mcp",
                  mcp_grant_id=grant, mcp_grant_token_version=user.token_version or 0,
                  confirmed_settings={"community_id": "111", "share_with_followers": False, "credits_per_delivery": publish_cost(user)},
                  resolved_parts=parts or [{"text": "Approved", "media_ids": []}], **extra)
    db.commit()
    return post, row


@pytest.mark.parametrize("scheduled", [False, True])
@pytest.mark.parametrize("change", ["revoke", "pause", "version", "scope", "owner", "blocked", "unverified", "missing_grant", "legacy", "writes_off", "publish_off"])
def test_every_authority_change_stops_queued_deliveries(db, solo, monkeypatch, scheduled, change):
    from app.config import settings

    user, conn, grant_id = solo
    post, row = queued(db, solo, scheduled=scheduled)
    assert mcp_delivery_allowed(db, row)
    grant = db.get(McpOAuthGrant, grant_id)
    if change == "revoke": grant.revoked_at = datetime.now(timezone.utc)
    elif change == "pause": user.mcp_access_paused_at = datetime.now(timezone.utc)
    elif change == "version": user.token_version = (user.token_version or 0) + 1
    elif change == "scope": grant.scopes = ["postory:read"]
    elif change == "owner": grant.user_id = make_user(db).id
    elif change == "blocked": user.status = "banned"
    elif change == "unverified": user.is_email_verified = False
    elif change == "missing_grant": row.mcp_grant_id = None
    elif change == "legacy": row.confirmed_settings = None
    elif change == "writes_off": monkeypatch.setattr(settings, "mcp_writes_enabled", False)
    elif change == "publish_off": monkeypatch.setattr(settings, "mcp_publish_enabled", False)
    db.commit()
    assert not mcp_delivery_allowed(db, row)


def test_direct_worker_sends_frozen_audience_after_draft_edit(db, solo, fake_redis, platform):
    user, conn, _ = solo
    post, row = queued(db, solo)
    post.community_id = "999"
    post.share_with_followers = True
    post.per_connection_settings = {str(conn.id): {"community_id": "999", "share_with_followers": True}}
    db.commit()
    result = _run(user, conn, post, row)
    assert not result.failed(), result.result
    assert len(platform) == 1
    assert platform[0]["community_id"] == "111"
    assert platform[0]["share_with_followers"] is False
    assert platform[0]["text"] == "Approved"


@pytest.mark.parametrize("accounts_only", [False, True])
@pytest.mark.parametrize("change", ["none", "unrelated_account", "root"])
def test_chat_save_preserves_unchanged_queued_approval(db, solo, accounts_only, change):  # noqa: F811
    from copy import deepcopy
    from app.services.studio_drafts import update_session_draft, update_session_draft_accounts
    from tests.factories import make_threads_connection

    user, conn, grant = solo
    post, row = queued(db, solo, scheduled=True)
    row.confirmed_settings = {**row.confirmed_settings, "pricing_version": 0}
    before = deepcopy(row.confirmed_settings), deepcopy(row.resolved_parts), row.parts_confirmed_at
    db.commit()
    card = {"id": "card", "post": "Approved", "social_connection_id": str(conn.id),
            "per_connection_settings": {}}
    if change == "unrelated_account":
        other = make_threads_connection(db, user)
        card["per_connection_settings"] = {str(other.id): {"target": True, "content_override": "Only Threads"}}
    elif change == "root":
        if accounts_only:
            card["per_connection_settings"] = {str(conn.id): {"content_override": "Read example.pl",
                "community_id": "111", "share_with_followers": False}}
        else:
            card["post"] = "Read example.pl"
    function = update_session_draft_accounts if accounts_only else update_session_draft
    function(db, user, {"social_connection_id": str(conn.id)}, card, post)
    db.commit()
    db.refresh(row)
    if change == "root":
        assert row.mcp_grant_id is None and row.created_via == "web"
        assert row.confirmed_settings["pricing_version"] == 1
    else:
        assert row.mcp_grant_id == grant and row.created_via == "mcp"
        assert (row.confirmed_settings, row.resolved_parts, row.parts_confirmed_at) == before


def test_same_parts_on_saved_card_keep_queued_approval(db, solo):  # noqa: F811
    import uuid
    from copy import deepcopy
    from app.schemas.post import PartInput
    from app.services.sessions.posts import _saved_parts

    user, _conn, grant = solo
    post, row = queued(db, solo, scheduled=True)
    row.confirmed_settings = {**row.confirmed_settings, "pricing_version": 0}
    before = deepcopy(row.confirmed_settings), deepcopy(row.resolved_parts), row.parts_confirmed_at
    db.commit()
    _saved_parts(db, user, post, [PartInput(content="Approved")], datetime.now(timezone.utc), uuid.uuid4())
    db.commit()
    assert row.mcp_grant_id == grant and row.created_via == "mcp"
    assert (row.confirmed_settings, row.resolved_parts, row.parts_confirmed_at) == before


def test_direct_worker_stops_partial_thread_after_revoke(db, solo, fake_redis, platform, monkeypatch):
    user, conn, grant_id = solo
    post, row = queued(db, solo, parts=[{"text": text, "media_ids": []} for text in ("One", "Two")])
    calls = []

    async def publish(**kwargs):
        calls.append(kwargs["text"])
        # Simulates a settings revoke arriving while part one was in flight.
        kwargs["db"].query(McpOAuthGrant).filter(McpOAuthGrant.id == grant_id).update(
            {McpOAuthGrant.revoked_at: datetime.now(timezone.utc)})
        kwargs["db"].commit()
        return {"tweet_id": "landed-one", "permalink": "https://x.com/me/status/landed-one"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", publish)
    alerts = []
    monkeypatch.setattr("app.services.publish_failure_alert.notify_publish_failure",
                        lambda *a, **kw: alerts.append(kw))
    _run(user, conn, post, row)
    db.expire_all()
    fresh = db.get(PublishTask, row.id)
    assert calls == ["One"]
    assert fresh.platform_post_ids == ["landed-one"]
    assert fresh.published_part_count == 1
    # Ends with the live prefix: ``success``, cut to one part.
    assert fresh.status == "success"
    assert [part["text"] for part in fresh.resolved_parts] == ["One"]
    # Only part one went out: the row keeps why the rest did not (
    # cleared it on every ``success``, the stop's included).
    assert fresh.last_error == "AI app access revoked/paused"
    # ... and the code it is told by: the same as the refusal before part one.
    assert fresh.failure_code == "ai_app_not_authorized"
    from app.models.notification import Notification
    from app.services.publish.error_summary import STOPPED_PREFIX
    from app.services.publish.status import delivery_status

    status = delivery_status(db, user, row.id)
    assert (status["status"], status["published_part_count"]) == ("success", 1)
    assert status["last_error"].startswith(STOPPED_PREFIX) and "approve" in status["last_error"]
    # The bell tells a partial failure with the planned count, not "published".
    assert [(a["failure_code"], a["published_part_count"], a["part_count"]) for a in alerts] == [
        ("ai_app_not_authorized", 1, 2),
    ]
    assert not db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "mcp_publish").count()


def test_disconnect_cancels_pending_direct_and_schedule_but_keeps_history(db, solo):
    from app.services.mcp_grants import revoke_grant

    user, conn, grant = solo
    _, direct = queued(db, solo)
    _, scheduled = queued(db, solo, scheduled=True)
    history = make_publish_task(db, user, connection=conn, status="success",
                                created_via="mcp", mcp_grant_id=grant,
                                platform_post_id="already-live")
    db.commit()
    response = revoke_grant(db, user, grant)
    assert response["cancelled_schedules"] == 2
    db.expire_all()
    assert db.get(PublishTask, direct.id).status == "failed"
    assert db.get(ScheduledPost, scheduled.id).status == "cancelled"
    assert db.get(PublishTask, history.id).platform_post_id == "already-live"


def test_the_card_counts_what_a_publish_drop_or_disconnect_would_cancel(db, solo):
    """``queued_schedules`` is the cancel's own filters counted: the card's
    confirm names the number the cancel then takes out."""
    from app.services.mcp_grants import list_grants, revoke_grant, update_grant_scopes

    user, conn, grant = solo
    queued(db, solo)
    queued(db, solo, scheduled=True)
    for status in ("reminded", "publishing", "published", "cancelled"):
        post = make_post(db, user, content=status, social_connection_id=conn.id)
        make_scheduled_post(db, user, post=post, connection=conn, status=status,
                            created_via="mcp", mcp_grant_id=grant)
    db.commit()

    [row] = list_grants(db, user)
    assert row["queued_schedules"] == 3  # direct + pending + reminded
    paused = update_grant_scopes(db, user, grant, list(row["scopes"]))
    assert paused["queued_schedules"] == 3 and paused["cancelled_schedules"] == 0

    dropped = update_grant_scopes(db, user, grant, ["postory:read", "postory:drafts"])
    assert dropped["cancelled_schedules"] == 3
    assert dropped["queued_schedules"] == 0
    assert revoke_grant(db, user, grant)["queued_schedules"] == 0


def test_dropping_publish_cancels_with_the_scope_reason_not_the_disconnect_one(db, solo):
    """The row's ``last_error`` is what the user reads on the cancelled post.

    Taking publishing away in Settings is not a disconnect, so it must not say
    the app was disconnected (`publish/mcp_cancel.REASONS`). The default
    ``reason="user"`` said exactly that until 2026-09-13.
    """
    from app.services.mcp_grants import update_grant_scopes
    from app.services.publish.mcp_cancel import REASONS

    user, conn, grant = solo
    _, direct = queued(db, solo)
    db.commit()

    response = update_grant_scopes(
        db, user, grant, ["postory:read", "postory:drafts"]
    )

    assert response["cancelled_schedules"] == 1
    db.expire_all()
    cancelled = db.get(PublishTask, direct.id)
    assert cancelled.status == "failed"
    assert cancelled.last_error == REASONS["scope_removed"]


@pytest.mark.parametrize("resume", [False, True])
def test_scheduled_worker_and_retry_keep_approved_parts_and_audience(db, solo, fake_redis, platform, resume):
    from app.tasks.publisher import publish_scheduled_post

    user, conn, grant = solo
    post, row = queued(db, solo, scheduled=True, parts=[{"text": text, "media_ids": []} for text in ("One", "Two")])
    row.status = "publishing"
    if resume:
        row.published_part_count = 1
        row.platform_post_ids = ["already-one"]
    post.content = "Changed after approval"
    post.per_connection_settings = {str(conn.id): {"community_id": "999", "share_with_followers": True}}
    db.commit()
    result = publish_scheduled_post.apply(args=[str(row.id)])
    assert not result.failed(), result.result
    assert [call["text"] for call in platform] == (["Two"] if resume else ["One", "Two"])
    if not resume:
        assert platform[0]["community_id"] == "111"
        assert platform[0]["share_with_followers"] is False
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "published"


def test_scheduled_partial_thread_stops_remaining_parts_on_revoke(db, solo, fake_redis, platform, monkeypatch):
    from app.tasks.publisher import publish_scheduled_post

    user, conn, grant = solo
    post, row = queued(db, solo, scheduled=True, parts=[{"text": text, "media_ids": []} for text in ("One", "Two")])
    row.status = "publishing"
    db.commit()
    calls = []

    async def publish(**kwargs):
        calls.append(kwargs["text"])
        kwargs["db"].query(McpOAuthGrant).filter(McpOAuthGrant.id == grant).update(
            {McpOAuthGrant.revoked_at: datetime.now(timezone.utc)})
        kwargs["db"].commit()
        return {"tweet_id": "one", "permalink": "https://x.com/me/status/one"}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", publish)
    publish_scheduled_post.apply(args=[str(row.id)])
    db.expire_all()
    assert calls == ["One"]
    assert db.get(ScheduledPost, row.id).platform_post_ids == ["one"]
    # Ends with the live prefix: ``published``, never ``failed``.
    assert db.get(ScheduledPost, row.id).status == "published"


async def test_x_rechecks_permission_after_token_refresh_before_http_send(db, solo, monkeypatch, mock_http):
    import httpx
    from fastapi import HTTPException
    from app.services.publish.mcp_authorization import require_mcp_delivery
    from app.services.x_connector_publish import publish_to_x
    from app.services.x_connector_auth import X_API_BASE

    user, conn, grant = solo
    post, row = queued(db, solo)

    async def refresh(connection, session):
        session.query(McpOAuthGrant).filter(McpOAuthGrant.id == grant).update(
            {McpOAuthGrant.revoked_at: datetime.now(timezone.utc)})
        session.commit()
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", refresh)
    sent = mock_http.post(f"{X_API_BASE}/tweets").mock(return_value=httpx.Response(200, json={"data": {"id": "bad"}}))
    with pytest.raises(HTTPException) as result:
        await publish_to_x(db, user.id, "Approved", conn.id, media_ids=[],
                           before_send=lambda: require_mcp_delivery(db, row))
    assert result.value.status_code == 403
    assert not sent.called


def test_direct_claim_binds_owner_before_any_platform_work(db, solo, fake_redis, platform):
    from app.tasks.publisher import publish_post_task

    user, conn, _ = solo
    post, row = queued(db, solo)
    stranger = make_user(db)
    result = publish_post_task.apply(
        args=[str(stranger.id), str(post.id), "x", str(conn.id), "wrong owner"],
        kwargs={"publish_task_id": str(row.id)},
    )
    assert result.result == {"status": "skipped"}
    assert platform == []
    db.expire_all()
    assert db.get(PublishTask, row.id).status == "pending"


def test_skipped_delivery_reason_comes_from_the_denial_code(monkeypatch):
    """The skip's analytics reason reads ``mcp_delivery_denial``'s code, never the
    row's sentence."""
    from types import SimpleNamespace

    from app.services.publish.mcp_authorization import DENIAL_COST_CHANGED, DENIAL_DENIED
    from app.tasks.publisher import outcomes

    seen = []
    monkeypatch.setattr(outcomes, "analytics_capture", lambda **kw: seen.append(kw["properties"]["reason"]))
    row = SimpleNamespace(id="sp", user_id="u", post_id="p", mcp_grant_id="g")
    outcomes.capture_mcp_delivery_skipped(row, DENIAL_COST_CHANGED)
    outcomes.capture_mcp_delivery_skipped(row, DENIAL_DENIED)
    assert seen == ["cost_changed", "grant_cannot_publish"]
