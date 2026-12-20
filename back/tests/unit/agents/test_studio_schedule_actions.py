"""The SCHEDULE branch's ops on the real database (slices 2–3).

The planner is the seam: each test hands ``schedule_ops.run_plan`` the
``SchedulePlan`` a model would have returned, and the ops run the MCP operation
code with the Studio principal against this test's savepoint (``run_plan``
opens its own ``SessionLocal``; ``db.expire_all()`` makes this session see it).
No model is called.

What it holds: a post acted on comes only from the board or this turn's numbered
calendar list (an id outside both is ``unknown_post``); a time only when its
words are this turn's (else ``needs_time``); the 2-minute lead and no 30-day bound
(the user's own time, as on the web); the
per-account pace a warning carrying ``next_allowed_at``, never a refusal; schedule / queue / move /
cancel leave the calendar as their receipts say; a delete only offers the archive.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _local(minutes: int) -> datetime:
    """A UTC time ``minutes`` from now, on a whole minute."""
    at = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return at.replace(second=0, microsecond=0)


def _state(connection, message: str, posts=None, listing=None) -> dict:
    return {
        "_turn_message": message,
        "_timezone": "UTC",
        "social_connection_id": str(connection.id),
        "posts": posts or [],
        SCHEDULE_LIST_KEY: listing or [],
    }


def _board_post(connection, text="A post about tea", post_id="p1") -> dict:
    return {"id": post_id, "post": text, "parts": [text], "social_connection_id": str(connection.id),
            "updated_at": "2026-11-15T08:00:00+00:00"}


def _listing(db, user, connection):
    from app.services.studio_plan import calendar_items

    return calendar_items(db, user, [str(connection.id)])


def _plan(**op) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [op]})


@freeze_time("2030-08-07 12:00:00")  # "3 hours from now" on no day 3
def test_schedule_a_board_post_at_the_quoted_time(db, chat):
    user, connection = chat
    at = _local(180)
    state = _state(connection, "schedule it for 3 hours from now", posts=[_board_post(connection)])

    results, saved = run_plan(str(user.id), state, _plan(
        action="schedule", at_local=at.strftime("%Y-%m-%dT%H:%M"), at_quote="3 hours from now",
    ))

    assert [r["code"] for r in results] == ["scheduled"], results
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.status == "pending" and row.created_via == "chat"
    assert row.scheduled_at == at
    # Not bound to a snapshot: the composer's current version publishes (bind_snapshot=False);
    # the row carries only its acknowledged price, never confirmed parts.
    assert row.parts_confirmed_at is None
    assert (row.confirmed_settings or {}).keys() <= {"pricing_version", "base_credits", "x_root_link_surcharge",
                                                     "credits_per_delivery", "pricing_reply_to"}
    assert results[0]["scheduled_post_ids"] == [str(row.id)]
    assert saved == {"p1": str(row.post_id)}
    assert db.get(Post, row.post_id).status == "scheduled"


def test_a_time_the_user_did_not_write_is_never_used(db, chat):
    user, connection = chat
    state = _state(connection, "schedule it", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", at_local=_local(180).strftime("%Y-%m-%dT%H:%M"), at_quote="tomorrow at 9",
    ))

    assert [r["code"] for r in results] == ["needs_time"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_a_day_alone_on_an_undated_board_draft_asks_the_time_and_schedules_nothing(db, chat):
    """"schedule post 2 on friday" went out Fri 9:00, an hour no one named."""
    user, connection = chat
    friday = (_local(0) + timedelta(days=(4 - _local(0).weekday()) % 7 or 7)).replace(hour=9, minute=0)
    posts = [_board_post(connection, "Tea", "p1"), _board_post(connection, "Coffee", "p2")]
    state = _state(connection, "schedule post 2 on friday", posts=posts)

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", list="board", position=2, at_local=friday.strftime("%Y-%m-%dT%H:%M"), at_quote="on friday",
    ))

    assert [(r["code"], r["session_post_id"]) for r in results] == [("needs_time", "p2")], results
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_a_schedule_with_no_time_named_anywhere_takes_the_next_free_slot(db, chat):
    """"schedule post 3 at my best time" came as a bare schedule and asked "Which time?"."""
    user, connection = chat
    state = _state(connection, "schedule post 1 at my best time", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(action="schedule", position=1))

    assert [(r["op"], r["code"]) for r in results] == [("schedule_next_slot", "queued")], results


def _next_week(weekday: int, hour: int) -> datetime:
    """Next week's ``weekday`` (0 = Monday) at ``hour``:00 UTC."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=7 - today.weekday() + weekday, hours=hour)


