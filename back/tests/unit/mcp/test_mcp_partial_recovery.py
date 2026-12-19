"""MCP recovery must preserve live thread checkpoints and terminal schedules."""

import uuid
from datetime import datetime, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_publish_task, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import (  # noqa: F401
    _error, _soon, _token, dispatched, solo,
)

pytestmark = pytest.mark.db


def _partial(db, user, connection, post, kind="publish", status="failed"):
    factory = make_publish_task if kind == "publish" else make_scheduled_post
    row = factory(
        db, user, post=post, connection=connection, status=status,
        published_part_count=1, platform_post_ids=["live-prefix"],
        resolved_parts=[{"text": "one", "media_ids": []}, {"text": "two", "media_ids": []}],
    )
    db.commit()
    return row


@pytest.mark.parametrize("kind,status", [
    ("publish", "failed"), ("schedule", "failed"),
    ("schedule", "cancelled"), ("schedule", "skipped"),
])
async def test_preflight_refuses_new_delivery_over_live_prefix(db, fake_redis, solo, kind, status):
    from app.mcp.tools_publish import preflight_publish

    user, connection, _ = solo
    post = make_post(db, user)
    row = _partial(db, user, connection, post, kind, status)
    with pytest.raises(ToolError) as raised:
        await preflight_publish(post_id=str(post.id))
    for body in (_error(raised),):
        assert body["code"] == "partial_delivery"
        assert body["task_id"] == str(row.id)
        assert body["platform_post_ids"] == ["live-prefix"]
        assert body["published_part_count"] == 1
        assert body["recovery_url"].endswith(f"/calendar?view=list&focus={post.id}")


async def test_partial_failure_after_approval_does_not_burn_token_or_dispatch(
    db, fake_redis, solo, dispatched,
):
    from app.mcp import confirm_store
    from app.mcp.tools_publish import publish_draft

    user, connection, _ = solo
    post = make_post(db, user)
    token = await _token(post)
    _partial(db, user, connection, post)
    with pytest.raises(ToolError) as raised:
        await publish_draft(
            post_id=str(post.id), confirmation_token=token,
            allow_republish=True, idempotency_key=str(uuid.uuid4()),
        )
    assert _error(raised)["code"] == "partial_delivery"
    assert confirm_store.consume(token) is not None
    assert dispatched == []


async def test_schedule_refuses_a_new_delivery_over_a_live_prefix(db, fake_redis, solo):
    """No token: the one call itself refuses."""
    from app.mcp.tools_publish import schedule_draft

    user, connection, _ = solo
    post = make_post(db, user)
    _partial(db, user, connection, post)
    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), scheduled_at=_soon())
    assert _error(raised)["code"] == "partial_delivery"
    assert db.query(ScheduledPost).count() == 0


@pytest.mark.parametrize("status", ["cancelled", "skipped"])
@pytest.mark.parametrize("partial", [False, True])
async def test_terminal_cancel_recovers_without_losing_live_parts(db, fake_redis, solo, status, partial):
    from app.mcp.tools_publish import cancel_scheduled

    user, connection, _ = solo
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(
        db, user, post=post, connection=connection, status=status,
        published_part_count=1 if partial else 0,
        platform_post_ids=["live-prefix"] if partial else [],
    )
    db.commit()
    row_id = row.id
    body = await cancel_scheduled(scheduled_post_id=str(row_id))
    assert body["post_status"] == ("archived" if partial else "draft")
    db.expire_all()
    remaining = db.query(ScheduledPost).filter_by(id=row_id).first()
    if partial:
        assert remaining.platform_post_ids == ["live-prefix"]
        assert remaining.published_part_count == 1
    else:
        assert remaining is None


