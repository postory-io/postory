"""Where a Studio create turn puts its new posts on the real database.

* ``publish/slot_spread.spread``: posts go to the account's free slots one a day
  (``per_day``), 2 hours from every other post, around the dated drafts and queued
  deliveries already there;
* ``studio_placement``: an AI app's chat (server-written ``placement_default``)
  saves each new post as a draft dated at its own slot — ``Post.event_date`` only,
  no delivery; a plan's placement counts only when its quote is this turn's words,
  and a time only when its words are (``schedule_at`` with no quoted time saves
  nothing and asks);
* ``create_place_node``: the graph node places the posts the turn staged, marks
  them saved, adds the reply's lines and the receipt cards, and offers the image
  the user asked for (an ``image_offer`` card; nothing generated).

``create_place`` opens its own ``SessionLocal``; ``db.expire_all()`` makes this
session see what it wrote. No model is called.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.create_place import (
    PLAN_ACTIONS_KEY,
    create_place_node,
    image_cards,
    remember_plan_actions,
)
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.graph.pipeline.schedule_ops import chat_zone
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_DRAW_QUEUE_KEY
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.publish import queue
from app.services.publish.slot_spread import spread
from app.services.studio_placement import place, resolve
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

H = timedelta(hours=1)


def _monday(weeks: int = 1) -> datetime:
    """A Monday 00:00 UTC ``weeks`` ahead (the user's calendar is UTC)."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=7 * weeks - today.weekday())


@pytest.fixture()
def account(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id, slots=[s.as_dict() for s in queue.every_day(("10:00", "16:00"))],
    ))
    db.commit()
    return user, conn


def _state(conn, message="write three posts", default=None, **extra) -> dict:
    return {
        "_turn_message": message, "_timezone": "UTC", "social_connection_id": str(conn.id),
        "posts": [], "placement_default": default, **extra,
    }


def _session_post(conn, n: int) -> dict:
    return {"id": f"p{n}", "post": f"Post number {n} about tea", "parts": None,
            "social_connection_id": str(conn.id), "updated_at": "2026-11-15T08:00:00+00:00"}


# --------------------------------------------------------------------------- #
# spread
# --------------------------------------------------------------------------- #
def test_three_posts_land_on_three_days_in_the_saved_slots(db, account):
    _user, conn = account
    monday = _monday()
    got = spread(db, [conn], 3, now=monday - 2 * H)
    assert got == [monday + 10 * H, monday + 34 * H, monday + 58 * H]


def test_two_a_day_takes_both_slots_of_a_day(db, account):
    _user, conn = account
    monday = _monday()
    assert spread(db, [conn], 3, per_day=2, now=monday - 2 * H) == [monday + 10 * H, monday + 16 * H, monday + 34 * H]


def test_a_day_with_a_dated_draft_is_full_and_a_delivery_keeps_two_hours_clear(db, account):
    user, conn = account
    monday = _monday()
    make_post(db, user, social_connection_id=conn.id, status="draft", event_date=monday + 12 * H)
    make_scheduled_post(db, user, make_post(db, user), conn, scheduled_at=monday + 24 * H + 11 * H)
    db.commit()
    # Monday holds a dated draft (one a day); Tuesday 10:00 is an hour from a queued
    # delivery and Tuesday then holds one post: Wednesday 10:00 is the first free slot.
    assert spread(db, [conn], 1, now=monday - 2 * H) == [monday + 58 * H]
    # Two a day: Monday 10:00 (2 h from the draft is clear), then Monday is full and
    # Tuesday 10:00 an hour from the delivery: Tuesday 16:00.
    assert spread(db, [conn], 2, per_day=2, now=monday - 2 * H) == [monday + 10 * H, monday + 40 * H]


def test_an_undated_draft_holds_no_slot_and_is_not_on_the_plan(db, account):
    """A draft saved with no time has its creation time as ``event_date`` (the
    column's default): it takes no slot and has no place on the Plan's grid."""
    from app.services.studio_plan import week_plan

    user, conn = account
    monday = _monday()
    at = monday + 10 * H
    undated = make_post(db, user, social_connection_id=conn.id, status="draft", event_date=at, created_at=at)
    db.commit()
    assert spread(db, [conn], 1, now=monday - 2 * H) == [monday + 10 * H]
    items = week_plan(db, user, [conn.id], monday)
    assert not any(item.get("post_id") == str(undated.id) for item in items)
    assert any(item["kind"] == "slot" and item["at"] == at for item in items)