@pytest.mark.parametrize(("message", "quotes"), [
    ("Schedule all three next week: Monday, Wednesday and Friday at 10:00",
     ["Monday at 10:00", "Wednesday at 10:00", "Friday at 10:00"]),
    ("Заплануй усі три на наступний тиждень: понеділок, середа, п'ятниця о 10:00",
     ["понеділок о 10:00", "середа о 10:00", "п'ятниця о 10:00"]),
    # The planner inflects the day it quotes ("…" of "…").
    ("Заплануй усі три на наступний тиждень: понеділок, середа, п'ятниця о 10:00",
     ["у понеділок о 10:00", "у середу о 10:00", "у п'ятницю о 10:00"]),
])
def test_one_time_for_several_named_days_schedules_each_post_on_its_day(db, chat, message, quotes):
    """The planner gives one op per day, each quoting its day with the one
    time ("Monday at 10:00"); an exact-span check scheduled only Friday's post and asked
    "which time?" for the rest. The quote's words in order are the user's: it stands."""
    user, connection = chat
    days = [_next_week(d, 10) for d in (0, 2, 4)]
    board = [_board_post(connection, f"Post {n} about tea", f"p{n}") for n in (1, 2, 3)]
    state = _state(connection, message, posts=board)
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "schedule", "position": n, "at_local": day.strftime("%Y-%m-%dT%H:%M"), "at_quote": quote}
        for n, (day, quote) in enumerate(zip(days, quotes), 1)
    ]})

    results, saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["scheduled"] * 3, results
    db.expire_all()
    by_draft = {row.post_id: row.scheduled_at for row in db.query(ScheduledPost).all()}
    assert [by_draft[uuid.UUID(saved[f"p{n}"])] for n in (1, 2, 3)] == days


def test_a_day_the_user_did_not_name_is_never_used(db, chat):
    user, connection = chat
    state = _state(connection, "Schedule all three next week: Monday, Wednesday and Friday at 10:00",
                   posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", position=1, at_local=_next_week(1, 10).strftime("%Y-%m-%dT%H:%M"),
        at_quote="Tuesday at 10:00",
    ))

    assert [(r["code"], r["session_post_id"]) for r in results] == [("needs_time", "p1")]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


@pytest.mark.parametrize("quote", ["у суботу о 10:00", "у середу о 11:00", "у середу о 10:30"])
def test_an_inflected_quote_still_never_passes_a_day_or_hour_not_written(db, chat, quote):
    """A1b's tolerance is the ending of a word only: another day or hour asks."""
    user, connection = chat
    state = _state(connection, "Заплануй пост 1 на середа о 10:00", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", position=1, at_local=_next_week(2, 10).strftime("%Y-%m-%dT%H:%M"), at_quote=quote,
    ))

    assert [r["code"] for r in results] == ["needs_time"]


def test_an_id_outside_the_board_and_the_list_is_refused(db, chat):
    user, connection = chat
    foreign = make_post(db, user, social_connection_id=connection.id)
    db.commit()
    state = _state(connection, "cancel that one", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="cancel", list="calendar", post_id=str(foreign.id),
    ))

    assert [r["code"] for r in results] == ["unknown_post"]


