"""The calendar fields trust what the user said earlier in the chat, and
"add it to Threads and Bluesky too" puts an already-scheduled post on those accounts.

Prod: "move my last post to today 9:30 pm" was refused, then "on X" and "I did
write 9 30 today" were planned right and code asked "Which time?" — the time was turn 1's words.
Then "add this post to my Threads and Bluesky too" answered "already scheduled". The planner is
the seam: each test hands code the plan a model returned; no model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, resolve_time, run_plan
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
from app.agents.shared.turn_quotes import (
    CHAT_MESSAGE_CHARS,
    CHAT_MESSAGES_KEPT,
    CHAT_USER_MESSAGES_KEY,
    CHAT_WHOLE_CHARS,
    quoted_this_turn,
    remember_chat_messages,
    time_words_this_turn,
    words_in_order_this_turn,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

FIRST = "On my X I have a scheduled post, the last one, for tomorrow — move it to today 9:30 pm"


def _chat(message: str, *earlier_newest_first: str) -> dict:
    state = {"_turn_message": message, "_timezone": "UTC"}
    remember_chat_messages(state, list(earlier_newest_first))
    return state


# -- turn_quotes chat mode ----------------------------------------------------------------------

def test_an_earlier_user_message_passes_only_in_chat_mode():
    state = _chat("On X", FIRST)
    assert not time_words_this_turn(state, "today 9:30 pm", asked_ok=True)
    assert time_words_this_turn(state, "today 9:30 pm", asked_ok=True, chat_ok=True)
    assert quoted_this_turn(state, "today 9:30 pm", chat_ok=True)
    assert words_in_order_this_turn(state, "move it to today 9:30", chat_ok=True)
    assert not quoted_this_turn(state, "today 9:30 pm")


def test_a_time_split_across_messages_passes_in_order_never_out_of_order():
    state = _chat("at 9", "schedule post 2 on friday")
    assert time_words_this_turn(state, "friday at 9", chat_ok=True)
    assert not time_words_this_turn(state, "9 friday", chat_ok=True)
    assert not time_words_this_turn(state, "monday at 9", chat_ok=True)


def test_words_no_user_message_holds_never_pass():
    """An assistant reply is never in the chat's user messages: its proposed time fails."""
    state = _chat("ok", FIRST)
    assert not time_words_this_turn(state, "tomorrow at 10:00", chat_ok=True)
    assert not quoted_this_turn(state, "Which time?", chat_ok=True)


def test_the_chat_messages_are_capped_oldest_first():
    messages = [f"message {n}" for n in range(30)]  # newest first, as earlier_user_messages gives them
    state = {}
    remember_chat_messages(state, [*messages[:1], "x" * (CHAT_WHOLE_CHARS + 50), *messages[1:]])
    kept = state[CHAT_USER_MESSAGES_KEY]
    assert len(kept) == CHAT_MESSAGES_KEPT
    assert kept[-1] == "message 0" and kept[0] == f"message {CHAT_MESSAGES_KEPT - 2}"
    assert max(map(len, kept)) == CHAT_MESSAGE_CHARS


def test_the_newest_long_messages_are_kept_whole():
    """A 7,150-character two-part video prompt was kept to its first 2,000, so its
    "…" was no longer the user's next turn. The newest stay whole within the budget; older clipped."""
    paste, old = "y" * 7150, "z" * (CHAT_WHOLE_CHARS - 7150 + 1)
    state = {}
    remember_chat_messages(state, ["ok", paste, old, "z" * 3000])
    assert state[CHAT_USER_MESSAGES_KEY] == ["z" * CHAT_MESSAGE_CHARS, old[:CHAT_MESSAGE_CHARS], paste, "ok"]
    from app.schemas.session import MAX_CHAT_MESSAGE_CHARS
    assert CHAT_WHOLE_CHARS >= MAX_CHAT_MESSAGE_CHARS  # the newest earlier message is never clipped


def test_resolve_time_takes_an_earlier_user_messages_time():
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT21:30")
    op = ScheduleOp(action="move", list="calendar", position=1, at_local=at, at_quote="today 9:30 pm")
    assert resolve_time(_chat("I did write 9 30 today", FIRST), op) is not None
    # Words only an assistant reply held ("did you mean 9:30 pm?") are no user's: asked.
    assert resolve_time(_chat("On X", "move my last post"), op) is None


# -- add an already-scheduled post to more accounts ---------------------------------------------

