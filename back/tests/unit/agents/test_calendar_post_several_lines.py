"""A calendar post named by its id is acted on whole, not on its first line only.

One post stands on one line per time, status and mode: "next free slot" gives each account its own time, and a failed
account's line sorts first. "Cancel it" cancelled the first line and said done while the others still went out.
``resolve_target`` gathers the post's queued deliveries (else the sending ones, else the failed ones; a retry the
failed ones first); an op by a line's number keeps that line. No model and no database.
"""

from __future__ import annotations

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_hour import own_slots
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, resolve_target, resolve_time
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from tests.unit.agents.test_day_accounts_r6 import BSKY, X, _state
from tests.unit.agents.test_network_named_deliveries import _Run

MESSAGE = "Move it to Saturday 10:00"


@pytest.fixture(autouse=True)
def _today():
    with freeze_time("2026-11-26 12:00:00"):
        yield


def _line(account: str, row: str, at: str = "2026-11-27T10:00:00+00:00", status: str = "pending", **extra) -> dict:
    return {"kind": "scheduled", "post_id": "p1", "status": status, "mode": "auto", "at": at, "connection_id": account,
            "connection_ids": [account], "scheduled_post_id": row, "preview": "Tea",
            "deliveries": [{"scheduled_post_id": row, "connection_id": account}], **extra}


X_10 = _line(X, "sp-x")
BSKY_14 = _line(BSKY, "sp-b", "2026-11-27T14:00:00+00:00")
BSKY_FAILED = _line(BSKY, "sp-b", "2026-11-25T14:00:00+00:00", "failed")
BSKY_SENDING = _line(BSKY, "sp-b", "2026-11-26T12:00:00+00:00", "publishing")


def _op(action: str, **fields) -> ScheduleOp:
    where = {} if "position" in fields else {"post_id": "p1"}
    return ScheduleOp(**{"action": action, "list": "calendar", "at_local": "2026-11-28T10:00",
                         "at_quote": "Saturday 10:00", **where, **fields})


def _touched(monkeypatch, op: ScheduleOp, *lines: dict) -> list[str]:
    state = _state(*lines, message=MESSAGE)
    run = _Run(state, monkeypatch)
    where, entry = resolve_target(state, op)
    getattr(run, f"op_{op.action}")(op, where, entry)
    assert state[SCHEDULE_LIST_KEY] == [dict(i) for i in lines]  # the listing itself is never changed
    return [row for _name, row in run.touched]


@pytest.mark.parametrize("action", ["cancel", "move"])
def test_a_post_at_two_times_is_acted_on_at_both(monkeypatch, action):
    assert _touched(monkeypatch, _op(action), X_10, BSKY_14) == ["sp-x", "sp-b"]


def test_a_post_at_two_times_is_cancelled_on_the_named_account_alone(monkeypatch):
    assert _touched(monkeypatch, _op("cancel", connection_ids=[BSKY]), X_10, BSKY_14) == ["sp-b"]


@pytest.mark.parametrize("action, rows", [("cancel", ["sp-x"]), ("move", ["sp-x"]), ("retry", ["sp-b"])])
def test_a_failed_line_listed_first_takes_only_a_retry(monkeypatch, action, rows):
    assert _touched(monkeypatch, _op(action), BSKY_FAILED, X_10) == rows


def test_a_delivery_being_sent_is_left_out_of_a_cancel_of_the_queued_one(monkeypatch):
    assert _touched(monkeypatch, _op("cancel"), BSKY_SENDING, X_10) == ["sp-x"]
    # named, it is the one meant: its cancel is asked of the network's own delivery
    assert _touched(monkeypatch, _op("cancel", connection_ids=[BSKY]), BSKY_SENDING, X_10) == ["sp-b"]


def test_a_found_posts_one_line_takes_only_its_queued_delivery(monkeypatch):
    """``post_finder`` lists every live delivery of a post on one line, each with its own status."""
    rows = [{"scheduled_post_id": line["scheduled_post_id"], "connection_id": line["connection_id"],
             **{k: line[k] for k in ("status", "mode", "at")}} for line in (BSKY_SENDING, X_10)]
    found = dict(BSKY_SENDING, connection_ids=[BSKY, X], deliveries=rows)
    assert _touched(monkeypatch, _op("cancel"), found) == ["sp-x"]
    assert _touched(monkeypatch, _op("cancel", position=1), found) == ["sp-x"]


def test_an_op_by_the_lines_number_or_its_delivery_keeps_that_line(monkeypatch):
    assert _touched(monkeypatch, _op("cancel", position=2), X_10, BSKY_14) == ["sp-b"]
    assert _touched(monkeypatch, _op("cancel", post_id="sp-b"), X_10, BSKY_14) == ["sp-b"]


def test_the_gathered_line_keeps_each_time_so_a_day_alone_still_asks_the_hour():
    state = _state(X_10, BSKY_14, message=MESSAGE)
    target = resolve_target(state, _op("move"))
    assert target[1]["at"] == X_10["at"] and target[1]["connection_ids"] == [X, BSKY]
    assert sorted(f"{at:%H:%M}" for at in own_slots(state, target)) == ["10:00", "14:00"]


@pytest.mark.parametrize("hour", ["10:00", "14:00", "09:00"])
def test_a_day_alone_for_a_post_at_two_hours_names_neither(hour):
    """The model wrote one of the post's two hours itself: both went to it."""
    op = _op("move", at_local=f"2026-11-30T{hour}", at_quote="to Monday")
    state = _state(X_10, BSKY_14, message="move it to Monday")
    assert resolve_time(state, op, resolve_target(state, op)) is None


@pytest.mark.parametrize("account, hour", [(X, 10), (BSKY, 14)])
@pytest.mark.parametrize("written", ["10:00", "14:00"])
def test_a_day_alone_for_one_named_account_keeps_its_own_hour(monkeypatch, account, hour, written):
    from app.agents.graph.pipeline import schedule_ops

    monkeypatch.setattr(schedule_ops, "delivery_accounts", lambda _state, _op: [account])
    op = _op("move", at_local=f"2026-11-30T{written}", at_quote="to Monday", connection_ids=[account])
    state = _state(X_10, BSKY_14, message="move that one to Monday")
    at = resolve_time(state, op, resolve_target(state, op))
    assert (at.day, at.hour) == (30, hour)


def test_a_post_on_one_line_is_that_line_itself():
    state = _state(X_10, message=MESSAGE)
    assert resolve_target(state, _op("cancel"))[1] is state[SCHEDULE_LIST_KEY][0]