def test_the_horizon_refuses_by_code(db, chat):
    user, connection = chat
    at = _local(2)  # 1 to 2 minutes ahead: _local(1) is already past when the turn crosses a minute
    state = _state(connection, "post it then", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", at_local=at.strftime("%Y-%m-%dT%H:%M"), at_quote="then", hour_quote="then",
    ))

    assert [r["code"] for r in results] == ["too_soon"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_a_time_the_user_wrote_past_30_days_is_scheduled(db, chat):
    """The 30-day bound is an AI app's guard; the chat schedules the user's time as the web does."""
    user, connection = chat
    at = _local(60 * 24 * 60)
    state = _state(connection, "post it then", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", at_local=at.strftime("%Y-%m-%dT%H:%M"), at_quote="then", hour_quote="then",
    ))

    assert [r["code"] for r in results] == ["scheduled"], results
    db.expire_all()
    assert db.query(ScheduledPost).one().scheduled_at == at


def test_a_time_inside_the_pace_is_scheduled_with_a_warning(db, chat):
    """The user's own time is the web's rule: warned, never refused (``pace_ops.pace_for``)."""
    from app.agents.graph.schedule_finalize import result_line

    user, connection = chat
    taken = _local(240)
    other = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="Earlier post")
    make_scheduled_post(db, user, other, connection, scheduled_at=taken)
    db.commit()
    at = taken + timedelta(minutes=3)
    state = _state(connection, "schedule it right after", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule", at_local=at.strftime("%Y-%m-%dT%H:%M"), at_quote="right after", hour_quote="right after",
    ))

    assert [r["code"] for r in results] == ["scheduled"], results
    [warning] = results[0]["params"]["pace_warnings"]
    assert warning["code"] == "posting_too_often" and warning["connection_id"] == str(connection.id)
    assert warning["minutes_ago"] == 3
    assert datetime.fromisoformat(warning["next_allowed_at"]) >= taken + timedelta(minutes=10)
    db.expire_all()
    assert db.query(ScheduledPost).count() == 2
    line = result_line({"_timezone": "UTC"}, results[0], uk=False)
    assert line.startswith("Scheduled for ") and "Heads-up:" in line and "next paced time" in line


def test_queue_takes_the_next_free_slot(db, chat):
    user, connection = chat
    state = _state(connection, "queue it", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(action="schedule_next_slot"))

    assert [r["code"] for r in results] == ["queued"], results
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.scheduled_at > datetime.now(timezone.utc)
    assert results[0]["at"]


def test_a_queue_starting_no_earlier_than_a_day_waits_for_it_and_says_so(db, chat):
    """"Put these into my free slots, starting no earlier than <day>" queued them two
    days out and never said the date was dropped: the first day is kept,
    and the reply names it."""
    from app.agents.graph.schedule_finalize import result_line

    user, connection = chat
    first = (datetime.now(timezone.utc) + timedelta(days=12)).date()
    message = f"queue it, starting no earlier than {first.isoformat()}"
    state = _state(connection, message, posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule_next_slot", at_quote=f"no earlier than {first.isoformat()}",
        range={"from_date": first.isoformat()},
    ))

    assert [r["code"] for r in results] == ["queued"], results
    db.expire_all()
    row = db.query(ScheduledPost).one()
    at = row.scheduled_at if row.scheduled_at.tzinfo else row.scheduled_at.replace(tzinfo=timezone.utc)
    assert at.date() >= first
    line = result_line({"_timezone": "UTC"}, results[0], uk=False)
    assert f" from {first.strftime('%b')} {first.day}" in line, line


