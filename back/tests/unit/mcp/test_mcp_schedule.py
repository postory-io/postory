"""The schedule tools, the grant that binds what they queued, and the reads.

Same fixtures as ``test_mcp_publish.py`` — split off it when that file crossed
the 500-line cap. The seam is what the case is about: a *queued* delivery
rather than one going out now, which is where the controls are different.
Since a schedule is ONE call with no token
(was: the preflight/confirmation handshake publish still uses):

* **a schedule is bound to the grant that created it.** The worker re-checks the
  grant before delivering, so revoking the app, pausing AI writes or dropping
  the publish scope stops work that was queued while all three were fine — and
  a revoke cancels it up front instead of letting the calendar show a queue that
  will silently skip;
* **re-timing is not a second delivery.** Scheduling the same post to the same
  account again reports the existing row; cancelling returns the post to a draft
  an agent can still edit; browser approval does not hold a schedule;
* **the horizon and the bucket are charged in the right order** — a refused
  schedule costs none of the user's daily AI-app publishes;
* **the reads answer for this user only**, and answer for both kinds of delivery
  out of the durable row.

What the one call BINDS — the copy that goes out, the replay key, and the
cancel that must not destroy a delivery already at the platform — is
``test_mcp_schedule_guards.py``, split off here at the 500-line cap.

``publish_post_task.delay`` is patched throughout. The tools open their own
``SessionLocal``; under the harness that is a savepoint on this test's
connection, so ``db.expire_all()`` is how this session sees what a tool wrote.
"""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.publish_credits import publish_cost
from tests.factories import (
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    _token,
    dispatched,
    solo,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# schedule
# --------------------------------------------------------------------------- #
async def test_schedule_queues_one_row_bound_to_the_grant(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft

    user, connection, grant_id = solo
    post = make_post(db, user)
    when = _soon(45)

    body = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    assert body["already_scheduled"] is False
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert str(row.id) == body["scheduled_post_id"]
    assert row.mode == "auto"
    assert row.created_via == "mcp"
    assert row.mcp_grant_id == grant_id
    assert row.social_connection_id == connection.id
    assert db.query(Post).filter(Post.id == post.id).one().status == "scheduled"


async def test_scheduling_the_same_post_twice_reports_the_existing_row(
    db, fake_redis, solo
):
    """One queued delivery per account per post — re-timing is `bulk_deliveries`
    action reschedule."""
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    first_at, second_at = _soon(45), _soon(90)

    first = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=first_at,
    )
    second = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=second_at,
    )

    assert second["already_scheduled"] is True
    assert second["scheduled_post_id"] == first["scheduled_post_id"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1


async def test_schedule_refuses_outside_the_horizon_before_spending_anything(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), scheduled_at=_soon(-3 * 60))
    assert _error(raised)["code"] == "invalid_argument"
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


async def test_a_spent_publish_bucket_leaves_no_queued_row_behind(
    db, fake_redis, solo, monkeypatch
):
    """The other half of "the bucket is charged in the right order".

    ``schedule_one`` takes the publish slot only once ``schedule_post`` has
    written the row, so a schedule refused by one of the service's own gates
    costs none of the user's five. That ordering puts the bucket LAST, so when
    the bucket is what refuses, the row it already wrote has to go back out —
    otherwise the agent is told ``rate_limited`` while the calendar shows a
    delivery nobody paid for, and the post is stuck in ``scheduled`` where no
    draft tool can touch it.
    """
    from app.mcp import schedule_ops
    from app.mcp.errors import RateLimited
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)

    def spent(*_args, **_kwargs):
        raise RateLimited("The hourly publish window for AI apps is spent.")

    # Patched on `schedule_ops`, which imports `take` at module level and so is
    # where the name is read at call time.
    monkeypatch.setattr(schedule_ops, "take", spent)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), scheduled_at=when)

    assert _error(raised)["code"] == "rate_limited"
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    assert db.query(Post).filter(Post.id == post.id).one().status == "draft"


async def test_cancel_returns_the_post_to_draft(db, fake_redis, solo):
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    queued = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    body = await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])

    assert body["status"] == "cancelled"
    assert body["post_status"] == "draft"
    assert body["scheduled_post_id"] == queued["scheduled_post_id"]
    db.expire_all()
    # `return_to_draft` runs the web's unschedule rules, and a draft has NO
    # schedule rows - a cancelled row left behind renders the post twice on the
    # calendar. So the row is gone and the post is editable again, which is what
    # lets the agent fix it and schedule it anew.
    assert db.query(ScheduledPost).count() == 0
    assert db.query(Post).filter(Post.id == post.id).one().status == "draft"


# --------------------------------------------------------------------------- #
# the grant binds the queued work
# --------------------------------------------------------------------------- #
async def test_revoking_the_app_cancels_what_it_queued(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft
    from app.services import mcp_grants

    user, _connection, grant_id = solo
    post = make_post(db, user)
    when = _soon(45)
    await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )
    db.expire_all()

    mcp_grants.revoke_grant(db, user, grant_id)

    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.status == "cancelled"
    assert "disconnected" in (row.last_error or "")