@pytest.fixture()
def accounts(db, monkeypatch):
    from tests.factories import (make_bluesky_connection, make_credit_purchase, make_threads_connection,
                                 make_user, make_x_connection)
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    # Three accounts in use: no plan's account cap under test here.
    monkeypatch.setattr("app.services.plan_limits.connections.social_account_limit", lambda *a, **kw: None, raising=False)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    threads = make_threads_connection(db, user)
    bsky = make_bluesky_connection(db, user)
    db.commit()
    return user, x, threads, bsky


def _at(minutes: int) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).replace(second=0, microsecond=0)


def _scheduled_on_x(db, user, x, at):
    from tests.factories import make_post, make_scheduled_post

    post = make_post(db, user, social_connection_id=x.id, status="scheduled", content="Launch day")
    make_scheduled_post(db, user, post, x, scheduled_at=at)
    db.commit()
    return post


def _state(db, user, accounts_, message, *earlier):
    from app.services.studio_plan import calendar_items

    user_, x, threads, bsky = accounts_
    state = _chat(message, *earlier)
    state.update({"_user_id": str(user.id), "social_connection_id": str(x.id), "posts": [],
                  "_connected_accounts": [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                          for c in (x, threads, bsky)],
                  SCHEDULE_LIST_KEY: calendar_items(db, user, [str(c.id) for c in (x, threads, bsky)])})
    return state


def _rows(db, post):
    from app.models.scheduled_post import ScheduledPost

    db.expire_all()
    return {str(r.social_connection_id): r.scheduled_at for r in db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.status.in_(("pending", "reminded"))).all()}


@pytest.mark.db
def test_add_accounts_with_no_time_schedules_them_at_the_posts_own_time(db, fake_redis, accounts):  # noqa: F811
    user, x, threads, bsky = accounts
    at = _at(240)
    post = _scheduled_on_x(db, user, x, at)
    state = _state(db, user, accounts, "Add this post to my Threads and Bluesky too")

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "list": "calendar", "position": 1, "connection_ids": [str(threads.id), str(bsky.id)]},
    ]}))

    assert [(r["op"], r["code"]) for r in results] == [("schedule", "scheduled")], results
    assert set(results[0]["connection_ids"]) == {str(threads.id), str(bsky.id)}
    assert _rows(db, post) == {str(x.id): at, str(threads.id): at, str(bsky.id): at}


@pytest.mark.db
def test_add_accounts_with_a_new_time_moves_the_post_and_schedules_them_there(db, fake_redis, accounts):  # noqa: F811
    user, x, threads, bsky = accounts
    post = _scheduled_on_x(db, user, x, _at(240))
    new_at = (_at(24 * 60)).replace(hour=9, minute=0)
    state = _state(db, user, accounts, "put it on Bluesky too, at 9")

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "list": "calendar", "position": 1, "connection_ids": [str(bsky.id)],
         "at_local": new_at.strftime("%Y-%m-%dT%H:%M"), "at_quote": "at 9"},
    ]}))

    assert [r["code"] for r in results] == ["moved", "scheduled"], results
    assert _rows(db, post) == {str(x.id): new_at, str(bsky.id): new_at}


@pytest.mark.db
def test_every_account_named_already_on_the_post_is_already_scheduled(db, fake_redis, accounts):  # noqa: F811
    user, x, threads, bsky = accounts
    at = _at(240)
    post = _scheduled_on_x(db, user, x, at)
    state = _state(db, user, accounts, "schedule it on X")

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "list": "calendar", "position": 1, "connection_ids": [str(x.id)]},
    ]}))

    assert [r["code"] for r in results] == ["already_scheduled"], results
    assert _rows(db, post) == {str(x.id): at}


@pytest.mark.db
def test_a_queued_board_post_takes_the_added_account_at_its_own_time(db, fake_redis, accounts):  # noqa: F811
    user, x, threads, bsky = accounts
    at = _at(240)
    post = _scheduled_on_x(db, user, x, at)
    board = {"id": "p1", "post": "Launch day", "parts": ["Launch day"], "social_connection_id": str(x.id),
             "updated_at": "2026-11-15T08:00:00+00:00", "saved_draft_id": str(post.id),
             "saved_revision": "2026-11-15T08:00:00+00:00"}
    state = {**_state(db, user, accounts, "add it to Bluesky too"), "posts": [board]}

    results, _ = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "position": 1, "connection_ids": [str(bsky.id)]},
    ]}))

    assert [(r["op"], r["code"]) for r in results] == [("schedule", "scheduled")], results
    assert _rows(db, post) == {str(x.id): at, str(bsky.id): at}


# --: spans from several messages; an op on no post ---------------------------------