def test_the_other_accounts_calendar_counts_too(db, account):
    user, conn = account
    bsky = make_bluesky_connection(db, user)
    monday = _monday()
    make_post(db, user, social_connection_id=bsky.id, status="draft", event_date=monday + 9 * H)
    db.commit()
    assert spread(db, [conn, bsky], 1, now=monday - 2 * H) == [monday + 34 * H]


def test_a_first_day_holds_every_spread_slot_after_it(db, account):
    _user, conn = account
    monday = _monday()
    # From Wednesday: Mon and Tue are free but before it.
    assert spread(db, [conn], 2, now=monday - 2 * H, after=monday + 48 * H) == [monday + 58 * H, monday + 82 * H]


# --------------------------------------------------------------------------- #
# resolve
# --------------------------------------------------------------------------- #
def test_a_plan_placement_counts_only_when_its_words_are_this_turn(account):
    _user, conn = account
    state = _state(conn, message="write two posts and put them in my free slots",
                   default={"kind": "drafts", "per_day": 1, "count": 2})
    quoted = resolve(state, {"placement": "free_slots", "placement_quote": "put them in my free slots"})
    assert quoted == {"kind": "free_slots", "per_day": 1, "at": None, "after": None, "from_ok": True, "source": "plan"}
    invented = resolve(state, {"placement": "schedule_free_slots", "placement_quote": "schedule them all"})
    assert invented["kind"] == "drafts" and invented["source"] == "default"
    assert resolve(_state(conn), {"placement": "free_slots", "placement_quote": "not said"}) is None


def test_retired_calendar_preset_is_ignored_but_explicit_requests_and_mcp_defaults_work(account):
    _user, conn = account
    state = _state(
        conn, message="write two posts and put them in my free slots",
        default={"kind": "free_slots", "per_day": 1, "count": 2},
        studio_origin="calendar",
    )
    assert resolve(state, None) is None
    assert resolve(state, {"placement": "free_slots", "placement_quote": "put them in my free slots"}) == {
        "kind": "free_slots", "per_day": 1, "at": None, "after": None, "from_ok": True, "source": "plan",
    }
    assert resolve({**state, "studio_origin": "mcp"}, None) == {
        "kind": "free_slots", "per_day": 1, "at": None, "after": None, "from_ok": True, "source": "default",
    }


def test_the_planners_two_facts_make_one_kind():
    """One label for where and whether to schedule made the fast model save
    "schedule them in my free slots" as drafts 3 of 3 times; code now combines them."""
    from app.agents.graph.pipeline.plan_actions import placement_kind
    from app.agents.graph.pipeline.schemas import PostPlan

    assert [placement_kind(w, s) for w, s in (
        ("free_slots", True), ("free_slots", False), ("at", True), ("at", False),
        ("drafts", True), ("drafts", False), (None, True), (None, False),
    )] == ["schedule_free_slots", "free_slots", "schedule_at", "dated_draft", "drafts", "drafts", "schedule_at", None]
    plan = PostPlan(brief="Tea", placement_where=" FREE_SLOTS ", placement_schedule="true",
                    placement_quote="schedule them in my free slots")
    assert (plan.placement_where, plan.placement_schedule, plan.placement) == ("free_slots", True, "schedule_free_slots")
    assert PostPlan(brief="Tea", placement_where="later", placement_schedule="no").placement is None
    assert "placement" not in PostPlan.model_json_schema()["properties"]  # the model never writes the kind
    state = {}
    remember_plan_actions(state, plan)
    assert state[PLAN_ACTIONS_KEY]["placement"] == "schedule_free_slots"


def test_a_named_time_without_a_schedule_ask_is_a_dated_draft(db, account):
    user, conn = account
    state = _state(conn, message="write a post and put it on 2030-01-07 09:30 as a draft")
    fields = {"placement": "dated_draft", "placement_quote": "put it on 2030-01-07 09:30 as a draft",
              "placement_at": "2030-01-07T09:30", "placement_at_quote": "2030-01-07 09:30"}
    placement = resolve(state, fields)
    assert placement["at"] == datetime(2030, 1, 7, 9, 30, tzinfo=timezone.utc)
    results, saved = place(db, user, state, [_session_post(conn, 1)], placement)
    assert [(r["code"], r["at"]) for r in results] == [("draft_saved", "2030-01-07T09:30:00+00:00")]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0 and db.get(Post, saved["p1"]).status == "draft"
    untimed, _ = place(db, user, state, [_session_post(conn, 2)], {**placement, "at": None})
    assert [r["code"] for r in untimed] == ["needs_time"]


