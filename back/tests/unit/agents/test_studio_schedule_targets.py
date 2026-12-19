"""Which post a SCHEDULE turn means and where a queue lands.

Real-model QA on the worktree stack: "cancel post 2" on a queued post answered
"That post isn't scheduled" (the planner read "post 2" as CALENDAR item 2, a dated
draft); "move it to Friday 9am" right after scheduling found no post; "queue post 2"
put post 2 on post 1's placed slot. The planner is the seam: each test hands
``run_plan`` the plan a model returns now that it sees each board post's standing,
or checks the facts it is shown. No model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.last_created import (
    LAST_ACTED_KEY,
    LAST_CREATED_KEY,
    PENDING_ACTED_KEY,
    last_acted_ids,
    start_turn_created,
)
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.schedule_targets import (
    acted_board_ids,
    board_candidates,
    board_standing_block,
    which_one_line,
)
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _at(hours: int) -> datetime:
    at = datetime.now(timezone.utc) + timedelta(hours=hours)
    return at.replace(minute=0, second=0, microsecond=0)


def _utc(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _plan(**op) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [op]})


def _board(connection, n: int, draft=None) -> dict:
    post = {"id": f"p{n}", "post": f"Post {n}", "parts": [f"Post {n}"],
            "social_connection_id": str(connection.id), "updated_at": "2026-11-15T08:00:00+00:00"}
    if draft is not None:
        post.update(saved_draft_id=str(draft.id), saved_revision=post["updated_at"])
    return post


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _two_placed(db, user, connection):
    """Post 1 placed sooner, post 2 a day later: a Studio plan, one a day."""
    first = make_post(db, user, social_connection_id=connection.id, content="Post 1", event_date=_at(26))
    second = make_post(db, user, social_connection_id=connection.id, content="Post 2", event_date=_at(50))
    db.commit()
    return first, second


def _state(connection, message, posts, **extra) -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(connection.id),
            "posts": posts, SCHEDULE_LIST_KEY: [], **extra}


@pytest.mark.db
def test_queue_keeps_the_posts_own_placed_slot(db, chat):
    user, connection = chat
    first, second = _two_placed(db, user, connection)
    state = _state(connection, "queue post 2", [_board(connection, 1, first), _board(connection, 2, second)])

    results, _ = run_plan(str(user.id), state, _plan(action="schedule_next_slot", position=2))

    assert [(r["op"], r["code"]) for r in results] == [("schedule_next_slot", "queued")], results
    assert results[0]["params"]["slot"] == "placed"
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.post_id == second.id
    assert _utc(row.scheduled_at) == _utc(second.event_date)

    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import result_line

    names = {SCHEDULE_ACCOUNTS_KEY: {str(connection.id): "x"}, "_timezone": "UTC"}
    assert result_line(names, results[0], False).endswith("on X — the time it was planned for.")


@pytest.mark.db
def test_queue_of_an_undated_post_never_lands_on_a_placed_drafts_day(db, chat):
    user, connection = chat
    placed = make_post(db, user, social_connection_id=connection.id, content="Post 1", event_date=_at(26))
    db.commit()
    state = _state(connection, "queue post 2", [_board(connection, 1, placed), _board(connection, 2)])

    results, _ = run_plan(str(user.id), state, _plan(action="schedule_next_slot", position=2))

    assert [r["code"] for r in results] == ["queued"], results
    assert results[0]["params"]["slot"] == "spread"
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert _utc(row.scheduled_at).date() != _utc(placed.event_date).date()


@pytest.mark.db
def test_cancel_post_2_cancels_the_queued_board_post(db, chat):
    """'post 2' is the board's second post: queued, it is cancelled and a draft again."""
    user, connection = chat
    first, second = _two_placed(db, user, connection)
    board = [_board(connection, 1, first), _board(connection, 2, second)]
    run_plan(str(user.id), _state(connection, "queue post 2", board), _plan(action="schedule_next_slot", position=2))

    results, _ = run_plan(str(user.id), _state(connection, "cancel post 2", board),
                          _plan(action="cancel", list="board", position=2))

    assert [r["code"] for r in results] == ["cancelled"], results
    assert results[0]["params"]["draft"] is True
    db.expire_all()
    assert db.query(ScheduledPost).filter(ScheduledPost.status.in_(("pending", "reminded"))).count() == 0
    assert db.get(Post, second.id).status == "draft"