def test_a_quote_joining_spans_of_several_messages_passes_span_by_span():
    state = _chat("А той що про прогулянки — на неділю, на той самий час", "Перенеси пост на суботу на 14:00")
    quote = "на неділю, на той самий час … на суботу на 14:00"
    assert time_words_this_turn(state, quote, chat_ok=True)
    assert time_words_this_turn(state, quote.replace(" … ", "; "), chat_ok=True)
    assert quoted_this_turn(state, quote, chat_ok=True)
    # Every span must be the user's: one they never wrote fails the whole quote, and outside chat mode
    # the joined quote is one span as before.
    assert not time_words_this_turn(state, "на неділю … на понеділок о 9:00", chat_ok=True)
    assert not time_words_this_turn(state, quote, asked_ok=True)


def _two_on_calendar() -> dict:
    rows = [{"kind": "scheduled", "post_id": p, "connection_id": "c-x", "connection_ids": ["c-x"],
             "at": f"2026-11-2{d}T10:00:00+00:00", "preview": p, "status": "pending"} for p, d in (("p1", 5), ("p2", 6))]
    return {"_turn_message": "Перенеси пост на суботу на 14:00", "_timezone": "UTC", "posts": [],
            SCHEDULE_LIST_KEY: rows}


def test_an_op_on_no_post_asks_which_of_the_calendar_posts():
    from app.agents.graph.pipeline.schedule_targets import unnamed_post

    move = {"action": "move", "at_local": "2026-11-28T14:00", "at_quote": "на суботу на 14:00"}
    plan = unnamed_post(_two_on_calendar(), SchedulePlan.model_validate({"operations": [move],
                                                                          "error_code": "needs_post"}))
    assert plan.operations == [] and plan.error_code == "needs_post" and plan.calendar_candidates == [1, 2]
    # One post it can be: the op acts on it.
    one = {**_two_on_calendar()}
    one[SCHEDULE_LIST_KEY] = one[SCHEDULE_LIST_KEY][:1]
    plan = unnamed_post(one, SchedulePlan.model_validate({"operations": [move]}))
    assert [(o.list, o.position) for o in plan.operations] == [("calendar", 1)] and plan.error_code == ""
    # An op that names its post is left as it is.
    assert unnamed_post(_two_on_calendar(), SchedulePlan.model_validate(
        {"operations": [{**move, "list": "calendar", "position": 2}]})) is None


@pytest.mark.db
def test_a_search_shows_a_listed_posts_longer_preview(db, fake_redis, accounts):  # noqa: F811
    """Walk: "my draft about evening walks" — its words sat past the line's first 100 characters,
    so the planner took a "morning walk" draft. A search shows the listed line's longer text."""
    from app.agents.graph.pipeline.schedule import run_search
    from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
    from tests.factories import make_post

    user, x, threads, bsky = accounts
    text = "When the day runs on autopilot, even its quiet moments disappear. " * 2 + "An evening walk helps."
    make_post(db, user, social_connection_id=x.id, status="draft", content=text)
    db.commit()
    state = _state(db, user, accounts, "Schedule my draft about evening walks for tomorrow 18:00")
    line = next(i for i in state[SCHEDULE_LIST_KEY] if i["kind"] == "draft")
    assert "evening walk" not in line["preview"]

    find = SchedulePlan.model_validate({"operations": [], "find": {"keywords": ["evening walk"]}}).find
    assert run_search(str(user.id), state, find)
    found = [state[SCHEDULE_LIST_KEY][n - 1] for n in state["_schedule_found"]["numbers"]]
    assert any("evening walk" in i["preview"] for i in found)
    assert len(state[SCHEDULE_LIST_KEY]) == len(_state(db, user, accounts, "")[SCHEDULE_LIST_KEY])  # not listed twice


def test_the_words_naming_which_post_are_never_its_new_time():
    """"…" → which one? → "…": the planner
    took "…" (where the post is now) as the new time and lost "…"."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    at = (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
    state = _chat("другий, з вівторка", "Перенеси пост про каву на середу")
    target = ("calendar", {"at": (now + timedelta(days=1)).isoformat()})  # the post's own time, kept
    wrong = ScheduleOp(action="move", list="calendar", position=2, at_local=at, at_quote="з вівторка",
                       pick_quote="другий, з вівторка")
    assert resolve_time(state, wrong, target) is None
    right = wrong.model_copy(update={"at_quote": "на середу"})
    assert resolve_time(state, right, target) is not None
    assert resolve_time(state, right) is None  # no own time and no hour named: "which time?"