async def test_a_revoked_grant_skips_its_queued_delivery(db, fake_redis, solo):
    """The worker re-checks the grant, because a queued row is delivered by our
    own Celery task with no token in sight."""
    from app.services import mcp_grants
    from app.services.publish.schedule import mcp_delivery_allowed

    user, connection, grant_id = solo
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(
        db, user, post=post, connection=connection, status="pending",
        mcp_grant_id=grant_id, created_via="mcp",
        confirmed_settings={"community_id": None, "share_with_followers": True, "credits_per_delivery": publish_cost(user)},
        parts_confirmed_at=user.created_at,
        mcp_grant_token_version=user.token_version or 0,
        resolved_parts=[{"text": post.content, "media_ids": []}],
    )
    assert mcp_delivery_allowed(db, row) is True

    mcp_grants.revoke_grant(db, user, grant_id)
    db.expire_all()

    assert mcp_delivery_allowed(db, db.get(ScheduledPost, row.id)) is False


async def test_pausing_ai_writes_stops_a_queued_delivery_too(db, fake_redis, solo):
    from app.services import mcp_grants
    from app.services.publish.schedule import mcp_delivery_allowed

    user, connection, grant_id = solo
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(
        db, user, post=post, connection=connection, status="pending",
        mcp_grant_id=grant_id, created_via="mcp",
        confirmed_settings={"community_id": None, "share_with_followers": True, "credits_per_delivery": publish_cost(user)},
        parts_confirmed_at=user.created_at,
        mcp_grant_token_version=user.token_version or 0,
        resolved_parts=[{"text": post.content, "media_ids": []}],
    )

    mcp_grants.set_access_paused(db, user, True)
    db.expire_all()

    assert mcp_delivery_allowed(db, db.get(ScheduledPost, row.id)) is False


async def test_dropping_the_publish_scope_cancels_the_queued_rows(
    db, fake_redis, solo
):
    """Narrowing a grant has to reach the work it already queued, or the calendar
    shows a queue that will silently skip."""
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.services import mcp_grants

    user, connection, grant_id = solo
    post = make_post(db, user, status="scheduled")
    row = make_scheduled_post(
        db, user, post=post, connection=connection, status="pending",
        mcp_grant_id=grant_id, created_via="mcp",
        confirmed_settings={"community_id": None, "share_with_followers": True, "credits_per_delivery": publish_cost(user)},
        parts_confirmed_at=user.created_at,
        mcp_grant_token_version=user.token_version or 0,
        resolved_parts=[{"text": post.content, "media_ids": []}],
    )

    mcp_grants.update_grant_scopes(db, user, grant_id, [SCOPE_READ, SCOPE_DRAFTS])

    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"


# --------------------------------------------------------------------------- #
# reads
# --------------------------------------------------------------------------- #
async def test_status_reads_the_durable_row_for_both_kinds(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_publish import get_publish_status, publish_draft

    user, connection, _grant = solo
    post = make_post(db, user)
    queued = await publish_draft(
        post_id=str(post.id), confirmation_token=await _token(post)
    )

    body = await get_publish_status(task_id=queued["task_id"])
    assert body["kind"] == "publish"
    assert body["status"] == "pending"
    assert body["permalink"] is None
    assert body["started_at"] is not None
    assert body["archive"]["recorded"] is False

    scheduled = make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        status="pending",
    )
    db.commit()
    row = await get_publish_status(task_id=str(scheduled.id))
    assert row["kind"] == "schedule"
    assert row["status"] == "pending"


async def test_list_scheduled_shows_what_the_app_queued(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    body = await list_scheduled()
    assert body["has_more"] is False
    assert len(body["items"]) == 1
    assert body["account"] == {"id": str(_connection.id), "platform": "x", "handle": "me"}
    item = body["items"][0]
    assert item["post_id"] == str(post.id)
    # Each row also carries its account: a calendar card mixes the
    # rows of several reads (deliveries, drafts, published) and draws each alone.
    assert (item["connection_id"], item["platform"], item["handle"]) == (str(_connection.id), "x", "me")
    assert item["created_via"] == "mcp"
    assert item["status"] == "pending"
    # Null keys are left out; a queued delivery has neither.
    assert "last_error" not in item and "permalink" not in item


async def test_status_never_answers_for_another_account(db, fake_redis, solo):
    from app.mcp.tools_publish import get_publish_status

    _user, _connection, _grant = solo
    stranger = make_user(db)
    theirs = make_scheduled_post(
        db,
        stranger,
        post=make_post(db, stranger),
        connection=make_x_connection(db, stranger, platform_user_id="9"),
        status="pending",
    )
    db.commit()

    with pytest.raises(ToolError) as raised:
        await get_publish_status(task_id=str(theirs.id))
    assert _error(raised)["code"] == "not_found"