@pytest.mark.db
def test_it_with_nothing_selected_is_the_post_the_last_turn_acted_on(db, chat):
    user, connection = chat
    first, second = _two_placed(db, user, connection)
    board = [_board(connection, 1, first), _board(connection, 2, second)]
    run_plan(str(user.id), _state(connection, "queue post 2", board), _plan(action="schedule_next_slot", position=2))

    results, _ = run_plan(str(user.id), _state(connection, "cancel it", board, **{LAST_ACTED_KEY: ["p2"]}),
                          _plan(action="cancel"))

    assert [r["code"] for r in results] == ["cancelled"], results
    assert results[0]["post_id"] == str(second.id)
    # With no such fact the same plan names no post: never a guess between two.
    results, _ = run_plan(str(user.id), _state(connection, "cancel it", board), _plan(action="cancel"))
    assert [r["code"] for r in results] == ["unknown_post"]


def test_the_planner_sees_each_board_posts_standing_and_its_calendar_number():
    from app.agents.graph.pipeline.schedule import _calendar_block

    posts = [{"id": "p1", "saved_draft_id": "d1"}, {"id": "p2", "saved_draft_id": "d2"}, {"id": "p3"}]
    listing = [
        {"kind": "scheduled", "post_id": "d2", "connection_id": "c1", "at": "2026-11-16T19:00:00+00:00",
         "scheduled_post_id": "s1", "preview": "Two"},
        {"kind": "draft", "post_id": "d1", "connection_id": "c1", "at": "2026-11-16T19:00:00+00:00", "preview": "One"},
        {"kind": "draft", "post_id": "other", "connection_id": "c1", "at": "2026-11-17T09:00:00+00:00", "preview": "?"},
    ]
    state = {"posts": posts, LAST_ACTED_KEY: ["p2"]}
    names = {"c1": "x @me"}

    block = board_standing_block(state, listing, names).splitlines()

    assert block[0] == "post 1 id=p1: DATED DRAFT Mon Nov 16, 19:00 (CALENDAR [2]) — not scheduled"
    assert block[1] == ("post 2 id=p2 [LAST ACTED]: SCHEDULED (queued or timed): "
                        "Mon Nov 16, 19:00 on x @me (CALENDAR [1])")
    assert block[2] == "post 3 id=p3: not saved yet — not scheduled"
    calendar = _calendar_block(listing, names, {"d1": 1, "d2": 2})
    # Each line at the user's local weekday, date and time: "my Monday post" reads off it.
    assert "[1] Mon Nov 16, 19:00 SCHEDULED on x @me post_id=d2 = board post 2: Two" in calendar
    assert "[3] Tue Nov 17, 09:00 DRAFT on x @me post_id=other: ?" in calendar


def test_the_schedule_planner_reads_post_n_as_the_board():
    from app.agents.graph.pipeline.schedule import _SCHEDULE_PLANNER_INSTRUCTION as prompt

    assert 'Never read "post N" as\n  CALENDAR item N' in prompt
    assert "[LAST ACTED]" in prompt and "candidates=" in prompt
    # "post 3" answering "Which one: post 1 or post 3?" runs the action asked before.
    assert "plan the action the user asked for just before" in prompt