async def test_bulk_refuses_partial_schedule_and_recovers_terminal(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_deliveries

    user, connection, _ = solo
    post = make_post(db, user)
    row = _partial(db, user, connection, post, "schedule", "skipped")
    body = await bulk_deliveries(
        action="schedule", items=[{"post_id": str(post.id), "scheduled_at": _soon()}],
    )
    assert body["results"][0]["error"]["code"] == "partial_delivery"
    assert body["applied"] == 0
    body = await bulk_deliveries(
        action="cancel", items=[{"scheduled_post_id": str(row.id), "return_to_draft": True}],
    )
    assert body["applied"] == 1, body
    remaining = db.query(ScheduledPost).filter_by(id=row.id).first()
    assert remaining is not None and remaining.platform_post_ids == ["live-prefix"]


def test_partial_guard_is_account_scoped(db, solo):
    from app.mcp.publish_guards import require_no_partial_delivery
    from tests.factories import make_x_connection

    user, connection, _ = solo
    post = make_post(db, user)
    _partial(db, user, connection, post)
    other = make_x_connection(db, user, platform_user_id="other")
    require_no_partial_delivery(db, post, other)


def test_grant_cancellation_can_join_callers_transaction(db, solo):
    from app.services.publish.mcp_cancel import cancel_grant_deliveries
    from app.models.publish_task import PublishTask

    user, connection, grant_id = solo
    post = make_post(db, user, status="scheduled")
    task = make_publish_task(db, user, post=post, connection=connection, mcp_grant_id=grant_id)
    row = make_scheduled_post(db, user, post=post, connection=connection, mcp_grant_id=grant_id)
    db.commit()
    task_id, row_id = task.id, row.id
    assert cancel_grant_deliveries(db, user, grant_id, reason="reconsent", commit=False).count == 2
    db.flush()
    db.expire_all()
    assert db.get(PublishTask, task_id).status == "failed"
    assert db.get(PublishTask, task_id).failure_code == "ai_app_revoked"
    assert db.get(ScheduledPost, row_id).status == "cancelled"
    assert "new approval" in db.get(ScheduledPost, row_id).last_error
    db.rollback()
    assert db.get(PublishTask, task_id).status == "pending"
    assert db.get(ScheduledPost, row_id).status == "pending"


@pytest.mark.parametrize("action,status", [("retime", "skipped"), ("publish-now", "failed")])
def test_owner_recovers_revoked_partial_schedule_with_original_snapshot(
    db, solo, raw_client, monkeypatch, action, status,
):
    from types import SimpleNamespace
    from app.models.mcp_oauth import McpOAuthGrant
    from app.services.publish.mcp_authorization import mcp_delivery_error
    from app.tasks.publisher.parts import resolve_scheduled_parts
    from tests.factories import auth_headers

    user, connection, grant_id = solo
    post = make_post(db, user, status="scheduled", content="edited draft is not approved")
    sp = _partial(db, user, connection, post, "schedule", status)
    sp.mcp_grant_id = grant_id
    sp.mcp_grant_token_version = user.token_version or 0
    sp.created_via = "mcp"
    sp.parts_confirmed_at = datetime.now(timezone.utc)
    sp.confirmed_settings = {"community_id": None, "share_with_followers": True, "credits_per_delivery": 1}
    db.get(McpOAuthGrant, grant_id).revoked_at = datetime.now(timezone.utc)
    db.commit()
    row_id = sp.id
    assert mcp_delivery_error(db, sp) is not None
    headers = auth_headers(user)
    db.commit()  # no open test-session savepoint around the real HTTP request
    monkeypatch.setattr(
        "app.tasks.publisher.publish_scheduled_post.delay",
        lambda *_args, **_kwargs: SimpleNamespace(id="fake-worker"),
    )
    if action == "retime":
        response = raw_client.patch(
            f"/api/v1/scheduled-posts/{row_id}",
            headers=headers, json={"scheduled_at": _soon()},
        )
        assert response.status_code == 200, response.text
        assert [part["content"] for part in response.json()["approved_delivery"]["parts"]] == ["one", "two"]
    else:
        response = raw_client.post(
            f"/api/v1/scheduled-posts/{row_id}/publish-now", headers=headers,
        )
        assert response.status_code == 200, response.text
    db.expire_all()
    sp = db.get(ScheduledPost, row_id)
    assert sp.mcp_grant_id is None and sp.created_via == "web"
    assert sp.platform_post_ids == ["live-prefix"]
    assert mcp_delivery_error(db, sp) is None
    parts, changed_tail, start = resolve_scheduled_parts(db, sp, is_ghost=False, scheduled_post_id=row_id)
    assert start == 1 and not changed_tail
    assert parts[start:] == [("two", [])]
