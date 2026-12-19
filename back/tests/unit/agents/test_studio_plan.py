"""The planner's list keeps a dated draft on no account.

An unschedule whose account lived only on the delivery leaves a dated draft with no
account (no ``social_connection_id``, no target version). ``studio_plan._dated_drafts``
kept a dated draft only when its accounts met the chat's, so "edit my Friday draft"
missed it. It is now listed as an undated one on no account is — ``connection_id``
None, ``connection_ids`` [] — while another account's draft stays out; opening and
scheduling it work as for that undated one (a schedule takes the chat's account). No
model is called: each test hands ``run_plan`` the plan a model would return.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, run_plan, take_board_posts
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_bluesky_connection, make_credit_purchase, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    other = make_x_connection(db, user, platform_user_id="9", platform_username="elsewhere")
    in_two_days = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)
    loose = make_post(db, user, content="Friday draft on no account", event_date=in_two_days)
    make_post(db, user, social_connection_id=other.id, content="Another account's dated draft",
              event_date=in_two_days + timedelta(hours=1))
    db.commit()
    return user, connection, other, loose


def _listing(db, user, ids):
    from app.services.studio_plan import calendar_items

    return calendar_items(db, user, [str(i) for i in ids])


def test_a_dated_draft_on_no_account_is_listed_and_another_accounts_is_not(db, chat):
    user, connection, other, loose = chat

    listing = _listing(db, user, [connection.id])

    assert [i["post_id"] for i in listing] == [str(loose.id)]
    item = listing[0]
    assert item["kind"] == "draft" and item["at"] and not item.get("undated")
    assert item["connection_id"] is None and item["connection_ids"] == []
    assert item["preview"] == "Friday draft on no account"
    # With the other account in the chat its draft is listed too, on that account.
    both = _listing(db, user, [connection.id, other.id])
    assert len(both) == 2 and both[1]["connection_ids"] == [str(other.id)]


def test_the_plan_tab_and_its_first_week_skip_it_without_failing(db, chat):
    from app.services.studio_plan import chat_first_at, week_plan

    user, connection, _other, loose = chat
    start = datetime.now(timezone.utc)

    items = week_plan(db, user, [str(connection.id)], start, chat_post_ids=[str(loose.id)])
    assert not [i for i in items if i["kind"] != "slot"]  # no account row to sit on
    assert chat_first_at(db, user, [str(connection.id)], start, [str(loose.id)]) is None


def test_it_opens_onto_the_board_and_schedules_on_the_chats_account(db, chat):
    user, connection, _other, loose = chat
    state = {"_turn_message": "open my Friday draft", "_timezone": "UTC",
             "social_connection_id": str(connection.id), "social_connection_ids": [str(connection.id)], "posts": [],
             SCHEDULE_LIST_KEY: _listing(db, user, [connection.id])}

    results, _saved = run_plan(str(user.id), state, SchedulePlan.model_validate(
        {"operations": [{"action": "open", "list": "calendar", "position": 1}]}))
    assert [r["code"] for r in results] == ["opened"], results
    opened = take_board_posts(results)
    assert [p.get("saved_draft_id") for p in opened] == [str(loose.id)]
    assert not opened[0].get("social_connection_id")  # on no account: a schedule takes the chat's

    at = datetime.now(timezone.utc) + timedelta(days=3)
    state.update({"_turn_message": "schedule it for 10:00", "posts": [],
                  SCHEDULE_LIST_KEY: _listing(db, user, [connection.id])})
    results, _saved = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "list": "calendar", "position": 1,
         "at_local": at.strftime("%Y-%m-%dT10:00"), "at_quote": "for 10:00"}]}))

    assert [r["code"] for r in results] == ["scheduled"], results
    db.expire_all()
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == loose.id).all()
    assert [r.social_connection_id for r in rows] == [connection.id]
    assert db.get(Post, loose.id).status == "scheduled"
