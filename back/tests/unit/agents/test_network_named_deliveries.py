"""A cancel, move or retry that names only a network ("cancel it on Bluesky": ``network`` + its quote, no
account ids) acts on that network's deliveries alone — never every account's — and on a post with no
delivery there touches nothing (``not_on_account``), as the ids form does.

From the plan's fields, the calendar rows and the turn's texts only. Pinned here, no model called.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import schedule_ops
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from tests.unit.agents.test_day_accounts_r6 import (  # noqa: F401  (_today: the frozen clock)
    BOTH_NOON, BSKY, SCHEDULE_LIST_KEY, X, X_ONLY, _Recorded, _state, _today,
)

MESSAGE = "Move my Bluesky post to Saturday 10:00"


class _Run(_Recorded):
    """The recorder; its retry answers as ``retry_delivery`` does (an object with ``as_dict``)."""

    def _fake(self, name):
        touch = super()._fake(name)
        if name != "retry_delivery":
            return touch
        return lambda *args: SimpleNamespace(as_dict=lambda: touch(*args))


def _on_bluesky(action: str) -> ScheduleOp:
    return ScheduleOp(action=action, list="calendar", position=1, named_by="account", network="bluesky",
                      network_quote="Bluesky", at_local="2026-11-28T10:00", at_quote="Saturday 10:00")


def _network_state(*items: dict) -> dict:
    state = _state(*items, message=MESSAGE)
    state[CONNECTED_ACCOUNTS_KEY] = [{"id": X, "platform": "x"}, {"id": BSKY, "platform": "bluesky"}]
    return state


@pytest.mark.parametrize("action,touch", [("cancel", "cancel_delivery"), ("move", "move_delivery"),
                                          ("retry", "retry_delivery")])
def test_a_network_named_op_on_a_calendar_post_takes_only_that_networks_delivery(monkeypatch, action, touch):
    entry = dict(BOTH_NOON, status="failed") if action == "retry" else dict(BOTH_NOON)
    state = _network_state(entry)
    run = _Run(state, monkeypatch)
    getattr(run, f"op_{action}")(_on_bluesky(action), "calendar", state[SCHEDULE_LIST_KEY][0])
    assert run.touched == [(touch, "sp-b")]


@pytest.mark.parametrize("action", ["cancel", "move", "retry"])
def test_a_network_the_calendar_post_is_not_on_touches_nothing(monkeypatch, action):
    entry = dict(X_ONLY, status="failed") if action == "retry" else dict(X_ONLY)
    state = _network_state(entry)
    run = _Run(state, monkeypatch)
    getattr(run, f"op_{action}")(_on_bluesky(action), "calendar", state[SCHEDULE_LIST_KEY][0])
    assert run.touched == []
    assert [(r["code"], r["connection_ids"], r["params"]) for r in run.results] == [
        ("not_on_account", [BSKY], {"on": [X]})]


@pytest.mark.parametrize("action,touch,status", [("cancel", "cancel_delivery", "pending"),
                                                 ("move", "move_delivery", "pending"),
                                                 ("retry", "retry_delivery", "failed")])
def test_a_network_named_op_on_a_board_post_takes_only_that_networks_delivery(monkeypatch, action, touch, status):
    rows = [SimpleNamespace(id="sp-x", social_connection_id=X, status=status),
            SimpleNamespace(id="sp-b", social_connection_id=BSKY, status=status)]
    monkeypatch.setattr(schedule_ops, "_live_deliveries",
                        lambda _db, _user, _post_id, statuses=None: [r for r in rows if r.status in statuses])
    state = _network_state()
    run = _Run(state, monkeypatch)
    run.saved_draft = lambda _entry: SimpleNamespace(id="draft-1")
    getattr(run, f"op_{action}")(_on_bluesky(action), "board", {"id": "card-1", "saved_draft_id": "draft-1"})
    assert run.touched == [(touch, "sp-b")]


def test_no_network_named_still_takes_every_delivery(monkeypatch):
    state = _network_state(BOTH_NOON)
    run = _Run(state, monkeypatch)
    run.op_cancel(ScheduleOp(action="cancel", list="calendar", position=1, named_by="kind"), "calendar",
                  state[SCHEDULE_LIST_KEY][0])
    assert run.touched == [("cancel_delivery", "sp-x"), ("cancel_delivery", "sp-b")]