def test_a_time_counts_only_when_its_words_are_this_turn(account):
    _user, conn = account
    state = _state(conn, message="schedule it for 2030-01-07 09:30, please")
    fields = {"placement": "schedule_at", "placement_quote": "schedule it", "placement_at": "2030-01-07T09:30"}
    assert resolve(state, {**fields, "placement_at_quote": "tomorrow at nine"})["at"] is None
    at = resolve(state, {**fields, "placement_at_quote": "2030-01-07 09:30"})["at"]
    assert at == datetime(2030, 1, 7, 9, 30, tzinfo=timezone.utc)


PLAN5 = ("Plan 5 posts for next week about our neighbourhood coffee shop and put them on the calendar, "
         "one per day Monday to Friday at 9:00.")


def _five_days(hour: int = 9) -> list[datetime]:
    return [_monday() + timedelta(days=d, hours=hour) for d in range(5)]


def _local(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M")


def _said(at: datetime) -> str:
    """How a reply names a time (``schedule_finalize._when``, en)."""
    return f"{at:%a} {at:%b} {at.day}, {at.hour}:{at.minute:02d}"


def test_a_time_per_post_counts_only_when_its_words_are_this_turn(account):
    """"one per day Monday to Friday at 9:00" — one placement_at for all
    five put every post on Monday; the plan now lists a time per post."""
    _user, conn = account
    days = _five_days()
    fields = {"placement": "dated_draft", "placement_quote": "put them on the calendar",
              "placement_at": _local(days[0]), "placement_times": [_local(d) for d in days],
              "placement_at_quote": "Monday to Friday at 9:00"}
    placement = resolve(_state(conn, message=PLAN5), fields)
    assert placement["at"] == days[0] and placement["times"] == days
    # Words in order, one left out ("Monday to Friday 9:00"): still the user's.
    assert resolve(_state(conn, message=PLAN5), {**fields, "placement_at_quote": "Monday to Friday 9:00"})["times"] == days
    invented = resolve(_state(conn, message=PLAN5), {**fields, "placement_at_quote": "Monday to Saturday at 9:00"})
    assert invented["at"] is None and "times" not in invented
    # One listed time is the one time for every post.
    one = resolve(_state(conn, message=PLAN5), {**fields, "placement_times": [_local(days[2])]})
    assert one["at"] == days[0] and "times" not in one


UK3 = "Напиши 3 пости і постав їх у календар на понеділок, вівторок і середа о 9:00"


def test_an_inflected_day_in_the_quote_is_still_the_users(account):
    """The QA walk: the planner quoted "…" of the user's
    "…"; the words check dropped the times and the turn asked "…".
    A word's ending may change; a day, hour or minute the user did not write may not."""
    _user, conn = account
    days = _five_days()[:3]
    fields = {"placement": "dated_draft", "placement_quote": "постав їх у календар",
              "placement_at": _local(days[0]), "placement_times": [_local(d) for d in days],
              "placement_at_quote": "понеділок, вівторок і середу о 9:00"}
    placement = resolve(_state(conn, message=UK3), fields)
    assert placement["at"] == days[0] and placement["times"] == days
    for invented in ("понеділок, вівторок і суботу о 9:00", "понеділок, вівторок і середу о 10:00",
                     "понеділок, четвер і середу о 9:00"):
        dropped = resolve(_state(conn, message=UK3), {**fields, "placement_at_quote": invented})
        assert dropped["at"] is None and "times" not in dropped, invented


@pytest.mark.parametrize("schedule", [False, True])
def test_five_posts_one_per_day_go_on_five_days_and_the_reply_names_each(db, account, schedule):
    """The walk's prompt as the planner read it (try 1 drafts, try 2 scheduled): each
    post on its own day at 9:00, and the reply names post and date."""
    from app.agents.graph.pipeline.schemas import PostPlan

    user, conn = account
    days = _five_days()
    ids = ["a", "b", "c", "d", "e"]
    state = {**_state(conn, message=PLAN5, _user_id=str(user.id)), **_staged(conn, ids)}
    remember_plan_actions(state, PostPlan(
        brief="Coffee shop", placement_where="at", placement_schedule=schedule,
        placement_quote="put them on the calendar, one per day Monday to Friday at 9:00",
        placement_at=_local(days[0]), placement_times=[_local(d) for d in days],
        placement_at_quote="Monday to Friday at 9:00",
    ))

    event = asyncio.run(create_place_node(FakeCtx(state=state), {"created": True, "notes": []}))

    db.expire_all()
    drafts = {str(p.id): p for p in db.query(Post).filter(Post.user_id == user.id, Post.status != "session_shadow")}
    saved = [state[f"_pending_post:{pid}"]["saved_draft_id"] for pid in ids]
    notes = event.output["notes"]
    if schedule:
        rows = {str(r.post_id): r.scheduled_at for r in db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id)}
        assert [rows[d] for d in saved] == days
        assert notes == [f"Scheduled post {n} for {_said(at)} on X." for n, at in enumerate(days, 1)]
    else:
        assert db.query(ScheduledPost).count() == 0
        assert [drafts[d].event_date.replace(tzinfo=timezone.utc) for d in saved] == days
        assert notes == ["Dated 5 drafts for the times you asked: "
                         + "; ".join(f"post {n} {_said(at)}" for n, at in enumerate(days, 1))
                         + ". They are drafts on your calendar — nothing is scheduled."]