def test_an_ambiguous_target_asks_which_one_with_the_boards_numbers():
    from app.agents.graph.schedule_finalize import _nothing_line

    plan = SchedulePlan.model_validate({"operations": [], "error_code": "needs_post",
                                        "candidates": [1, "3", 9, 0, None]})
    assert plan.candidates == [1, 3, 9]
    assert board_candidates({"posts": [{}, {}, {}]}, plan.candidates) == [1, 3]
    assert _nothing_line({"error_code": "needs_post", "candidates": [1, 3]}, False) == "Which one: post 1 or post 3?"
    assert _nothing_line({"error_code": "needs_post", "candidates": [1, 2, 3]}, True) == \
        "Який саме: пост 1, пост 2 чи пост 3?"
    # One candidate or none: the old "tell me its number".
    assert which_one_line([2], False) == ""
    assert _nothing_line({"error_code": "needs_post", "candidates": []}, False).startswith("I couldn't find")


def test_the_last_acted_post_is_the_next_turns_fact_once():
    state = {"posts": [{"id": "p1", "saved_draft_id": "d1"}, {"id": "p2"}]}
    results = [{"op": "cancel", "code": "cancelled", "post_id": "d1"},
               {"op": "schedule", "code": "needs_time", "session_post_id": "p2"},
               {"op": "show_calendar", "code": "calendar_shown"}]
    assert acted_board_ids(state, results) == ["p1", "p2"]

    state[PENDING_ACTED_KEY] = ["p2"]
    start_turn_created(state)
    assert last_acted_ids(state) == ["p2"] and state[PENDING_ACTED_KEY] is None
    start_turn_created(state)
    assert last_acted_ids(state) == []
    # A create turn's posts stand in when the last turn acted on none.
    state[LAST_CREATED_KEY] = {"post_ids": ["p1", "gone"], "request": "", "count": 1}
    assert last_acted_ids(state) == ["p1"]


def test_a_single_post_reply_names_the_posts_board_number():
    """11-16 QA: "cancel post 3" answered "Cancelled — the post is back in your drafts."
    and two posts cancelled in one turn read as one line. Each result carries its
    board number (read before an archive renumbers the board), and the line names it
    in the user's language; a calendar post off the board keeps the plain line."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.pipeline.schedule_targets import number_results
    from app.agents.graph.schedule_finalize import _merge_cancels, result_line

    state = {
        "posts": [{"id": "a"}, {"id": "b", "saved_draft_id": "d-b"}, {"id": "c", "saved_draft_id": "d-c"}],
        SCHEDULE_ACCOUNTS_KEY: {"x1": "x", "bs1": "bluesky"}, "_timezone": "UTC",
    }
    at = "2026-11-18T20:00:00+00:00"
    results = [
        {"op": "cancel", "ok": True, "code": "cancelled", "post_id": "d-c", "connection_ids": ["x1", "bs1"],
         "params": {"draft": True}},
        {"op": "cancel", "ok": True, "code": "cancelled", "session_post_id": "b", "post_id": "d-b",
         "connection_ids": ["x1"], "params": {"still_live": ["bs1"]}},
        {"op": "schedule_next_slot", "ok": True, "code": "queued", "session_post_id": "a",
         "connection_ids": ["x1", "bs1"], "at": at, "params": {"slot": "placed"}},
        {"op": "move", "ok": True, "code": "moved", "post_id": "elsewhere", "at": at},
    ]
    number_results(state, results)
    assert [r.get("board_n") for r in results] == [3, 2, 1, None]

    en = [result_line(state, r, False) for r in _merge_cancels(results)]
    assert en == [
        "Cancelled post 3 — it's back in your drafts.",
        "Cancelled post 2 on X — still queued on Bluesky.",
        "Queued post 1 for Wed Nov 18, 20:00 on X, Bluesky — the time it was planned for.",
        "Moved to Wed Nov 18, 20:00.",
    ]
    uk = [result_line(state, r, True) for r in _merge_cancels(results)]
    assert uk[:2] == ["Пост 3 скасовано — він знову в чернетках.", "Пост 2 скасовано у X — у Bluesky він досі в черзі."]
    assert uk[2].startswith("Пост 1 у черзі на ср 18 лист., 20:00 у X, Bluesky")