def test_a_first_day_the_user_did_not_write_is_asked_never_dropped(db, chat):
    user, connection = chat
    state = _state(connection, "queue it", posts=[_board_post(connection)])

    results, _saved = run_plan(str(user.id), state, _plan(
        action="schedule_next_slot", at_quote="from December 14", range={"from_date": "2026-12-14"},
    ))

    assert [r["code"] for r in results] == ["needs_from_date"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


def test_move_and_cancel_a_calendar_item(db, chat):
    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="Queued post")
    row = make_scheduled_post(db, user, post, connection, scheduled_at=_local(120))
    db.commit()
    new_at = _local(600)

    state = _state(connection, "move the first one to tonight", listing=_listing(db, user, connection))
    moved, _ = run_plan(str(user.id), state, _plan(
        action="move", list="calendar", position=1,
        at_local=new_at.strftime("%Y-%m-%dT%H:%M"), at_quote="tonight", hour_quote="tonight",
    ))
    assert [r["code"] for r in moved] == ["moved"], moved
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at == new_at

    state = _state(connection, "cancel it", listing=_listing(db, user, connection))
    cancelled, _ = run_plan(str(user.id), state, _plan(action="cancel", list="calendar", position=1))
    assert [r["code"] for r in cancelled] == ["cancelled"], cancelled
    db.expire_all()
    # The web's unschedule rules: the cancelled row goes, the post is a draft again.
    assert db.query(ScheduledPost).filter(ScheduledPost.status.in_(("pending", "reminded"))).count() == 0
    assert db.get(Post, post.id).status == "draft"


def test_a_move_past_30_days_moves_and_a_past_time_is_in_past(db, chat):
    """"move it to <45 days out>" was refused too_far; the Calendar's own PATCH has no far cap."""
    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="Queued post")
    row = make_scheduled_post(db, user, post, connection, scheduled_at=_local(120))
    db.commit()

    def move(at, quote):
        state = _state(connection, f"move the first one to {quote}", listing=_listing(db, user, connection))
        return run_plan(str(user.id), state, _plan(
            action="move", list="calendar", position=1,
            at_local=at.strftime("%Y-%m-%dT%H:%M"), at_quote=quote, hour_quote=quote,
        ))[0]

    assert [r["code"] for r in move(_local(-60), "then")] == ["in_past"]
    far = _local(60 * 24 * 45)
    assert [r["code"] for r in move(far, "then")] == ["moved"]
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at == far


def test_a_delete_archives_nothing_and_offers_the_post(db, chat):
    """Every archive is an offer: only its click archives."""
    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, content="Dated draft",
                      event_date=_local(300))
    db.commit()
    state = _state(connection, "delete the draft", listing=_listing(db, user, connection))

    results, _ = run_plan(str(user.id), state, _plan(action="delete", list="calendar", position=1))

    assert [r["code"] for r in results] == ["archive_offered"], results
    assert results[0]["params"]["_archive"]["post_id"] == str(draft.id)
    db.expire_all()
    assert db.get(Post, draft.id).status == "draft"


def test_show_calendar_counts_the_week(db, chat):
    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    make_scheduled_post(db, user, post, connection, scheduled_at=_local(24 * 60 + 30))
    db.commit()
    state = _state(connection, "show my calendar")

    results, _ = run_plan(str(user.id), state, _plan(action="show_calendar"))

    assert [r["code"] for r in results] == ["calendar_shown"]
    params = results[0]["params"]
    assert params["scheduled"] == 1
    assert params["free_slots"] > 0
    assert results[0]["connection_ids"] == [str(connection.id)]


def test_a_studio_post_for_several_accounts_goes_to_each_of_them():
    """A post written for the chat's accounts holds no account of its own (D5): its
    main is the chat's first, plus each targeted network version — seen on the
    stack when a queue took only the Bluesky version and dropped X."""
    from app.agents.graph.pipeline.op_accounts import resolve_accounts

    state = {"social_connection_id": "acc-x", "social_connection_ids": ["acc-x", "acc-bsky"]}
    post = {"id": "p3", "per_connection_settings": {"acc-bsky": {"target": True}, "acc-old": {"target": False}}}
    op = _plan(action="schedule_next_slot").operations[0]

    assert resolve_accounts(state, op, session_post=post) == ["acc-x", "acc-bsky"]
    assert resolve_accounts(state, op, session_post={"id": "p1", "social_connection_id": "acc-bsky"}) == ["acc-bsky"]
    assert resolve_accounts(state, op, session_post={"id": "p2"}) == ["acc-x"]


