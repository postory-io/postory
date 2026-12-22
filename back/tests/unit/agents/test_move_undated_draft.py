"""A move of a chat post saved as an undated draft gives it the day asked.

"Make that post shorter and put it on the calendar for Friday 11:00" on a post just written: the
agent planned a ``move``, which the board's branch refused ("Post 1 isn't scheduled") while the same draft picked
from the calendar list was dated; or a ``schedule``, which with no account connected dropped the day ("connect one, then
ask me again") though a new post placed there is dated. Both date it, saved or not; it stays a draft, and the reply and
the card say so.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2.actions import ScheduleAction
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.pipeline.schedule_board import PLACEMENT_KEY, settle_board
from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.schedule_finalize import result_line
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_bluesky_connection, make_credit_purchase, make_post, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _asked(user, op: str, posts: list[dict]) -> tuple[dict, SchedulePlan, datetime]:
    at = (datetime.now(timezone.utc) + timedelta(days=3)).replace(hour=11, minute=0, second=0, microsecond=0)
    state = {"posts": posts, "_timezone": "UTC", "_user_id": str(user.id),
             "_turn_message": "make it shorter and put it on the calendar for Friday 11:00"}
    action = ScheduleAction.model_validate({"kind": "schedule", "op": op, "targets": ["1"],
                                            "at": at.strftime("%Y-%m-%dT%H:%M")})
    return state, SchedulePlan.model_validate({"operations": schedule_ops(action, Targets(["p1"], []))}), at


def _user(db, connected: bool):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    return user, make_bluesky_connection(db, user) if connected else None


def _dated(db, user, state, results, at) -> Post:
    """The user's one post: a draft on that day, nothing going out, its card a draft's."""
    db.expire_all()
    [post] = db.query(Post).filter_by(user_id=user.id).all()
    assert post.event_date == at and post.status == "draft"
    assert db.query(ScheduledPost).filter_by(user_id=user.id).count() == 0
    settle_board(state, results)
    assert state["posts"][0][PLACEMENT_KEY]["state"] == "draft_saved"
    return post


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.parametrize("connected", [False, True])
def test_a_move_dates_an_undated_board_draft_and_keeps_it_a_draft(db, fake_redis, connected, saved):  # noqa: F811
    user, connection = _user(db, connected)
    card = {"id": "p1", "post": "Soup of the day"}
    if saved:
        made = datetime.now(timezone.utc) - timedelta(minutes=5)
        draft = make_post(db, user, social_connection_id=connection.id if connection else None,
                          content="Soup of the day", created_at=made, event_date=made)
        card["saved_draft_id"] = str(draft.id)
    db.commit()
    state, plan, at = _asked(user, "move", [card])

    results, _ = run_plan(str(user.id), state, plan)

    assert [(r["code"], r["ok"]) for r in results] == [("moved", True)]
    _dated(db, user, state, results, at)
    assert result_line(state, results[0], False).endswith("It is a draft — not scheduled to publish.")


def test_a_schedule_with_no_account_connected_dates_the_draft_and_says_what_publishes_it(db, fake_redis):  # noqa: F811
    user, _none = _user(db, False)
    db.commit()
    state, plan, at = _asked(user, "schedule", [{"id": "p1", "post": "Soup of the day"}])

    results, saved = run_plan(str(user.id), state, plan)

    assert [(r["code"], r["ok"]) for r in results] == [("draft_saved", True)]
    post = _dated(db, user, state, results, at)
    assert str(post.id) in str(saved)
    line = result_line(state, results[0], False)
    assert "it is not scheduled. To publish it, connect an account on the Channels page." in line


def test_a_schedule_with_an_account_to_choose_still_asks_which(db, fake_redis):  # noqa: F811
    user, _connection = _user(db, True)
    db.commit()
    state, plan, _at = _asked(user, "schedule", [{"id": "p1", "post": "Soup of the day"}])

    results, _ = run_plan(str(user.id), state, plan)

    assert [(r["code"], r["ok"]) for r in results] == [("needs_account", False)]
    assert db.query(Post).filter_by(user_id=user.id).count() == 0
