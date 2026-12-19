"""A day the user named with no hour (``day_only``) is asked its time, or keeps a moved post's own; any other time the
chat agent gives stands, in whatever words they said it: "friday morning", "two hours later".
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agents.graph.agent_v2.actions import CreateAction, ScheduleAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, resolve_time
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.services.studio_placement import resolve

UTC = timezone.utc
FRIDAY_9TH = "2030-08-09"  # a Friday that is the 9th


def _friday(hour: int) -> str:
    today = datetime.now(UTC).date()
    day = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    return f"{day.isoformat()}T{hour:02d}:00"


def _state(message: str) -> dict:
    return {"_turn_message": message, "_timezone": "UTC",
            "posts": [{"id": "b1", "post": "Tea"}], "_user_id": "00000000-0000-0000-0000-000000000001"}


def _placed(at: str, where: str = "at", **place):
    state = _state("yes")
    action = CreateAction.model_validate({"kind": "create", "brief": "x", "place": {
        "where": where, "publish": True, "at": [at] if where == "at" else [], **place}})
    plan = post_plan(state, action)
    return plan, resolve(state, {**plan, "placement": "schedule_at"})["at"]


def _op(at: str, op: str = "schedule", targets: Targets = None, **fields) -> ScheduleOp:
    action = ScheduleAction.model_validate({"kind": "schedule", "op": op, "targets": ["1"], "at": at, **fields})
    (raw, *_rest) = schedule_ops(action, targets or Targets(board=["b1"], calendar=[]))
    return ScheduleOp.model_validate(raw)


def _utc(at: str) -> datetime:
    return datetime.fromisoformat(at).replace(tzinfo=UTC)


def test_the_hour_the_agent_read_stands_in_any_words():
    for op in ("schedule", "move", "duplicate"):
        assert resolve_time(_state("friday morning"), _op(_friday(9), op)) == _utc(_friday(9))
    # The one 9 of "friday at 9pm" on the 9th is the date's day: no question either.
    assert resolve_time(_state("at 9pm"), _op(f"{FRIDAY_9TH}T21:00")) == _utc(f"{FRIDAY_9TH}T21:00")
    assert _placed(_friday(9))[1] == _utc(_friday(9))


def test_a_day_alone_asks_the_time():
    assert resolve_time(_state("on friday"), _op(_friday(9), day_only=True)) is None
    assert _placed(_friday(9), day_only=True)[1] is None


def test_a_free_slots_place_carries_no_hour():
    assert _placed("", where="free_slots")[0]["placement_hour_quote"] == ""


def _moved(at: str, own: list[str], op: str = "move", zone: str = "UTC", **fields):
    state = {**_state("yes"), "_timezone": zone,
             SCHEDULE_LIST_KEY: [{"post_id": "d1", "kind": "scheduled", "at": a} for a in own]}
    return resolve_time(state, _op(at, op, Targets(board=[], calendar=["d1"]), **fields),
                        ("board", {"id": "b1", "saved_draft_id": "d1"}))


def _monday(hour: int) -> str:
    today = datetime.now(UTC).date()
    return f"{(today + timedelta(days=(0 - today.weekday()) % 7 or 7)).isoformat()}T{hour:02d}:00"


def test_a_move_to_a_day_alone_keeps_the_posts_own_time():
    own = [f"{_friday(9)}:00+00:00"]
    for op in ("move", "schedule"):
        assert _moved(_monday(0), own, op, day_only=True) == _utc(_monday(9))


def test_a_day_alone_asks_with_no_own_time_or_several():
    assert _moved(_monday(0), [], day_only=True) is None
    assert _moved(_monday(0), [f"{_friday(9)}:00+00:00", f"{_friday(15)}:00+00:00"], day_only=True) is None


def test_a_relative_move_goes_to_the_time_the_agent_worked_out():
    """"move it two hours later" names no hour in digits; it was asked, or moved to its own time."""
    assert _moved(_friday(11), [f"{_friday(9)}:00+00:00"]) == _utc(_friday(11))


def test_a_day_alone_on_the_posts_own_day_asks_in_the_chats_zone():
    # 23:30 UTC Thursday is Friday in Kyiv: a move to "friday" there names its own day, so it asks.
    thursday = (datetime.fromisoformat(_friday(0)) - timedelta(days=1)).date().isoformat()
    assert _moved(_friday(4), [f"{thursday}T23:30:00+00:00"], zone="Europe/Kyiv", day_only=True) is None