def test_a_card_with_every_account_taken_off_never_takes_the_chats_account():
    """the user took every account off the card — "queue it"
    naming none is for no account, never the chat's main one; a named one still is."""
    from app.agents.graph.pipeline.op_accounts import resolve_accounts

    state = {"social_connection_id": "acc-x", "social_connection_ids": ["acc-x", "acc-bsky"]}
    cleared = {"id": "p4", "social_connection_id": None, "accounts_cleared": True}

    assert resolve_accounts(state, _plan(action="schedule_next_slot").operations[0], session_post=cleared) == []
    named = _plan(action="schedule_next_slot", connection_ids=["acc-bsky"]).operations[0]
    assert resolve_accounts(state, named, session_post=cleared) == ["acc-bsky"]


def test_queueing_a_cleared_card_asks_for_an_account_and_schedules_nothing(db, chat):
    """R3-08 on the run: no draft saved, no delivery, the reply asks which account."""
    user, connection = chat
    card = {**_board_post(connection), "social_connection_id": None, "accounts_cleared": True}
    state = _state(connection, "queue it", posts=[card])

    results, saved = run_plan(str(user.id), state, _plan(action="schedule_next_slot"))

    assert [r["code"] for r in results] == ["needs_account"], results
    assert saved == {}
    assert db.query(ScheduledPost).count() == 0

    from app.agents.graph.schedule_finalize import result_line

    assert "account" in result_line(state, results[0], uk=False).lower()


def test_cancel_and_move_on_a_board_post_touch_only_the_named_account(db, chat):
    """A board post queued to X and Bluesky — "cancel it only on X" cancels X's
    delivery alone, a move named for Bluesky moves Bluesky's alone, and an account
    outside the chat is refused rather than widened to every account."""
    from tests.factories import make_bluesky_connection

    user, connection = chat
    bsky = make_bluesky_connection(db, user)
    draft = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="Both")
    first_at = _local(120)
    x_row = make_scheduled_post(db, user, draft, connection, scheduled_at=first_at)
    bsky_row = make_scheduled_post(db, user, draft, bsky, scheduled_at=first_at)
    db.commit()
    board = {**_board_post(connection, "Both"), "saved_draft_id": str(draft.id),
             "saved_revision": "2026-11-15T08:00:00+00:00"}

    def state(message):
        return {**_state(connection, message, posts=[board]),
                "social_connection_ids": [str(connection.id), str(bsky.id)]}

    refused, _ = run_plan(str(user.id), state("cancel it on my other account"), _plan(
        action="cancel", position=1, connection_ids=["not-in-this-chat"],
    ))
    assert [r["code"] for r in refused] == ["unknown_account"]
    db.expire_all()
    assert {db.get(ScheduledPost, x_row.id).status, db.get(ScheduledPost, bsky_row.id).status} == {"pending"}

    new_at = _local(600)
    moved, _ = run_plan(str(user.id), state("move the Bluesky one to tonight"), _plan(
        action="move", position=1, connection_ids=[str(bsky.id)],
        at_local=new_at.strftime("%Y-%m-%dT%H:%M"), at_quote="tonight", hour_quote="tonight",
    ))
    assert [r["code"] for r in moved] == ["moved"], moved
    db.expire_all()
    assert db.get(ScheduledPost, bsky_row.id).scheduled_at == new_at
    assert db.get(ScheduledPost, x_row.id).scheduled_at == first_at

    cancelled, _ = run_plan(str(user.id), state("cancel it only on X"), _plan(
        action="cancel", position=1, connection_ids=[str(connection.id)],
    ))
    assert [r["code"] for r in cancelled] == ["cancelled"], cancelled
    db.expire_all()
    assert db.get(ScheduledPost, bsky_row.id).status == "pending"
    assert db.query(ScheduledPost).filter(
        ScheduledPost.id == x_row.id, ScheduledPost.status.in_(("pending", "reminded"))).count() == 0
    # The reply says what happened: cancelled on X, Bluesky still queued — never
    # "back in your drafts" while a delivery is live.
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import _merge_cancels, result_line

    names = {SCHEDULE_ACCOUNTS_KEY: {str(connection.id): "x", str(bsky.id): "bluesky"}, "_timezone": "UTC"}
    assert result_line(names, cancelled[0], False) == "Cancelled on X — still queued on Bluesky."
    assert result_line(names, cancelled[0], True) == "Скасовано у X — у Bluesky пост досі в черзі."

    rest, _ = run_plan(str(user.id), state("cancel it on Bluesky too"), _plan(
        action="cancel", position=1, connection_ids=[str(bsky.id)],
    ))
    assert result_line(names, rest[0], False) == "Cancelled — the post is back in your drafts."
    assert result_line(names, rest[0], True) == "Скасовано — пост знову в чернетках."
    # Both cancelled in one turn: one line, the post's state after the last one.
    lines = [result_line(names, r, False) for r in _merge_cancels(cancelled + rest)]
    assert lines == ["Cancelled — the post is back in your drafts."]


