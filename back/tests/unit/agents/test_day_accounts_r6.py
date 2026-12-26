"""Round 6: the account a day-named cancel, move or retry names is carried everywhere it acts or speaks.

- "Cancel my Friday Bluesky post" with one Friday post on X and Bluesky: the planner's "which one?" on Bluesky became
  an op on that post with no accounts, and both deliveries were cancelled (``_on_day_named``).
- The same message with only an X post that Friday got "Nothing is scheduled on Fri Nov 27." — it is "No Bluesky
  post is scheduled on Fri Nov 27.", and the nearest named is a Bluesky one (``_none_on_day``).
- An op naming Bluesky on an X-only post took every delivery (``entry_rows``' fallback): it is refused.
- The empty-day line is said only for a day the calendar list covers, and never over the planner's own search.

From the plan's fields, the calendar rows and the turn's texts only. Pinned here, no model called.
"""

from __future__ import annotations

import pytest
from freezegun import freeze_time

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY, _Run
from app.agents.graph.pipeline.schedule_schemas import PostSearch, ScheduleOp, SchedulePlan
from app.agents.graph.pipeline.schedule_which_post import pick_check, widened
from app.agents.graph.schedule_refusals import refusal_line
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, CHAT_USER_MESSAGES_KEY

REQUEST = "Cancel my Friday Bluesky post"
FRIDAY = "2026-11-27"
X, BSKY = "conn-x", "conn-bsky"
BOTH_NOON = {"kind": "scheduled", "post_id": "p12", "at": "2026-11-27T12:00:00+00:00", "connection_id": X,
             "connection_ids": [X, BSKY], "scheduled_post_id": "sp-x", "preview": "Noon",
             "deliveries": [{"scheduled_post_id": "sp-x", "connection_id": X},
                            {"scheduled_post_id": "sp-b", "connection_id": BSKY}]}
BSKY_DRAFT = {"kind": "draft", "post_id": "d9", "at": "2026-11-27T09:00:00+00:00", "connection_id": BSKY,
              "connection_ids": [BSKY], "preview": "Draft"}
X_ONLY = {"kind": "scheduled", "post_id": "p15", "at": "2026-11-27T15:00:00+00:00", "connection_id": X,
          "connection_ids": [X], "scheduled_post_id": "sp-x15", "preview": "Three",
          "deliveries": [{"scheduled_post_id": "sp-x15", "connection_id": X}]}
BSKY_SAT = {"kind": "scheduled", "post_id": "s1", "at": "2026-11-28T10:00:00+00:00", "connection_id": BSKY,
            "connection_ids": [BSKY], "scheduled_post_id": "sp-bs", "preview": "Sat",
            "deliveries": [{"scheduled_post_id": "sp-bs", "connection_id": BSKY}]}


@pytest.fixture(autouse=True)
def _today():
    with freeze_time("2026-11-26 12:00:00"):
        yield


def _state(*items: dict, message: str = REQUEST) -> dict:
    return {"_turn_message": message, ASKED_REQUEST_KEY: "", CHAT_USER_MESSAGES_KEY: [message], "posts": [],
            "selected_post_id": None, "social_connection_id": X, "social_connection_ids": [X, BSKY],
            SCHEDULE_LIST_KEY: [dict(i) for i in items], SCHEDULE_ACCOUNTS_KEY: {X: "x", BSKY: "bluesky"}}


def _asked_cancel(**fields) -> SchedulePlan:
    return SchedulePlan(error_code="needs_post", needs_post_action=fields.pop("action", "cancel"),
                        ref_date=fields.pop("ref_date", FRIDAY), connection_ids=[BSKY], accounts_quote="Bluesky",
                        **fields)


class _Recorded(_Run):
    """A run that records the deliveries it would touch, with no DB or rescue mirror."""

    def __init__(self, state, monkeypatch):
        super().__init__(None, None, state)
        from app.services import studio_actions

        self.touched: list[tuple[str, str]] = []
        for name in ("cancel_delivery", "move_delivery", "retry_delivery"):
            monkeypatch.setattr(studio_actions, name, self._fake(name))

    def _fake(self, name):
        def touch(_db, _user, row_id, *_args):
            self.touched.append((name, str(row_id)))
            return {"op": name, "ok": True, "code": "done"}
        return touch

    def mirror(self, **entry) -> None:
        return None

    def failed_accounts(self, post_ids) -> dict:
        """The calendar's failed lines, as the delivery tables hold them."""
        return {d["connection_id"]: d["scheduled_post_id"] for item in self.state[SCHEDULE_LIST_KEY]
                if item.get("status") == "failed" and item["post_id"] in post_ids for d in item["deliveries"]}


def test_a_cancel_naming_bluesky_cancels_only_its_bluesky_delivery(monkeypatch):
    """s1: the 12:00 post on X and Bluesky and a Bluesky draft at 09:00; the planner asked over both on
    Bluesky. The one post a cancel can act on is it — on Bluesky alone."""
    state = _state(BSKY_DRAFT, BOTH_NOON)
    out = widened(state, _asked_cancel(calendar_candidates=[1, 2]))
    assert [(o.action, o.position, o.connection_ids) for o in out.operations] == [("cancel", 2, [BSKY])]
    run = _Recorded(state, monkeypatch)
    run.op_cancel(out.operations[0], "calendar", state[SCHEDULE_LIST_KEY][1])
    assert run.touched == [("cancel_delivery", "sp-b")]