def test_posts_past_the_times_named_are_not_saved_and_the_reply_asks_for_them(db, account):
    user, conn = account
    days = _five_days()[:2]
    message = "write 3 posts and put them on Monday and Tuesday at 9:00"
    state = {**_state(conn, message=message, _user_id=str(user.id)), **_staged(conn, ["a", "b", "c"])}
    state[PLAN_ACTIONS_KEY] = {"placement": "dated_draft", "placement_where": "at",
                               "placement_quote": "put them on Monday and Tuesday at 9:00",
                               "placement_at": _local(days[0]), "placement_times": [_local(d) for d in days],
                               "placement_at_quote": "Monday and Tuesday at 9:00"}

    event = asyncio.run(create_place_node(FakeCtx(state=state), {"created": True, "notes": []}))

    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").count() == 2
    assert "saved_draft_id" not in state["_pending_post:c"]
    assert event.output["notes"][-1] == 'Which time for post 3? Tell me the day and time, e.g. "tomorrow at 9:30".'


def test_a_first_day_counts_only_when_its_words_are_this_turn(account):
    """"Write 3 posts and put them in my free slots from Dec 14" spread them from
    today: the plan's first day is kept, or asked for — never dropped."""
    _user, conn = account
    state = _state(conn, message="write 3 posts and put them in my free slots from Dec 14",
                   _timezone="Europe/Kyiv")
    fields = {"placement": "free_slots", "placement_quote": "put them in my free slots",
              "placement_from": "2030-12-14", "placement_from_quote": "from Dec 14"}
    got = resolve(state, fields)
    assert got["after"] == datetime(2030, 12, 13, 22, 0, tzinfo=timezone.utc) and got["from_ok"] is True
    assert resolve(state, {**fields, "placement_from_quote": "from Monday"})["from_ok"] is False
    assert resolve(state, {**fields, "placement_from": "Dec 14"})["from_ok"] is False
    # Plain drafts with a first day named are dated slot drafts from it (the period kept).
    drafts = resolve(state, {**fields, "placement": "drafts"})
    assert drafts["kind"] == "free_slots" and drafts["after"] == got["after"] and drafts["from_ok"] is True


def test_a_first_day_already_past_is_its_next_one_and_the_reply_names_its_year(account):
    """"From February 10" on Nov 18 came back as last February and placed the posts
    from today while the reply said "from Feb 10"."""
    from app.agents.graph.pipeline.create_place import placement_lines

    _user, conn = account
    today = datetime.now(timezone.utc).date()
    past = today - timedelta(days=40)
    state = _state(conn, message=f"put them in my free slots from {past:%B} {past.day}")
    got = resolve(state, {"placement": "free_slots", "placement_quote": "put them in my free slots",
                          "placement_from": past.isoformat(), "placement_from_quote": f"from {past:%B} {past.day}"})
    ahead = past.replace(year=past.year + 1)
    assert got["after"] == datetime.combine(ahead, datetime.min.time(), tzinfo=timezone.utc)
    lines = placement_lines(state, [{"code": "no_free_slot", "params": {"count": 1, "from": got["after"].isoformat()}}])
    suffix = f", {ahead.year}" if ahead.year != today.year else ""
    assert lines[0].startswith(f"No free slot from {ahead:%b} {ahead.day}{suffix} within"), lines


