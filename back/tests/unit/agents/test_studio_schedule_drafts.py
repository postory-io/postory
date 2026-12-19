"""The SCHEDULE planner reaches the user's undated drafts.

"Put my 4 drafts into next week's free slots" answered "I couldn't find that post": the
planner's list held deliveries and drafts dated in the next 30 days, and a Drafts-tab
draft's ``event_date`` is its creation time. ``studio_plan.calendar_items`` now ends with
the undated drafts (the Drafts tab: most recent first, bounded), a queue of them keeps
to the asked week (``range.to_date``, which the schema and instruction ask the planner for), and
none at all is a plain "no drafts" reply. No model is called: each test hands ``run_plan`` the
plan a model would return; the real model's reading is walked on the local stack.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    db.commit()
    return user, connection


def _ago(minutes: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


def _undated(db, user, connection, text: str, minutes_ago: int, **kw) -> Post:
    at = _ago(minutes_ago)
    return make_post(db, user, social_connection_id=connection.id if connection else None, content=text,
                     created_at=at, event_date=at, **kw)


def _listing(db, user, ids, **kw):
    from app.services.studio_plan import calendar_items

    return calendar_items(db, user, [str(i) for i in ids], **kw)


def _next_week() -> tuple[str, str]:
    today = datetime.now(timezone.utc).date()
    monday = today + timedelta(days=7 - today.weekday())
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()


def test_the_list_ends_with_the_drafts_tab_most_recent_first(db, chat):
    user, connection = chat
    other = make_x_connection(db, user, platform_user_id="9", platform_username="elsewhere")
    stranger = make_user(db)
    old = _undated(db, user, connection, "Oldest draft", 300)
    new = _undated(db, user, connection, "Newest draft", 10)
    loose = _undated(db, user, None, "On no account", 100)
    _undated(db, user, other, "Another account's draft", 50)
    _undated(db, user, connection, "Archived", 20, status="archived")
    _undated(db, user, connection, "A reply", 30, reply_to_platform_post_id="at://reply")
    _undated(db, stranger, None, "Not mine", 5)
    dated = make_post(db, user, social_connection_id=connection.id, content="Dated draft",
                      event_date=datetime.now(timezone.utc) + timedelta(days=2))
    queued = make_post(db, user, social_connection_id=connection.id, status="scheduled", content="Queued")
    make_scheduled_post(db, user, queued, connection, scheduled_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.commit()

    listing = _listing(db, user, [connection.id])

    assert [i["post_id"] for i in listing] == [str(queued.id), str(dated.id), str(new.id), str(loose.id), str(old.id)]
    assert listing[1].get("undated") is None and listing[1]["at"]
    tail = listing[2:]
    assert all(i["undated"] and i["at"] is None and i["kind"] == "draft" for i in tail)
    assert tail[0]["connection_ids"] == [str(connection.id)] and tail[0]["preview"] == "Newest draft"
    # A draft on no account is the Drafts tab's too: listed with none (a schedule takes the chat's or asks).
    assert tail[1]["connection_id"] is None and tail[1]["connection_ids"] == []
    # The user's other account in the list: its draft is listed too.
    assert str(other.id) in {c for i in _listing(db, user, [connection.id, other.id]) for c in i["connection_ids"]}


def test_the_drafts_keep_room_in_a_full_calendar_and_the_list_stays_bounded(db, chat):
    from app.services.studio_plan import UNDATED_LIMIT

    user, connection = chat
    for n in range(UNDATED_LIMIT + 5):
        _undated(db, user, connection, f"Draft {n}", 10 + n)
    for n in range(12):
        make_post(db, user, social_connection_id=connection.id, content=f"Dated {n}",
                  event_date=datetime.now(timezone.utc) + timedelta(hours=5 + n))
    db.commit()

    listing = _listing(db, user, [connection.id], limit=20)
    assert len(listing) == 20
    assert sum(1 for i in listing if i.get("undated")) == UNDATED_LIMIT
    assert listing[-UNDATED_LIMIT]["preview"] == "Draft 0"  # most recent first
    # A calendar with room left: the drafts fill it.
    roomy = _listing(db, user, [connection.id], limit=40)
    assert len(roomy) == 12 + UNDATED_LIMIT + 5


def test_my_four_drafts_go_into_next_weeks_free_slots_once_each(db, chat):
    user, connection = chat
    drafts = [_undated(db, user, connection, f"Draft {n}", 10 + n) for n in range(4)]
    db.commit()
    monday, sunday = _next_week()
    message = "Put my 4 drafts into next week's free slots"
    state = {"_turn_message": message, "_timezone": "UTC", "social_connection_ids": [str(connection.id)],
             "posts": [], SCHEDULE_LIST_KEY: _listing(db, user, [connection.id])}
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "schedule_next_slot", "list": "calendar", "position": n, "at_quote": "next week's",
         "range": {"from_date": monday, "to_date": sunday}} for n in (1, 2, 3, 4)]})

    results, _saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["queued"] * 4, results
    db.expire_all()
    rows = db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).all()
    assert sorted(str(r.post_id) for r in rows) == sorted(str(p.id) for p in drafts)
    assert len({r.scheduled_at for r in rows}) == 4
    start = datetime.fromisoformat(monday).replace(tzinfo=timezone.utc)
    for row in rows:
        at = row.scheduled_at if row.scheduled_at.tzinfo else row.scheduled_at.replace(tzinfo=timezone.utc)
        assert start <= at < start + timedelta(days=7), at
        assert row.social_connection_id == connection.id and row.status == "pending"
    assert all(db.get(Post, p.id).status == "scheduled" for p in drafts)
    assert all(r["params"].get("to") for r in results)
    # Scheduled now: the next turn's list no longer offers them as drafts.
    assert not [i for i in _listing(db, user, [connection.id]) if i.get("undated")]


def test_the_planner_is_told_a_named_window_sets_its_last_day():
    """qa on: the model left range.to_date empty for "into next week's free slots" (the
    schema said "to_date empty" for a queue), so queue_end never fired and 2 of 9 drafts went past
    Sunday. What the model reads — the output schema it is constrained by and the instruction —
    now asks for both ends of a named window and none for an open-ended queue."""
    from app.agents.graph.pipeline.schedule_planner_prompt import _SCHEDULE_PLANNER_INSTRUCTION as prompt

    schema = SchedulePlan.model_json_schema()
    described = schema["$defs"]["ScheduleOp"]["properties"]["range"]["description"]
    assert "to_date empty." not in described
    assert "to_date = the last day of a window" in described and "'next week' -> that Sunday" in described
    assert "'schedule my drafts'" in described  # open-ended: to_date stays empty
    assert "range.from_date that Monday AND range.to_date that Sunday" in prompt
    assert "sets BOTH: range.from_date its first day" in prompt
    assert '"in December" = Dec 1 to Dec 31' in prompt and "never before today" in prompt


def test_an_open_ended_queue_has_no_end_and_a_window_ends_after_its_last_day():
    from app.agents.graph.pipeline.schedule_queue import queue_end, queue_start

    monday, sunday = _next_week()
    message = "put my drafts into next week's free slots"
    state = {"_turn_message": message, "_timezone": "Europe/Warsaw"}
    op = SchedulePlan.model_validate({"operations": [{
        "action": "schedule_next_slot", "list": "calendar", "position": 1, "at_quote": "next week's",
        "range": {"from_date": monday, "to_date": sunday}}]}).operations[0]
    ok, after = queue_start(state, op)
    assert ok and after is not None
    end = queue_end(state, op, after)
    assert end is not None and (end - after) == timedelta(days=7)
    open_ended = op.model_copy(update={"range": op.range.model_copy(update={"to_date": ""})})
    assert queue_end(state, open_ended, after) is None


def _save_slots(db, user, connection, times):
    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from app.services.publish import queue

    db.add(ConnectionPublishPrefs(connection_id=connection.id, user_id=user.id,
                                  slots=[s.as_dict() for s in queue.every_day(times)]))
    db.commit()


def _queue_into_next_week(db, user, connection, count):
    """``count`` undated drafts "into next week's free slots", as the planner returns it:
    ``(codes, local times queued)``, the times sorted."""
    for n in range(count):
        _undated(db, user, connection, f"Draft {n}", 10 + n)
    db.commit()
    monday, sunday = _next_week()
    state = {"_turn_message": f"Put my {count} drafts into next week's free slots", "_timezone": "UTC",
             "social_connection_ids": [str(connection.id)], "posts": [],
             SCHEDULE_LIST_KEY: _listing(db, user, [connection.id])}
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "schedule_next_slot", "list": "calendar", "position": n, "at_quote": "next week's",
         "range": {"from_date": monday, "to_date": sunday}} for n in range(1, count + 1)]})

    results, _saved = run_plan(str(user.id), state, plan)

    db.expire_all()
    times = sorted(
        (r.scheduled_at if r.scheduled_at.tzinfo else r.scheduled_at.replace(tzinfo=timezone.utc))
        for r in db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).all())
    first = datetime.fromisoformat(monday).replace(tzinfo=timezone.utc)
    for at in times:
        assert first <= at < first + timedelta(days=7), at  # nothing past Sunday
    return [r["code"] for r in results], times, first


def test_nine_drafts_fill_the_users_second_daily_slot_once_each_day_has_one(db, chat):
    """qa round 2 on: slots 09:00 and 14:00 every day, 9 drafts "into next week's free
    slots" queued 7 at 9:00 and told 2 "no free posting slot", the 14:00 slots free. One a day first,
    then the second slot, soonest first: Monday and Tuesday at 14:00."""
    user, connection = chat
    _save_slots(db, user, connection, ("09:00", "14:00"))

    codes, times, monday = _queue_into_next_week(db, user, connection, 9)

    assert codes == ["queued"] * 9, codes
    assert [at.hour for at in times].count(9) == 7 and [at.hour for at in times].count(14) == 2
    assert {at.date() for at in times if at.hour == 9} == {(monday + timedelta(days=d)).date() for d in range(7)}
    assert {at.date() for at in times if at.hour == 14} == {monday.date(), (monday + timedelta(days=1)).date()}
    assert len(set(times)) == 9


def test_nine_drafts_on_the_default_slots_stay_in_the_week_one_a_day_first(db, chat):
    """No saved slots: the defaults (09/13/18 with no history) — 7 one a day, then a second post
    on Monday and Tuesday, never a third on any day while another has one."""
    from collections import Counter

    user, connection = chat

    codes, times, _monday = _queue_into_next_week(db, user, connection, 9)

    assert codes == ["queued"] * 9, codes
    per_day = Counter(at.date() for at in times)
    assert len(per_day) == 7 and sorted(per_day.values()) == [1] * 5 + [2] * 2
    assert all(abs(a - b) >= timedelta(hours=2) for a, b in zip(times, times[1:]))


def test_a_genuinely_full_window_queues_seven_and_tells_two_there_is_no_slot(db, chat):
    """One saved slot a day: the week holds 7; the other 2 are no_slot_from (the "no free posting slot
    from .. to .." line), never put past Sunday nor stacked on a day."""
    user, connection = chat
    _save_slots(db, user, connection, ("10:00",))

    codes, times, _monday = _queue_into_next_week(db, user, connection, 9)

    assert codes == ["queued"] * 7 + ["no_slot_from"] * 2, codes
    assert len({at.date() for at in times}) == 7 and all(at.hour == 10 for at in times)


def test_four_drafts_into_next_week_take_its_first_four_days(db, chat):
    user, connection = chat

    codes, times, monday = _queue_into_next_week(db, user, connection, 4)

    assert codes == ["queued"] * 4, codes
    assert [at.date() for at in times] == [(monday + timedelta(days=d)).date() for d in range(4)]


def test_a_queue_keeps_to_the_asked_week_or_says_it_is_full(db, chat, monkeypatch):
    from app.agents.graph.pipeline import schedule_queue
    from app.agents.graph.schedule_refusals import refusal_line

    user, connection = chat
    draft = _undated(db, user, connection, "Draft", 10)
    db.commit()
    monday, sunday = _next_week()
    # Every day of that week taken: no slot past Sunday is used instead, nor a second slot on a day
    # the pace alone would let in (the window keeps one post a day).
    monkeypatch.setattr("app.services.publish.slot_spread.spread", lambda *a, **kw: [])
    assert schedule_queue._pace_free  # left real: the pace lets the week's slots in
    state = {"_turn_message": "put my drafts into next week's free slots", "_timezone": "UTC",
             "social_connection_ids": [str(connection.id)], "posts": [],
             SCHEDULE_LIST_KEY: _listing(db, user, [connection.id])}
    plan = SchedulePlan.model_validate({"operations": [{
        "action": "schedule_next_slot", "list": "calendar", "position": 1, "at_quote": "next week's",
        "range": {"from_date": monday, "to_date": sunday}}]})

    results, _saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["no_slot_from"], results
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0 and db.get(Post, draft.id).status == "draft"
    last = datetime.fromisoformat(sunday)
    line = refusal_line(state, results[0], uk=False)
    assert line.startswith("There's no free posting slot from ") and f"to {last.strftime('%b')} {last.day}" in line


def test_the_planner_sees_the_drafts_and_none_is_a_plain_no_drafts_reply(db, chat):
    from app.agents.graph.pipeline.schedule_planner_prompt import _SCHEDULE_PLANNER_INSTRUCTION as prompt
    from app.agents.graph.pipeline.schedule_targets import _calendar_block, board_standing_block, calendar_choices
    from app.agents.graph.schedule_finalize import _nothing_line
    from app.agents.graph.schedule_refusals import NO_DRAFTS_LINE, asks_user

    user, connection = chat
    draft = _undated(db, user, connection, "Coffee rituals", 10)
    db.commit()
    listing = _listing(db, user, [connection.id])
    names = {str(connection.id): "bluesky @me.bsky.social"}

    block = _calendar_block(listing, names, {str(draft.id): 1})
    assert f"[1] UNSCHEDULED DRAFT on bluesky @me.bsky.social post_id={draft.id} = board post 1: Coffee rituals" in block
    assert "No UNSCHEDULED DRAFT" not in block
    state = {"posts": [{"id": "p1", "saved_draft_id": str(draft.id)}], SCHEDULE_LIST_KEY: listing,
             "_timezone": "UTC"}
    assert "saved draft, no date (CALENDAR [1], the Drafts tab)" in board_standing_block(state, listing, names)
    assert calendar_choices(state, [1])[0].startswith("Draft, no date")
    assert "No UNSCHEDULED DRAFT" in _calendar_block([], names)
    assert 'error_code="no_drafts"' in prompt and "UNSCHEDULED DRAFT" in prompt

    plan = SchedulePlan.model_validate({"operations": [], "error_code": "no_drafts"})
    assert plan.error_code == "no_drafts"
    summary = {"error_code": "no_drafts", "error": "anything"}
    assert _nothing_line(summary, False) == NO_DRAFTS_LINE == "Your Drafts tab is empty — nothing left to schedule."
    assert not asks_user(summary)
    # A repeat ask after every draft was queued: the line says they are scheduled (the list's own count).
    assert _nothing_line({**summary, "scheduled": 9}, False) == (
        "Your Drafts tab is empty — nothing left to schedule. 9 posts are already scheduled — see the Calendar.")
    assert _nothing_line({**summary, "scheduled": 1}, False).endswith("1 post is already scheduled — see the Calendar.")