def test_no_post_on_the_named_network_that_day_says_so_by_name():
    """s2: only an X post scheduled Friday — "Nothing is scheduled" while it goes out. Asked by the planner or
    planned as an op on the X post alike; the nearest named is the Bluesky one."""
    for items, line in (((X_ONLY,), "No Bluesky post is scheduled on Fri Nov 27."),
                        ((X_ONLY, BSKY_SAT),
                         "No Bluesky post is scheduled on Fri Nov 27. The nearest Bluesky post is Sat Nov 28, 10:00.")):
        state = _state(*items)
        asked = widened(state, _asked_cancel(calendar_candidates=[1]))
        op = pick_check(state, SchedulePlan(operations=[ScheduleOp(  # a pick by the last message's words
            action="cancel", list="calendar", position=1, named_by="answer", pick_quote="the 15:00 one",
            ref_date=FRIDAY, connection_ids=[BSKY], accounts_quote="Bluesky")]))
        for out in (asked, op):
            assert not out.operations and out.error_code == "post_not_found" and out.error == line, items


def test_a_cancel_planned_on_the_days_bluesky_draft_says_none_is_scheduled_there():
    """r6 dev walk: the planner put the cancel on the Friday Bluesky draft (named by its account, the one Bluesky post
    that day) while only an X post was scheduled: "That post isn't scheduled." Now the day's line, by name."""
    state = _state(BSKY_DRAFT, X_ONLY)
    op = ScheduleOp(action="cancel", list="calendar", position=1, named_by="account", connection_ids=[BSKY],
                    accounts_quote="Bluesky", ref_date=FRIDAY)
    out = pick_check(state, SchedulePlan(operations=[op]))
    assert not out.operations and out.error == "No Bluesky post is scheduled on Fri Nov 27."
    # "Cancel it" names its post outright: left as planned (its own refusal says what it is).
    it = op.model_copy(update={"named_by": "it"})
    assert pick_check(state, SchedulePlan(operations=[it])).operations == [it]


def test_a_retry_naming_bluesky_names_it_too():
    failed_x = dict(X_ONLY, status="failed")
    out = widened(_state(failed_x, message="Retry my Friday Bluesky post"),
                  _asked_cancel(action="retry", calendar_candidates=[1]))
    assert out.error == "No Bluesky post failed on Fri Nov 27."


@pytest.mark.parametrize("action", ["cancel", "move", "retry"])
def test_an_op_naming_an_account_the_post_is_not_on_touches_nothing(monkeypatch, action):
    """Probe: cancel an X-only post with connection_ids=[Bluesky] cancelled the X delivery (the fallback to
    every delivery). It is refused, naming where the post is."""
    entry = dict(X_ONLY, status="failed") if action == "retry" else dict(X_ONLY)
    state = _state(entry, message="Move my Bluesky post to Saturday 10:00")
    op = ScheduleOp(action=action, list="calendar", position=1, named_by="account", connection_ids=[BSKY],
                    accounts_quote="Bluesky", at_local="2026-11-28T10:00", at_quote="Saturday 10:00")
    run = _Recorded(state, monkeypatch)
    getattr(run, f"op_{action}")(op, "calendar", state[SCHEDULE_LIST_KEY][0])
    assert run.touched == []
    assert [(r["code"], r["connection_ids"], r["params"]) for r in run.results] == [
        ("not_on_account", [BSKY], {"on": [X]})]
    assert refusal_line(state, run.results[0], False) == (
        "Your Fri Nov 27, 15:00 post isn't scheduled on Bluesky — it's on X. I left it as it is.")


def test_named_accounts_on_the_post_still_take_only_theirs_and_none_named_takes_all(monkeypatch):
    state = _state(BOTH_NOON, message="Cancel my Friday post")
    run = _Recorded(state, monkeypatch)
    run.op_cancel(ScheduleOp(action="cancel", list="calendar", position=1, named_by="kind"), "calendar",
                  state[SCHEDULE_LIST_KEY][0])
    assert run.touched == [("cancel_delivery", "sp-x"), ("cancel_delivery", "sp-b")]
    # Adding accounts at a new time moves the post's own deliveries there: every one.
    op = ScheduleOp(action="schedule", list="calendar", position=1, named_by="it", connection_ids=["conn-threads"])
    assert run.entry_rows(op, dict(X_ONLY), widen=True) == ["sp-x15"]


def test_a_day_past_the_list_or_a_search_asked_gets_no_empty_day_line():
    """Minor: "Nothing is scheduled on Wed Dec 30" for a day the list never covers (the next 30 days). Past
    the window the plan stays as the planner made it; with its own search asked, the search answers."""
    state = _state(X_ONLY)
    far = _asked_cancel(calendar_candidates=[1], ref_date="2026-12-30")
    assert widened(state, far) == far
    op = ScheduleOp(action="cancel", list="calendar", position=1, named_by="answer", pick_quote="the 15:00 one",
                    ref_date="2026-12-30")
    out = pick_check(state, SchedulePlan(operations=[op]))
    assert out.error_code != "post_not_found" and "Dec 30" not in out.error
    find = PostSearch(date_from=FRIDAY, date_to=FRIDAY, connection_ids=[BSKY])
    searched = _asked_cancel(calendar_candidates=[1], find=find)
    assert widened(state, searched) == searched
    on_op = pick_check(state, SchedulePlan(operations=[op.model_copy(update={
        "ref_date": FRIDAY, "connection_ids": [BSKY]})], find=find))
    assert not on_op.operations and on_op.error_code == "" and on_op.find == find