# --------------------------------------------------------------------------- #
# place
# --------------------------------------------------------------------------- #
def test_free_slots_from_a_first_day_dates_every_draft_on_or_after_it(db, account):
    from app.agents.graph.pipeline.create_place import placement_lines

    user, conn = account
    monday = _monday()
    wednesday = monday + 48 * H
    state = _state(conn)
    placement = {"kind": "free_slots", "per_day": 1, "after": wednesday, "from_ok": True}
    results, _saved = place(db, user, state, [_session_post(conn, n) for n in (1, 2, 3)], placement,
                            now=monday - 2 * H)
    assert [r["at"] for r in results] == [(wednesday + d * H).isoformat() for d in (10, 34, 58)]
    assert all(r["params"]["from"] == wednesday.isoformat() for r in results)
    line = placement_lines(state, results)[0]
    suffix = f", {wednesday.year}" if wednesday.year != datetime.now(timezone.utc).year else ""
    assert line.startswith(f"Placed 3 drafts in your free slots from {wednesday:%b} {wednesday.day}{suffix}: "), line


def test_a_first_day_it_cannot_read_saves_nothing_and_asks(db, account):
    from app.agents.graph.pipeline.create_place import placement_lines

    user, conn = account
    state = _state(conn)
    results, saved = place(db, user, state, [_session_post(conn, 1)],
                           {"kind": "free_slots", "per_day": 1, "after": None, "from_ok": False})
    assert [r["code"] for r in results] == ["needs_from_date"] and saved == {}
    assert placement_lines(state, results) == ['From which day? Tell me the date, e.g. "from December 14".']
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


def test_schedule_free_slots_from_a_first_day_queues_on_or_after_it(db, account):
    user, conn = account
    monday = _monday()
    wednesday = monday + 48 * H
    results, _saved = place(
        db, user, _state(conn), [_session_post(conn, 1), _session_post(conn, 2)],
        {"kind": "schedule_free_slots", "per_day": 1, "after": wednesday, "from_ok": True}, now=monday - 2 * H,
    )
    assert [r["code"] for r in results if r["op"] != "place"] == ["scheduled", "scheduled"], results
    db.expire_all()
    assert sorted(sp.scheduled_at for sp in db.query(ScheduledPost).all()) == [wednesday + 10 * H, wednesday + 34 * H]


def test_schedule_free_slots_from_past_30_days_says_so_and_schedules_nothing(db, account):
    from app.agents.graph.pipeline.create_place import placement_lines

    user, conn = account
    state = _state(conn)
    far = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=40)
    results, saved = place(db, user, state, [_session_post(conn, 1), _session_post(conn, 2)],
                           {"kind": "schedule_free_slots", "per_day": 1, "after": far, "from_ok": True})
    assert [r["code"] for r in results] == ["too_far", "draft_saved", "draft_saved"]
    assert [r["at"] for r in results[1:]] == [None, None] and len(saved) == 2
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    lines = placement_lines(state, results)
    # The day the user named carries its year when that is not this year (schedule_finalize._day):
    # 40 days out crosses into the next year from Nov 22 on.
    zone = chat_zone(state)
    day = far.astimezone(zone)
    year = f", {day.year}" if day.year != datetime.now(zone).year else ""
    assert lines == [
        "Saved them to your drafts.",
        f"{day:%b} {day.day}{year} is more than 30 days ahead — I schedule up to 30 days out, so nothing is "
        "scheduled; schedule them closer to the time.",
    ]


def test_free_slots_in_a_named_period_stay_inside_it(db, account):
    """"For next week" spilled past its Sunday once the week filled up: a slot
    past the period's end is not taken; the post is saved undated and the reply says so."""
    user, conn = account
    monday = _monday()
    wednesday = monday + 48 * H
    placement = {"kind": "free_slots", "per_day": 1, "after": wednesday, "before": wednesday + 48 * H,
                 "from_ok": True}
    results, _saved = place(db, user, _state(conn), [_session_post(conn, n) for n in (1, 2, 3)], placement,
                            now=monday - 2 * H)
    assert results[0]["code"] == "no_free_slot" and results[0]["params"]["count"] == 1
    assert [r.get("at") for r in results[1:]] == [(wednesday + 10 * H).isoformat(), (wednesday + 34 * H).isoformat(),
                                                   None]


def test_no_free_slot_from_a_first_day_names_it(db, account):
    from app.agents.graph.pipeline.create_place import placement_lines

    lines = placement_lines({"_timezone": "UTC"}, [
        {"code": "no_free_slot", "params": {"count": 2, "from": "2030-12-14T00:00:00+00:00"}},
    ])
    assert lines == ["No free slot from Dec 14, 2030 within the 30 days I plan ahead for 2 of them — they are saved "
                     "to your drafts."]


