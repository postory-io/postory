"""(qa S4): a time said in a zone the user named is that instant — "December 22, 2026 at 15:00 UTC"
for a user in Warsaw came back as local 16:00, the words held no 16, and the turn asked the time again (the
hour check). No hour the user did not name passes by it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2.actions import CreateAction, ScheduleAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.named_zone import zone_of
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.pipeline.schedule_ops import resolve_time
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.services.studio_placement import resolve

UTC = timezone.utc
QA = "Write one short post about a bee. Schedule the post for December 22, 2030 at 15:00 UTC."


def _state(message: str, zone: str = "Europe/Warsaw") -> dict:
    return {"_turn_message": message, "_timezone": zone,
            "posts": [{"id": "b1", "post": "Tea"}], "_user_id": "00000000-0000-0000-0000-000000000001"}


def _created(message, at, zone="", chat="Europe/Warsaw", **place):
    state = _state(message, chat)
    action = CreateAction.model_validate({"kind": "create", "brief": "x", "place": {
        "where": "at", "publish": True, "at": [at] if isinstance(at, str) else at, "at_zone": zone, **place}})
    plan = post_plan(state, action)
    return resolve(state, {**plan, "placement": "schedule_at"})


def _action(at, zone="", **fields):
    return ScheduleAction.model_validate({
        "kind": "schedule", "op": "schedule", "targets": ["1"], "at": at, "at_zone": zone, **fields})


def _scheduled(message, at, zone="", chat="Europe/Warsaw", **fields):
    (op, *_rest) = schedule_ops(_action(at, zone, **fields), Targets(board=["b1"], calendar=[]))
    return resolve_time(_state(message, chat), ScheduleOp.model_validate(op))


CASES = [
    # UTC, a named city, an offset, a zone whose day is another one.
    (QA, "2030-12-22T15:00", "UTC",
     datetime(2030, 12, 22, 15, tzinfo=UTC)),
    ("Schedule it Dec 20, 2030 at 9am New York time", "2030-12-20T09:00", "America/New_York",
     datetime(2030, 12, 20, 14, tzinfo=UTC)),
    ("Schedule it July 20, 2030 at 9am New York time", "2030-07-20T09:00", "America/New_York",
     datetime(2030, 7, 20, 13, tzinfo=UTC)),
    ("Schedule it Dec 20, 2030 at 18:30 GMT+5:30", "2030-12-20T18:30", "+05:30",
     datetime(2030, 12, 20, 13, tzinfo=UTC)),
    ("Schedule it Dec 22, 2030 at 23:30 UTC", "2030-12-22T23:30", "UTC",
     datetime(2030, 12, 22, 23, 30, tzinfo=UTC)),
    ("Schedule it Dec 20, 2030 at 9:00 GMT+9", "2030-12-20T09:00", "+09:00",
     datetime(2030, 12, 20, 0, tzinfo=UTC)),
    ("Schedule it Dec 20, 2030 at 0:15 UTC+0", "2030-12-20T00:15", "UTC+0",
     datetime(2030, 12, 20, 0, 15, tzinfo=UTC)),
    # The hour clocks go back is there twice: the first of them, still summer time (EDT, U).
    ("Schedule it Nov 7, 2027 at 1:30 New York time", "2027-11-07T01:30", "America/New_York",
     datetime(2027, 11, 7, 5, 30, tzinfo=UTC)),
    # A plain local hour: the chat's zone, as before.
    ("Schedule it Dec 20, 2030 at 16:00", "2030-12-20T16:00", "",
     datetime(2030, 12, 20, 15, tzinfo=UTC)),
]


@pytest.mark.parametrize("message, at, zone, instant", CASES)
def test_the_hour_is_the_users_in_the_zone_they_named(message, at, zone, instant):
    assert _scheduled(message, at, zone) == instant
    assert _created(message, at, zone)["at"] == instant


@pytest.mark.parametrize("message, at, zone, day_only", [
    ("Schedule it Dec 20, 2030 UTC", "2030-12-20T09:00", "UTC", True),
    ("Schedule it on Friday", "2030-12-20T09:00", "", True),
    # 02:30 New York time on the night clocks go forward is no time.
    ("Schedule it Mar 14, 2027 at 2:30 New York time", "2027-03-14T02:30", "America/New_York", False),
])
def test_an_hour_not_named_is_still_asked(message, at, zone, day_only):
    assert _scheduled(message, at, zone, day_only=day_only) is None
    assert _created(message, at, zone, day_only=day_only)["at"] is None


def test_several_times_in_one_zone():
    message = "Write 2 posts, schedule them Dec 20, 2030 and Dec 21, 2030 at 15:00 UTC"
    placed = _created(message, ["2030-12-20T15:00", "2030-12-21T15:00"], "UTC")
    assert placed["times"] == [datetime(2030, 12, d, 15, tzinfo=UTC) for d in (20, 21)]


def test_a_zone_is_a_real_one():
    def codes(zone):
        return [(e["field"], e["code"]) for e in check_batch(
            _state("yes"), [_action("2030-12-22T15:00", zone)], [], frozenset())]

    assert codes("UTC") == codes("America/New_York") == []
    assert codes("somewhere") == [("at_zone", "unknown_zone")]


def test_a_new_day_keeps_the_posts_own_local_time_alone():
    from app.agents.graph.pipeline.schedule_hour import hour_named

    state = _state("move it to Monday")
    assert hour_named(state, "2030-12-23T10:00", "Monday", "", {"10:00"})
    assert not hour_named(state, "2030-12-23T10:00+00:00", "Monday", "", {"10:00"})


@pytest.mark.parametrize("name, hours", [("UTC", 0), ("gmt", 0), ("+02:00", 2), ("UTC-5", -5), ("GMT+0530", 5.5)])
def test_a_zone_by_its_offset(name, hours):
    assert zone_of(name).utcoffset(None) == timedelta(hours=hours)


@pytest.mark.parametrize("name", ["", "Mars/Base", "America", "../etc/passwd", "Etc/GMT+5", "+99:00", None])
def test_no_zone(name):
    assert zone_of(name) is None


# --------------------------------------------------------------------------- #
# The confirmation tells the time in the zone the user named too (live walk V3)
# --------------------------------------------------------------------------- #
def _said(at: str, zone: str, chat: str = "Europe/Warsaw", uk: bool = False) -> str:
    from app.agents.action_settings import set_named_zone
    from app.agents.graph.schedule_finalize import _when

    state = _state("", chat)
    set_named_zone(state, zone)
    return _when(state, at, uk)


@pytest.mark.parametrize("at, zone, said", [
    ("2026-12-08T15:00:00+00:00", "UTC", "Tue Dec 8, 16:00 (15:00 UTC)"),
    ("2026-12-22T09:00:00-05:00", "America/New_York", "Tue Dec 22, 15:00 (9:00 New York)"),
    ("2026-12-21T20:00:00-05:00", "America/New_York", "Tue Dec 22, 2:00 (Dec 21, 20:00 New York)"),
    ("2026-12-20T18:30:00+05:30", "+05:30", "Sun Dec 20, 14:00 (18:30 UTC+5:30)"),
    ("2026-12-20T09:00:00+09:00", "GMT+9", "Sun Dec 20, 1:00 (9:00 UTC+9)"),
    # The chat's own zone named, or a zone with its clock: said once.
    ("2026-12-08T16:00:00+01:00", "Europe/Warsaw", "Tue Dec 8, 16:00"),
    ("2026-12-08T16:00:00+01:00", "Europe/Paris", "Tue Dec 8, 16:00"),
    ("2026-12-08T16:00:00+01:00", "", "Tue Dec 8, 16:00"),
    ("2026-12-08T16:00:00+01:00", "Mars/Olympus", "Tue Dec 8, 16:00"),
])
def test_a_time_said_in_another_zone_is_confirmed_in_it_too(at, zone, said):
    assert _said(at, zone) == said


def test_the_ukrainian_line_and_a_scheduled_result_carry_it():
    from app.agents.action_settings import set_named_zone
    from app.agents.graph.schedule_finalize import result_line

    assert _said("2026-12-21T20:00:00-05:00", "America/New_York", uk=True) == "вт 22 груд., 2:00 (21 груд., 20:00 New York)"
    state = _state("", "Europe/Warsaw")
    set_named_zone(state, "UTC")
    line = result_line(state, {"code": "scheduled", "at": "2026-12-08T15:00:00+00:00", "board_n": 1}, False)
    assert "16:00 (15:00 UTC)" in line


def test_the_zone_is_the_running_actions_alone():
    """A create or schedule whose time names a zone sets it; the next action, the batch's end and a turn's entry
    clear it (``clear_action_settings``), so another action's time is never told in it."""
    from app.agents.action_settings import clear_action_settings, named_zone
    from app.agents.graph.agent_v2.adapters import prepare_create

    state = _state(QA)
    prepare_create(state, CreateAction.model_validate({
        "kind": "create", "brief": "x", "place": {
            "where": "at", "publish": True, "quote": QA, "at": ["2030-12-22T15:00"], "at_quote": "15:00 UTC",
            "at_zone": "UTC", "at_zone_quote": "UTC"}}))
    assert named_zone(state) == {"zone": "UTC"}
    clear_action_settings(state)
    assert named_zone(state) == {}
    prepare_create(state, CreateAction.model_validate({
        "kind": "create", "brief": "x", "place": {
            "where": "at", "publish": True, "quote": QA, "at": ["2030-12-22T15:00"], "at_quote": "15:00"}}))
    assert named_zone(state) == {}
