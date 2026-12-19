""""save it as a draft for both accounts" / "schedule it on both accounts" puts the
post on the user's connected accounts, not only the post's own.

QA saw a one-post chat on X only: "add an AI image, then save it as a draft for both accounts"
saved the draft on X alone, the reply a bare "Saved to drafts!". The planner now reads the words
into ``every_account`` (+ ``accounts_quote``, ``account_count``) and code expands it
(``op_accounts.every_account_pick``); "both" with more than two accounts asks which, saving
nothing.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.graph.pipeline.op_accounts import named_accounts, op_ask, resolve_accounts, which_account_line
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.turn_quotes import remember_asked_request, start_turn_request
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_draft_saves import THREADS, THREADS_2, X, _apply, _save, writes  # noqa: F401
from tests.unit.agents.test_followups import BLUESKY, _save_state

pytestmark = pytest.mark.usefixtures("fake_redis")


def _every(quote="for both accounts", count=2, network=None, network_quote=""):
    return ManageOperation(action="save_to_drafts", post_id="p1", every_account=True, accounts_quote=quote,
                           account_count=count, network=network, network_quote=network_quote)


def _on_x(state: dict) -> dict:
    state["posts"][0].update(social_connection_id="x-1", per_connection_settings={})
    return state


async def test_both_accounts_saves_one_draft_on_x_and_bluesky(writes):
    state = _on_x(_save_state("add an AI image, then save it as a draft for both accounts",
                              accounts=[BLUESKY, X]))
    summary = await _apply(state, _every())
    (row,) = writes
    assert row["social_connection_id"] == "x-1"  # the post's own account stays its main
    assert row["per_connection_settings"] == {"bs-9": {"target": True}}
    assert summary["done"] == 1 and summary["failed"] == 0
    assert summary["note"] == "It is on your X account @me_on_x and your Bluesky account @me.bsky.social."


async def test_both_with_three_accounts_asks_which_and_saves_nothing(writes):
    state = _on_x(_save_state("save it as a draft for both accounts", accounts=[X, BLUESKY, THREADS]))
    summary = await _apply(state, _every())
    assert writes == [] and summary["done"] == 0
    (ask,) = summary["asks"]
    assert "3 accounts" in ask and "@me.threads (Threads)" in ask and "which ones" in ask
    assert state["_pending_request_message"] == "save it as a draft for both accounts"


async def test_all_my_accounts_takes_every_one(writes):
    state = _on_x(_save_state("save it to drafts for all my accounts", accounts=[X, BLUESKY, THREADS]))
    summary = await _apply(state, _every("for all my accounts", count=None))
    (row,) = writes
    assert row["social_connection_id"] == "x-1"
    assert row["per_connection_settings"] == {"bs-9": {"target": True}, "th-1": {"target": True}}
    assert "@me.threads" in summary["note"]


async def test_both_my_threads_accounts_takes_the_two_on_threads(writes):
    state = _on_x(_save_state("save it as a draft for both my Threads accounts", accounts=[X, THREADS, THREADS_2]))
    await _apply(state, _every("both my Threads accounts", network="threads", network_quote="Threads"))
    (row,) = writes
    assert row["social_connection_id"] == "th-1" and row["per_connection_settings"] == {"th-2": {"target": True}}


async def test_every_account_not_in_the_users_words_keeps_the_posts_own(writes):
    state = _on_x(_save_state("save it to drafts", accounts=[X, BLUESKY]))
    summary = await _apply(state, _every())
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {}
    assert not summary.get("note")


async def test_plain_save_unchanged(writes):
    state = _on_x(_save_state("save it to drafts", accounts=[X, BLUESKY]))
    summary = await _apply(state, _save())
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {}
    assert summary["done"] == 1 and not summary.get("note")


# -- schedule ---------------------------------------------------------------

def _sched_state(message: str, accounts: list[dict]) -> dict:
    return {"_turn_message": message, CONNECTED_ACCOUNTS_KEY: accounts}


def _sched(quote="on both accounts", count=2, ids=(), network="", network_quote=""):
    return ScheduleOp(action="schedule", every_account=True, accounts_quote=quote, account_count=count,
                      connection_ids=list(ids), network=network, network_quote=network_quote)


def test_schedule_on_both_accounts_takes_both_with_no_ids_from_the_planner():
    state = _sched_state("add an image and schedule it for tomorrow 9:00 on both accounts", [X, BLUESKY])
    op = _sched()
    assert resolve_accounts(state, op) == ["x-1", "bs-9"]
    assert named_accounts(state, op) == ["x-1", "bs-9"]  # never "unknown_account"
    assert op_ask(state, op) == {}


def test_schedule_on_both_of_three_accounts_asks_which_ones():
    state = _sched_state("schedule it for 9 on both accounts", [X, BLUESKY, THREADS])
    op = _sched()
    assert resolve_accounts(state, op) == [] and named_accounts(state, op) is None
    ask = op_ask(state, op)
    assert ask["every"] and ask["handles"] == ["me_on_x (X)", "me.bsky.social (Bluesky)", "me.threads (Threads)"]
    assert which_account_line(ask, uk=False) == ("You have 3 accounts (@me_on_x (X), @me.bsky.social (Bluesky), "
                                                 "@me.threads (Threads)) — say which ones it goes to.")
    assert which_account_line(ask, uk=True).startswith("У вас 3 акаунти (")


def test_schedule_every_account_not_the_users_words_is_ignored():
    state = _sched_state("schedule it for 9", [X, BLUESKY])
    op = _sched(ids=["x-1"])
    assert named_accounts(state, op) == ["x-1"]


def test_remember_asked_request_is_unchanged():
    state = {"_turn_message": "x"}
    remember_asked_request(state)
    start_turn_request(state)
    assert state["_asked_request_message"] == "x"
