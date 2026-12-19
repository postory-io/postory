"""Two answer defects real users hit.

1. ``list_drafts`` with ``date_from`` = ``date_to`` = one bare date listed
   nothing: the bare ``date_to`` read as that day's midnight. It now covers the
   whole UTC day (``common.parse_day_end``); ``list_scheduled``'s
   ``include: drafts`` keeps its own exclusive ``until``.
2. A ``list_scheduled`` page (and ``get_publish_status``) showing deliveries the
   publisher held for credits gave no ``buy_url`` and no next step. It now
   carries ``held_for_credits`` (its ``deliveries``: post_id + connection_id
   pairs, a repost marked; each held row marked) and ``buy_url`` — until a
   later delivery of that post to that account settles it. A bare post_id sent
   a several-account draft to every account (qa round 2).
3. ``schedule_draft`` queued a post already published to that account (qa: sent
   and charged twice); it is ``already_published`` (naming the account) unless
   ``allow_republish`` — but a repost already queued there is
   ``already_scheduled``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import publish_failure_codes as failure_codes
from app.tasks.publisher.constants import CREDITS_EXHAUSTED_ERROR
from tests.factories import make_post, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

def _on(hour: int, minute: int = 0, day: int = 3) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# 1. list_drafts: a bare-date date_to is the whole day
# --------------------------------------------------------------------------- #
async def test_one_bare_date_on_both_bounds_lists_that_days_drafts(db, fake_redis, solo):
    from app.mcp.tools_drafts import list_drafts

    user, _connection, _grant = solo
    that_day = make_post(db, user, content="that day", event_date=_on(11, 30))
    late = make_post(db, user, content="late", event_date=_on(23, 59))
    make_post(db, user, content="next day", event_date=_on(0, day=4))
    make_post(db, user, content="day before", event_date=_on(23, 59, day=2))
    db.commit()

    page = await list_drafts(date_from="2026-12-03", date_to="2026-12-03")
    assert {item["id"] for item in page["items"]} == {str(that_day.id), str(late.id)}
    # An explicit instant stays exact: midnight is midnight.
    exact = await list_drafts(date_from="2026-12-03", date_to="2026-12-03T00:00:00Z")
    assert exact["items"] == []


async def test_include_drafts_keeps_list_scheduled_exclusive_until(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, _connection, _grant = solo
    that_day = make_post(db, user, content="that day", event_date=_on(11, 30))
    make_post(db, user, content="next midnight", event_date=_on(0, day=4))
    db.commit()

    body = await list_scheduled(status="all", since="2026-12-03", until="2026-12-03", include=["drafts"])
    assert [row["id"] for row in body["drafts"]] == [str(that_day.id)]


# --------------------------------------------------------------------------- #
# 2. deliveries held for credits: buy_url and the next step
# --------------------------------------------------------------------------- #
def _held(db, user, connection, post, hour):
    return make_scheduled_post(
        db, user, post=post, connection=connection, status="failed", scheduled_at=_on(hour),
        failure_code=failure_codes.CREDITS_EXHAUSTED, last_error=CREDITS_EXHAUSTED_ERROR,
    )


def _marked(page) -> set:
    return {item["id"] for item in page["items"] if item.get("held_for_credits") is True}


@pytest.mark.parametrize("task", [("success", 0), ("publishing", 0), ("failed", 1)])
async def test_a_later_publish_now_closes_the_hold(db, fake_redis, solo, task):
    """Publish now on the same account — sent, in flight, or partly out."""
    from app.mcp.tools_publish import get_publish_status, list_scheduled
    from tests.factories import make_publish_task

    user, connection, _grant = solo
    post = make_post(db, user, status="scheduled")
    held = _held(db, user, connection, post, 10)
    status, parts = task
    make_publish_task(db, user, post=post, connection=connection, status=status, published_part_count=parts)
    db.commit()

    assert "held_for_credits" not in await list_scheduled(status="failed")
    assert "held_for_credits" not in await get_publish_status(str(held.id))


async def test_no_held_delivery_adds_nothing(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    make_scheduled_post(db, user, post=make_post(db, user, status="scheduled"), connection=connection,
                        status="failed", scheduled_at=_on(10), failure_code="auth", last_error="token")
    db.commit()
    page = await list_scheduled(status="failed")
    assert "held_for_credits" not in page and "buy_url" not in page


#: An account Billing sells packs to.
_BUYER = SimpleNamespace(plan="starter", payg_access=False, past_due_since=None)
_ENTRY = {"post_id": "00000000-0000-0000-0000-000000000001",
          "connection_id": "00000000-0000-0000-0000-000000000002"}


# --------------------------------------------------------------------------- #
# 3. schedule_draft: already published to that account
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("delivered", ["publish_now", "scheduled"])
async def test_schedule_refuses_a_post_already_published_there(db, fake_redis, solo, delivered):
    from fastmcp.exceptions import ToolError

    from app.mcp.tools_publish import schedule_draft
    from app.models.scheduled_post import ScheduledPost
    from tests.factories import make_publish_task
    from tests.unit.mcp._publish_support import _error, _soon

    user, connection, _grant = solo
    post = make_post(db, user, content="already out", status="archived")
    if delivered == "publish_now":
        make_publish_task(db, user, post=post, connection=connection, status="success",
                          platform_post_url="https://x.com/me/status/1")
    else:
        make_scheduled_post(db, user, post=post, connection=connection, status="published",
                            scheduled_at=_on(8, day=1), platform_post_url="https://x.com/me/status/1")
    db.commit()
    before = db.query(ScheduledPost).count()

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60))
    error = _error(raised)
    assert error["code"] == "already_published" and "allow_republish=true" in error["hint"]
    # It names the account it applies to (qa round 2, E3).
    assert error["connection_id"] == str(connection.id) and error["account"] == "@me · X"
    assert "@me · X" in error["message"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == before

    body = await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60), allow_republish=True)
    assert body["status"] == "pending"


async def test_a_held_post_never_sent_schedules_again_without_the_flag(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft
    from tests.unit.mcp._publish_support import _soon

    user, connection, _grant = solo
    post = make_post(db, user, status="scheduled")
    _held(db, user, connection, post, 10)
    db.commit()
    body = await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60))
    assert body["status"] == "pending"


def test_rest_words_for_the_schedule_refusal():
    from app.api.v1_rest_text import rest_text

    hint = rest_text({"code": "already_published", "hint": "x", "hint_id": "schedule_republish"})["hint"]
    assert "POST /api/v1/drafts/{post_id}/schedule" in hint and "allow_republish=true" in hint


async def test_a_repost_already_queued_answers_already_scheduled(db, fake_redis, solo):
    """qa round 2, finding 3: the queued row is answered, not hidden behind
    already_published."""
    from app.mcp.tools_publish import schedule_draft
    from tests.unit.mcp._publish_support import _soon

    user, connection, _grant = solo
    post = make_post(db, user, status="archived")
    make_scheduled_post(db, user, post=post, connection=connection, status="published", scheduled_at=_on(8, day=1))
    queued = make_scheduled_post(db, user, post=post, connection=connection, status="pending",
                                 scheduled_at=_on(9, day=20))
    db.commit()

    body = await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60))
    assert body["already_scheduled"] is True and body["scheduled_post_id"] == str(queued.id)


async def test_failed_list_leaves_out_a_failure_the_account_got_later(db, fake_redis, solo):
    """``status="failed"`` listed a row whose post went out on
    that account after it failed (``delivery_supersede``) — an AI app read it as
    work and retried a delivery already made."""
    from app.mcp.tools_publish import list_scheduled
    from tests.factories import make_publish_task

    user, connection, _grant = solo
    now = datetime.now(timezone.utc)
    post = make_post(db, user, status="archived")
    old = _held(db, user, connection, post, 10)
    old.created_at, old.scheduled_at, old.updated_at = now - timedelta(hours=3), now - timedelta(hours=2), now - timedelta(hours=2)
    make_publish_task(db, user, post=post, connection=connection, status="success",
                      created_at=now - timedelta(hours=1))
    live = make_scheduled_post(
        db, user, post=make_post(db, user, status="scheduled"), connection=connection,
        status="failed", scheduled_at=now - timedelta(hours=2), failure_code="auth", last_error="token",
    )
    db.commit()

    failed = {item["id"] for item in (await list_scheduled(status="failed"))["items"]}
    assert failed == {str(live.id)}
    assert str(old.id) in {item["id"] for item in (await list_scheduled(status="all"))["items"]}