def test_save_then_queue_in_one_plan_makes_one_draft(db, chat):
    """"save it and queue it" for a never-saved card — the queue takes the draft
    the save just made, never a second one."""
    user, connection = chat
    state = _state(connection, "save it and queue it", posts=[_board_post(connection)])
    plan = SchedulePlan.model_validate({"operations": [{"action": "save_draft"}, {"action": "schedule_next_slot"}]})

    results, saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["draft_saved", "queued"], results
    db.expire_all()
    posts = db.query(Post).filter(Post.user_id == user.id, Post.status != "session_shadow").all()
    assert len(posts) == 1
    assert saved == {"p1": str(posts[0].id)}
    assert db.query(ScheduledPost).one().post_id == posts[0].id


def test_an_ai_apps_chat_saves_drafts_and_shows_the_calendar_only(db, chat):
    """R002-rest: an AI app's turn in its chat (studio_origin "mcp") is drafts only — schedule,
    queue, publish now, move, cancel and delete are refused ``drafts_only``; a save and
    the calendar view run."""
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    user, connection = chat
    at = _local(180)
    state = {**_state(connection, "schedule it in 3 hours", posts=[_board_post(connection)]),
             STUDIO_ORIGIN_KEY: MCP_ORIGIN, "_turn": {"mcp_run": True}}
    refused_ops = [
        {"action": "schedule", "at_local": at.strftime("%Y-%m-%dT%H:%M"), "at_quote": "in 3 hours"},
        {"action": "schedule_next_slot"}, {"action": "publish_now"},
        {"action": "move", "at_local": at.strftime("%Y-%m-%dT%H:%M"), "at_quote": "in 3 hours"},
        {"action": "cancel"}, {"action": "delete"},
    ]

    results, saved = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": refused_ops}))

    assert [r["code"] for r in results] == ["drafts_only"] * len(refused_ops)
    assert saved == {}
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    assert db.query(Post).filter(Post.user_id == user.id, Post.status != "session_shadow").count() == 0

    allowed = SchedulePlan.model_validate({"operations": [{"action": "save_draft"}, {"action": "show_calendar"}]})
    results, saved = run_plan(str(user.id), state, allowed)
    assert [r["code"] for r in results] == ["draft_saved", "calendar_shown"], results
    assert list(saved) == ["p1"]