def test_free_slots_saves_dated_drafts_on_three_days_and_schedules_nothing(db, account):
    user, conn = account
    monday = _monday()
    state = _state(conn, default={"kind": "free_slots", "per_day": 1, "count": 3})
    posts = [_session_post(conn, n) for n in (1, 2, 3)]

    results, saved = place(db, user, state, posts, resolve(state, None), now=monday - 2 * H)

    assert [r["code"] for r in results] == ["draft_saved"] * 3
    assert [r["at"] for r in results] == [(monday + d * H).isoformat() for d in (10, 34, 58)]
    db.expire_all()
    drafts = [db.get(Post, saved[f"p{n}"]) for n in (1, 2, 3)]
    assert [d.status for d in drafts] == ["draft"] * 3
    assert [d.event_date for d in drafts] == [monday + d * H for d in (10, 34, 58)]
    assert len({d.event_date.date() for d in drafts}) == 3
    assert db.query(ScheduledPost).count() == 0


def test_plain_drafts_are_not_placed_ahead(db, account):
    user, conn = account
    state = _state(conn, default={"kind": "drafts", "count": 1})
    results, saved = place(db, user, state, [_session_post(conn, 1)], resolve(state, None))
    assert [(r["code"], r["at"]) for r in results] == [("draft_saved", None)]
    db.expire_all()
    # The column's own default (the save time), as any draft saved without a date.
    assert db.get(Post, saved["p1"]).event_date <= datetime.now(timezone.utc)


def test_schedule_at_without_a_quoted_time_saves_nothing(db, account):
    user, conn = account
    results, saved = place(db, user, _state(conn), [_session_post(conn, 1)], {"kind": "schedule_at", "at": None})
    assert [r["code"] for r in results] == ["needs_time"] and saved == {}
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


def test_schedule_free_slots_queues_each_post_in_its_slot(db, account):
    user, conn = account
    monday = _monday()
    state = _state(conn)
    results, _saved = place(
        db, user, state, [_session_post(conn, 1), _session_post(conn, 2)],
        {"kind": "schedule_free_slots", "per_day": 1}, now=monday - 2 * H,
    )
    assert [r["code"] for r in results if r["op"] != "place"] == ["scheduled", "scheduled"], results
    db.expire_all()
    assert sorted(sp.scheduled_at for sp in db.query(ScheduledPost).all()) == [monday + 10 * H, monday + 34 * H]


def _mcp(state: dict) -> dict:
    """An AI app's chat (``generate_post``): drafts only."""
    return {**state, "studio_origin": "mcp", "_turn": {"mcp_run": True}, "_mcp_provenance": {"created_via": "api", "grant_id": None}}


def test_an_ai_apps_chat_saves_free_slot_drafts_where_studio_would_schedule(db, account):
    user, conn = account
    monday = _monday()
    results, saved = place(
        db, user, _mcp(_state(conn)), [_session_post(conn, 1), _session_post(conn, 2)],
        {"kind": "schedule_free_slots", "per_day": 1}, now=monday - 2 * H,
    )
    assert [(r["code"], r["at"]) for r in results] == [
        ("draft_saved", (monday + 10 * H).isoformat()), ("draft_saved", (monday + 34 * H).isoformat()),
    ]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    drafts = [db.get(Post, saved[p]) for p in ("p1", "p2")]
    assert [d.status for d in drafts] == ["draft", "draft"] and drafts[0].created_via == "api"
    from app.agents.graph.pipeline.create_place import placement_lines

    assert placement_lines(_state(conn), results)[0].startswith("Placed 2 drafts in your free slots: ")


def test_an_ai_apps_chat_saves_a_named_time_as_a_dated_draft(db, account):
    user, conn = account
    at = _monday() + 9 * H
    results, saved = place(db, user, _mcp(_state(conn)), [_session_post(conn, 1)], {"kind": "schedule_at", "at": at})
    assert [(r["code"], r["at"]) for r in results] == [("draft_saved", at.isoformat())]
    from app.agents.graph.pipeline.create_place import placement_lines

    # Dated at the time asked for — never "your free slots".
    assert placement_lines({"_timezone": "UTC"}, results) == [
        f"Dated 1 draft for the time you asked: Mon {at:%b} {at.day}, 9:00. "
        "It is a draft on your calendar — nothing is scheduled."
    ]
    untimed, untimed_saved = place(
        db, user, _mcp(_state(conn)), [_session_post(conn, 2)], {"kind": "schedule_at", "at": None},
    )
    assert [(r["code"], r["at"]) for r in untimed] == [("draft_saved", None)]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    assert db.get(Post, saved["p1"]).event_date == at and db.get(Post, untimed_saved["p2"]).status == "draft"


