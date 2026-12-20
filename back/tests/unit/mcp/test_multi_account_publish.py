"""Publishing one post to several X accounts: every guard is PER ACCOUNT.

A post can be delivered to more than one of the user's accounts
(``posts_service.load_delivered_connection_ids``). The MCP publish guards used to
be post-wide, so for a user with @alpha and @beta:

* a post delivered to @alpha (now ``archived``) could not be published to @beta
  without ``allow_republish`` — which also switched off the per-account
  double-post guard — and the refusal came AFTER the token was consumed, so the
  user had approved a delivery that could never run;
* a post scheduled for @alpha could not be published now to @beta, and the hint
  told the agent to cancel @alpha's schedule.

Also here, because they are the same multi-account gap: the audit trail records
the account a call RESOLVED, disconnecting an account fails the direct
deliveries that can no longer run, and a refused search spends no embedding.

``publish_post_task.delay`` is patched (``dispatched``); the tools open their own
``SessionLocal``, so ``db.expire_all()`` is how this session sees their writes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks
from fastmcp.exceptions import ToolError
from sqlalchemy import text

from app.models.mcp_oauth import McpAuditEvent
from app.models.post import Post
from app.models.publish_task import PublishTask
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    dispatched,
)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture()
def pair(db, monkeypatch):
    """A funded user with X accounts ``alpha`` and ``beta``, as an MCP caller.

    Free includes one usable account, so ``beta`` needs a bought slot or every
    preflight to it is ``connection_suspended``."""
    from decimal import Decimal


    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user)
    alpha = make_x_connection(
        db, user, platform_user_id="1", platform_username="alpha",
        created_at=_CONNECTED_AT,
    )
    beta = make_x_connection(
        db, user, platform_user_id="2", platform_username="beta",
        created_at=_CONNECTED_AT + timedelta(days=1),
    )
    as_caller(monkeypatch, db, user)
    return user, alpha, beta


async def _preflight(post, conn) -> dict:
    from app.mcp.tools_publish import preflight_publish

    return await preflight_publish(post_id=str(post.id), connection_id=str(conn.id))


async def _token_for(post, conn) -> str:
    body = await _preflight(post, conn)
    assert body["ok"] is True, body["issues"]
    return body["confirmation_token"]


async def _publish(post, conn, token, **kw) -> dict:
    from app.mcp.tools_publish import publish_draft

    return await publish_draft(
        post_id=str(post.id), connection_id=str(conn.id),
        confirmation_token=token, **kw,
    )


def _delivered_to(db, user, conn) -> Post:
    """What a completed delivery to ``conn`` leaves: archived + a success row."""
    post = make_post(db, user, content="went out", social_connection_id=conn.id)
    post.status = "archived"
    make_publish_task(
        db, user, post=post, connection=conn, status="success",
        platform_post_url="https://x.com/alpha/status/1",
    )
    db.commit()
    return post


# --------------------------------------------------------------------------- #
# delivered to one account
# --------------------------------------------------------------------------- #
async def test_a_post_delivered_to_one_account_publishes_to_the_other(
    db, fake_redis, pair, dispatched
):
    user, alpha, beta = pair
    post = _delivered_to(db, user, alpha)

    preflight = await _preflight(post, beta)
    assert preflight["ok"] is True
    assert [w["code"] for w in preflight["warnings"]] == []
    body = await _publish(post, beta, preflight["confirmation_token"])

    assert body["status"] == "pending"
    assert body["connection_id"] == str(beta.id)
    db.expire_all()
    assert db.query(PublishTask).filter(
        PublishTask.social_connection_id == beta.id
    ).count() == 1


async def test_republishing_to_the_same_account_is_refused_without_burning_the_token(
    db, fake_redis, pair, dispatched
):
    user, alpha, _beta = pair
    post = _delivered_to(db, user, alpha)

    # The preflight still mints (a deliberate republish needs a token) but says
    # up front what `publish_draft` will refuse.
    preflight = await _preflight(post, alpha)
    assert [w["code"] for w in preflight["warnings"]] == ["already_published"]
    token = preflight["confirmation_token"]

    with pytest.raises(ToolError) as raised:
        await _publish(post, alpha, token)
    body = _error(raised)
    assert body["code"] == "already_published"
    assert body["permalink"] == "https://x.com/alpha/status/1"
    assert dispatched == []

    # The refusal came before the token was consumed: the same approval still
    # carries the deliberate republish.
    again = await _publish(post, alpha, token, allow_republish=True)
    assert again["status"] == "pending"


@pytest.mark.parametrize("failure", [
    {"failure_code": "outcome_unconfirmed"},
    {"failure_code": "client_error", "media_reason": "youtube_upload_unconfirmed"},
])
async def test_a_delivery_the_network_never_confirmed_is_not_sent_again_unasked(
    db, fake_redis, pair, dispatched, failure
):
    user, alpha, _beta = pair
    post = make_post(db, user, content="maybe out", social_connection_id=alpha.id)
    make_publish_task(db, user, post=post, connection=alpha, status="failed", **failure)
    db.commit()

    preflight = await _preflight(post, alpha)
    assert [w["code"] for w in preflight["warnings"]] == ["outcome_unconfirmed"]
    with pytest.raises(ToolError) as raised:
        await _publish(post, alpha, preflight["confirmation_token"])
    assert _error(raised)["code"] == "outcome_unconfirmed"
    assert dispatched == []

    again = await _publish(post, alpha, preflight["confirmation_token"], allow_republish=True)
    assert again["status"] == "pending"


# --------------------------------------------------------------------------- #
# scheduled for one account
# --------------------------------------------------------------------------- #
async def test_a_post_scheduled_for_one_account_publishes_now_to_the_other(
    db, fake_redis, pair, dispatched
):
    """The web's "Post now, keep deliveries" shape, through the MCP.

    The settlement half is what makes the relaxation safe: a landed direct
    publish does not archive a post whose other account still has a live row.
    """
    from app.tasks.publisher.settlement import archive_post_if_settled

    user, alpha, beta = pair
    post = make_post(db, user, content="queued on alpha", status="scheduled")
    queued = make_scheduled_post(
        db, user, post, alpha,
        scheduled_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.commit()

    body = await _publish(post, beta, await _token_for(post, beta))
    assert body["status"] == "pending"

    # Publishing it now to ALPHA is still a conflict, and names alpha's row —
    # never "cancel the schedule" in general. Refused in the preflight, so no
    # token is ever minted for it.
    with pytest.raises(ToolError) as raised:
        await _preflight(post, alpha)
    refused = _error(raised)
    assert refused["code"] == "conflict"
    assert refused["scheduled_post_id"] == str(queued.id)
    assert "cancel_scheduled" in refused["hint"]

    assert archive_post_if_settled(db, post.id, user.id) is False
    db.expire_all()
    assert db.query(Post).filter(Post.id == post.id).one().status == "scheduled"


async def test_a_publish_in_progress_is_refused_before_a_token_is_minted(
    db, fake_redis, pair, dispatched, monkeypatch
):
    from app.mcp import confirm_store
    from app.mcp.tools_publish import schedule_draft

    user, alpha, beta = pair
    post = make_post(db, user, content="going out", social_connection_id=alpha.id)
    running = make_publish_task(db, user, post=post, connection=alpha, status="pending")
    db.commit()
    minted: list = []
    original = confirm_store.mint_chat_approved
    monkeypatch.setattr(
        confirm_store, "mint_chat_approved",
        lambda record: minted.append(record) or original(record),
    )

    with pytest.raises(ToolError) as raised:
        await _preflight(post, alpha)
    # A schedule (one call) is refused the same way.
    with pytest.raises(ToolError) as scheduled:
        await schedule_draft(
            post_id=str(post.id), connection_id=str(alpha.id),
            scheduled_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        )

    assert _error(raised)["code"] == "already_publishing"
    assert _error(raised)["task_id"] == str(running.id)
    assert _error(scheduled)["code"] == "already_publishing"
    assert minted == []
    # The OTHER account is free.
    assert (await _preflight(post, beta))["ok"] is True
    assert len(minted) == 1


# --------------------------------------------------------------------------- #
# the audit trail names the account the call resolved
# --------------------------------------------------------------------------- #
async def test_the_audit_records_the_resolved_account_and_the_view_shows_its_handle(
    db, fake_redis, pair
):
    from app.mcp.tools_publish import preflight_publish
    from app.services.mcp_activity import list_activity

    user, _alpha, beta = pair
    post = make_post(db, user, content="on beta", social_connection_id=beta.id)
    db.commit()

    await preflight_publish(post_id=str(post.id))  # no connection_id passed

    db.expire_all()
    row = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "preflight_publish").one()
    assert row.args_summary["connection_id"] == str(beta.id)
    view = list_activity(
        db, user, limit=10, before=None, client_id=None, status=None,
        tool="preflight_publish",
    )
    assert view["events"][0]["metadata"]["account_handle"] == "@beta"


# --------------------------------------------------------------------------- #
# disconnecting an account
# --------------------------------------------------------------------------- #
@pytest.fixture()
def disconnectable(db, monkeypatch):
    """``_cleanup_session_state`` needs the ADK `sessions` table, and the
    provider revoke must not dial out."""
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions ("
        "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
        "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
        "PRIMARY KEY (app_name, user_id, id))"
    ))
    db.flush()
    monkeypatch.setattr(
        "app.services.connector_revoke.revoke_connection", lambda *a, **kw: None
    )


async def test_disconnecting_an_account_fails_its_pending_delivery_and_settles_the_batch(
    db, fake_redis, pair, disconnectable
):
    """Shared with the web: a composer batch to alpha + beta whose beta row can
    never run once beta is gone. It is failed with a reason, and the batch —
    alpha delivered — settles, archiving the post."""
    from app.services.connectors import disconnect_connection
    from app.services.publish.cancel import DISCONNECTED_ERROR

    user, alpha, beta = pair
    post = make_post(db, user, content="both accounts")
    batch = uuid.uuid4()
    make_publish_task(db, user, post=post, connection=alpha, status="success", batch_id=batch)
    stuck = make_publish_task(
        db, user, post=post, connection=beta, status="pending", batch_id=batch,
        celery_task_id="celery-beta",
    )
    db.commit()

    await disconnect_connection(db, user.id, beta.id, BackgroundTasks())

    db.expire_all()
    row = db.query(PublishTask).filter(PublishTask.id == stuck.id).one()
    assert (row.status, row.last_error) == ("failed", DISCONNECTED_ERROR)
    assert row.social_connection_id is None and row.completed_at is not None
    assert db.query(Post).filter(Post.id == post.id).one().status == "archived"


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
async def test_a_search_of_an_account_not_the_callers_is_not_found(db, fake_redis, pair):
    """The scope resolves before any query runs (was: before a paid embedding)."""
    from app.mcp import tools_search

    with pytest.raises(ToolError) as raised:
        await tools_search.search_posts(
            query="anything", connection_id=str(uuid.uuid4())
        )
    assert _error(raised)["code"] == "not_found"