def test_no_free_slot_left_saves_the_rest_undated(db, account):
    user, conn = account
    monday = _monday()
    state = _state(conn, default={"kind": "free_slots", "per_day": 1, "count": 2})
    for day in range(31):
        make_post(db, user, social_connection_id=conn.id, status="draft", event_date=monday + (day * 24 + 12) * H)
    db.commit()
    results, saved = place(db, user, state, [_session_post(conn, 1), _session_post(conn, 2)],
                           resolve(state, None), now=monday - 2 * H)
    codes = [r["code"] for r in results]
    assert codes[0] == "no_free_slot" and results[0]["params"] == {"count": 2}
    assert codes[1:] == ["draft_saved", "draft_saved"] and len(saved) == 2


# --------------------------------------------------------------------------- #
# the graph node
# --------------------------------------------------------------------------- #
def _staged(conn, ids) -> dict:
    state = {f"_pending_post:{pid}": {**_session_post(conn, i + 1), "id": pid} for i, pid in enumerate(ids)}
    state[PENDING_CREATED_KEY] = {"request": "x", "post_ids": list(ids), "count": len(ids)}
    return state


def test_create_place_node_places_the_staged_posts_and_logs_receipts(db, account):
    user, conn = account
    state = {**_state(conn, default={"kind": "free_slots", "per_day": 1, "count": 2}, _user_id=str(user.id)),
             **_staged(conn, ["a", "b"])}
    remember_plan_actions(state, None)
    ctx = FakeCtx(state=state)

    event = asyncio.run(create_place_node(ctx, {"created": True, "notes": []}))

    db.expire_all()
    drafts = db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()
    assert len(drafts) == 2 and len({d.event_date.date() for d in drafts}) == 2
    assert {state["_pending_post:a"]["saved_draft_id"], state["_pending_post:b"]["saved_draft_id"]} == {
        str(d.id) for d in drafts
    }
    notes = event.output["notes"]
    assert notes and notes[0].startswith("Placed 2 drafts in your free slots") and "nothing is scheduled" in notes[0]
    cards = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert [(c["kind"], c["action"]) for c in cards] == [("receipt", "draft_saved")] * 2


@pytest.mark.parametrize("origin", ["studio", "mcp"])
def test_schedule_them_in_my_free_slots_schedules_in_studio_and_saves_drafts_for_an_ai_app(db, account, origin):
    """The plan's where=free_slots + schedule queues each post in its slot; an
    AI app's chat (generate_post) never schedules — dated drafts there."""
    from app.agents.graph.pipeline.schemas import PostPlan

    user, conn = account
    message = "write 2 posts about tea and schedule them in my free slots"
    state = {**_state(conn, message=message, _user_id=str(user.id)), **_staged(conn, ["a", "b"])}
    state = _mcp(state) if origin == "mcp" else state
    remember_plan_actions(state, PostPlan(brief="Tea", placement_where="free_slots", placement_schedule=True,
                                          placement_quote="schedule them in my free slots"))

    event = asyncio.run(create_place_node(FakeCtx(state=state), {"created": True, "notes": []}))

    db.expire_all()
    scheduled = db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).count()
    notes = " ".join(event.output["notes"])
    if origin == "mcp":
        assert scheduled == 0 and notes.startswith("Placed 2 drafts in your free slots")
    else:
        assert scheduled == 2 and "nothing is scheduled" not in notes


def test_create_place_node_queues_the_image_asked_for_for_its_draw_step(db, account):
    _user, conn = account
    state = {**_state(conn), **_staged(conn, ["a"])}
    plan = type("Plan", (), {"media_request": "generate", "image_prompt": "A teapot at dawn", "placement": None})()
    remember_plan_actions(state, plan)

    asyncio.run(create_place_node(FakeCtx(state=state), {"created": True}))

    [card] = state[TURN_DRAW_QUEUE_KEY]  # create_draw draws it
    assert (card["session_post_id"], card["prompt"]) == ("a", "A teapot at dawn")
    assert ACTION_CARDS_LOG_KEY not in state and state[PLAN_ACTIONS_KEY] is None
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == _user.id).count() == 0


def test_create_place_node_with_nothing_created_does_nothing(account):
    _user, conn = account
    state = {**_state(conn, default={"kind": "free_slots"}), **_staged(conn, ["a"])}
    event = asyncio.run(create_place_node(FakeCtx(state=state), {"created": False}))
    assert event.output == {"created": False}
    assert ACTION_CARDS_LOG_KEY not in state


def image_offer(posts, prompt):
    cards, _ = image_cards(posts, {"image_prompt": prompt})
    return cards[0] if cards else None


def test_image_offer_falls_back_to_the_posts_opening_words():
    offer = image_offer([{"id": "a", "post": "  Tea \n is good  "}], None)
    assert (offer["session_post_id"], offer["prompt"]) == ("a", "Tea is good")
    assert image_offer([], "x") is None


def test_several_images_for_one_post_are_each_drawn_on_it():
    """"write a post … and make three different images for it" drew one, said nothing."""
    posts = [{"id": "a", "post": "Tea"}]
    cards, lines = image_cards(posts, {"image_prompt": "A cup", "image_prompts": ["A cup", "A pot", "Leaves"]})
    assert [(c["session_post_id"], c["prompt"]) for c in cards] == [("a", "A cup"), ("a", "A pot"), ("a", "Leaves")]
    assert lines == []


def test_an_image_for_each_post_goes_one_per_post_in_order():
    posts = [{"id": "a", "post": "Tea"}, {"id": "b", "post": "Coffee"}, {"id": "c", "post": "Cocoa"}]
    cards, _ = image_cards(posts, {"image_each_post": True, "image_prompts": ["A cup", "A mug", "A bowl"]})
    assert [(c["session_post_id"], c["prompt"]) for c in cards] == [("a", "A cup"), ("b", "A mug"), ("c", "A bowl")]
    # No sentences: each post's own subject from the plan, else the one prompt.
    fields = {"image_each_post": True, "image_prompt": "Drinks", "post_image_prompts": ["P1", "P2"]}
    cards, _ = image_cards(posts, fields)
    assert [c["prompt"] for c in cards] == ["P1", "P2", "Drinks"]


def test_past_four_images_four_are_drawn_and_the_rest_said():
    posts = [{"id": "a", "post": "Tea"}]
    cards, lines = image_cards(posts, {"image_prompts": [f"Picture {n}" for n in range(1, 7)]})
    assert len(cards) == 4
    assert lines == ["You asked for 6 images, and one message makes at most 4, so 2 were left out — "
                     "ask again for the other 2."]


def test_the_plan_keeps_each_posts_subject_for_its_picture():
    from app.agents.graph.pipeline.schemas import PostPlan

    plan = PostPlan(brief="Tea", media_request="generate", image_each_post=True,
                    image_prompts=["  A cup ", "", 3], angles=["Green tea", "Black tea"])
    assert plan.image_prompts == ["A cup"]
    state = {}
    remember_plan_actions(state, plan)
    fields = state[PLAN_ACTIONS_KEY]
    assert fields["image_each_post"] is True and fields["image_prompts"] == ["A cup"]
    assert fields["post_image_prompts"] == ["An image for a social media post on this subject: Green tea",
                                            "An image for a social media post on this subject: Black tea"]


def test_image_offer_carries_the_dialogs_default_model_its_price_and_a_click_key():
    """One click generates with the dialog's default model for at most the price
    the dialog shows for it; each card has its own key, so a repeat of its click charges once."""
    from app.services.images.models import DEFAULT_MODEL, IMAGE_MODELS

    first, second = (image_offer([{"id": "a", "post": "Tea"}], "A teapot") for _ in range(2))
    assert first["model"] == DEFAULT_MODEL
    assert first["price_credits"] == IMAGE_MODELS[DEFAULT_MODEL].price_credits
    assert uuid.UUID(first["offer_id"]) != uuid.UUID(second["offer_id"])
    from app.schemas.session import ActionCard

    shown = ActionCard.model_validate(first)
    assert (shown.model, shown.price_credits, shown.offer_id) == (first["model"], first["price_credits"], first["offer_id"])


def test_placement_lines_say_where_the_posts_went():
    from app.agents.graph.pipeline.create_place import placement_lines

    state = {"_timezone": "UTC"}
    lines = placement_lines(state, [
        {"code": "draft_saved", "at": "2030-01-07T10:00:00+00:00", "params": {"slot": True}},
        {"code": "draft_saved", "at": None},
        {"code": "no_free_slot", "params": {"count": 1}},
    ])
    assert lines[0].startswith("Placed 1 draft in your free slots: ") and lines[0].endswith(
        "It is a draft on your calendar — nothing is scheduled."
    )
    # The undated one is said once, by the no-slot line ("Saved them…" then "…saved to your drafts").
    assert lines[1:] == ["No free slot in the next 30 days for 1 of them — it is saved to your drafts."]
