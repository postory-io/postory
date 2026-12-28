"""One post asked for several networks ("Write a post for X and
Threads") goes to each named network's account.

It went to X alone: the destination was one network. The planner now names the
others (``also_destinations``, kept under the same quote); the lead network's
account takes the post and each other network's account a version. Pure: the
connected accounts are given in state, no database, no model.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph.pipeline import destination_account as da
from app.agents.graph.pipeline.op_accounts import resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.pipeline.versions import build_versions, chat_accounts
from app.agents.tools.post_limits import TURN_ALSO_KEY, TURN_DESTINATION_KEY, set_turn_destination
from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY
from tests.unit.agents.test_destination_account import BS, TH, TH2, X, _staged, _state


def _named(chat: list[str], connected: list[str], destination: str, *also: str) -> dict:
    state = _staged(_state(chat, connected, destination=destination))
    state[TURN_ALSO_KEY] = list(also)
    return state


@pytest.fixture(autouse=True)
def loaded_context(monkeypatch):
    """An account outside the chat: its block as ``account_context`` reads it."""
    monkeypatch.setattr(da, "_load_context", lambda state, account_id: {
        "platform": {TH: "threads", BS: "bluesky"}.get(account_id), "username": "loaded"})


def test_x_and_threads_in_an_x_chat_puts_the_post_on_both():
    state = _named([X], [X, TH], "x", "threads")
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.MAIN and pick["id"] == X and state[TURN_DESTINATION_KEY] == "x"
    da.apply_destination_account(state, "p1")
    post = state["_pending_post:p1"]
    assert "social_connection_id" not in post  # the chat's main X account keeps it
    accounts = da.version_accounts(state, chat_accounts(state))
    assert [(a[0], a[1]) for a in accounts] == [(X, "x"), (TH, "threads")]
    # The Threads account gets its version, and a schedule goes to both.
    outcome = asyncio.run(build_versions({**post, "post": "word " * 80}, accounts, write=None, adapt=False))
    assert outcome.settings[TH]["target"] is True
    post = {**post, "social_connection_id": X, "per_connection_settings": outcome.settings}
    assert resolve_accounts(state, ScheduleOp(action="schedule"), session_post=post) == [X, TH]
    note = " ".join(da.destination_notes(state, 1))
    assert "X @walk_x and Threads @walk_threads" in note


def test_the_main_accounts_network_leads_whatever_order_the_planner_gave():
    state = _named([X], [X, TH], "threads", "x")
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.MAIN and state[TURN_DESTINATION_KEY] == "x"
    assert [p["platform"] for p in pick["also"]] == ["threads"]


def test_several_accounts_on_one_named_network_take_the_usual_one(monkeypatch):
    """One post for X and Threads with two Threads accounts goes to one of them (the default, the
    latest scheduled one's, else the first), named with the other — never Threads left out."""
    monkeypatch.setattr(da, "usual_account", lambda user, ids: None)
    state = _named([X], [X, TH, TH2], "x", "threads")
    da.resolve_destination_account(state)
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X, TH]
    notes = da.destination_notes(state, 1)
    assert notes[0].startswith("Written for X @walk_x") and notes[0].endswith("— when you schedule, it goes to each.")
    assert "you also have" in notes[1] and "@second_threads" in notes[1]


def test_no_account_on_one_named_network_is_said_for_that_one():
    state = _named([X], [X], "x", "bluesky")
    da.resolve_destination_account(state)
    notes = da.destination_notes(state, 1)
    assert len(notes) == 2 and "no Bluesky account connected" in notes[1]
    assert "to each" not in notes[0]
    assert notes[1].endswith("then pick it in Edit & Schedule on the post's card.")


def test_two_networks_off_the_chat_take_the_first_with_an_account_and_a_version_for_the_other():
    state = _named([X], [X, TH, BS], "threads", "bluesky")
    pick = da.resolve_destination_account(state)
    assert pick["status"] == da.PICKED and pick["id"] == TH and state[TURN_DESTINATION_KEY] == "threads"
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == TH
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [TH, BS]


def test_a_lead_on_no_account_hands_the_post_to_the_next_network_with_one():
    state = _named([X], [X, BS], "threads", "bluesky")
    pick = da.resolve_destination_account(state)
    assert pick["id"] == BS and [p["status"] for p in pick["also"]] == [da.NONE]
    da.apply_destination_account(state, "p1")
    assert state["_pending_post:p1"]["social_connection_id"] == BS
    assert not state["_pending_post:p1"].get(ACCOUNTS_CLEARED_KEY)


def test_the_other_networks_need_the_destinations_quote_and_a_destination():
    state = {"_turn_message": "Write a post for X and Threads about pricing"}
    assert set_turn_destination(state, "x", "for X and Threads", ["threads", "x", "nope"]) == "x"
    assert state[TURN_ALSO_KEY] == ["threads"]
    set_turn_destination(state, "x", "for Bluesky", ["threads"])  # a quote not in the message
    assert state[TURN_DESTINATION_KEY] is None and state[TURN_ALSO_KEY] == []
    # One wrong edge word still keeps them all.
    assert set_turn_destination(state, "x", "one post for X and Threads", ["threads", "bluesky"]) == "x"
    assert state[TURN_ALSO_KEY] == ["threads"]
    set_turn_destination(state, "x", "for X")  # an edit planner names no others
    assert state[TURN_ALSO_KEY] == []


def test_a_timed_schedule_of_a_post_on_no_account_asks_which_account(monkeypatch):
    """"Write a post for Threads … and schedule it tomorrow at 9" with two Threads
    accounts: the schedule said "No account is chosen for this chat — pick one with
    Write for" though the chat has its X account; the post is the one with none."""
    from datetime import datetime, timezone

    from app.services import studio_actions, studio_placement

    post = {"id": "p1", "post": "hi", ACCOUNTS_CLEARED_KEY: True, "social_connection_id": None}
    monkeypatch.setattr(studio_placement, "_save", lambda *a, **k: ({"code": "draft_saved"}, type("P", (), {"id": "d1"})()))
    monkeypatch.setattr(studio_actions, "schedule", lambda *a, **k: pytest.fail("scheduled on no account"))
    results, saved = [], {}
    at = datetime(2026, 11, 22, 7, tzinfo=timezone.utc)
    studio_placement._place_batch(None, None, _state([X], [X, TH, TH2]), [post], [at], "schedule_at", {}, results, saved)
    assert [r["code"] for r in results] == ["needs_account"] and saved == {"p1": "d1"}


def test_a_handle_answering_which_account_schedules_at_the_time_the_asked_turn_named():
    """(e) "… and schedule it tomorrow at 9" → "which account?" → "@handle": the time is
    the asked turn's, kept as its quotable request; never asked again."""
    from app.agents.graph.pipeline.schedule_ops import resolve_time
    from app.agents.shared.turn_quotes import remember_account_ask, start_turn_request

    state = {"_turn_message": "Write a post for Threads about oolong and schedule it for tomorrow at 9",
             "_user_timezone": "Europe/Kyiv"}
    remember_account_ask(state, [{"op": "place", "code": "draft_saved"}])
    start_turn_request(state)
    assert not state["_asked_request_message"]  # no account asked: nothing carried
    state["_turn_message"] = "Write a post for Threads about oolong and schedule it for tomorrow at 9"
    remember_account_ask(state, [{"op": "place", "code": "needs_account"}])
    start_turn_request(state)
    state["_turn_message"] = "@walk_threads"
    op = ScheduleOp(action="schedule", at_local="2026-11-22T09:00", at_quote="tomorrow at 9")
    assert resolve_time(state, op) is not None
    start_turn_request(state)  # one turn only
    assert resolve_time(state, op) is None


def test_the_calendar_draft_of_a_card_on_no_account_is_never_scheduled_on_the_chats():
    """"Schedule it tomorrow at 9" read "it" as the card's saved draft in the calendar
    and sent it to the chat's X account (preflight failed there): its card is on none."""
    state = _state([X], [X, TH, TH2])
    state["posts"] = [{"id": "p1", "post": "hi", "saved_draft_id": "d1", ACCOUNTS_CLEARED_KEY: True}]
    op = ScheduleOp(action="schedule")
    assert resolve_accounts(state, op, item={"kind": "draft", "post_id": "d1"}) == []
    assert resolve_accounts(state, op, item={"kind": "draft", "post_id": "other"}) == [X]  # not a card's: as before
    state["_turn_message"] = "schedule it on Threads @walk_threads tomorrow at 9"
    named = ScheduleOp(action="schedule", connection_ids=[TH], accounts_quote="@walk_threads")
    assert resolve_accounts(state, named, item={"kind": "draft", "post_id": "d1"}) == [TH]
    guessed = ScheduleOp(action="schedule", connection_ids=[TH])  # one of two, not the user's pick: asks
    assert resolve_accounts(state, guessed, item={"kind": "draft", "post_id": "d1"}) == [TH]  # the handle typed
    state["_turn_message"] = "schedule it on Threads tomorrow at 9"
    assert resolve_accounts(state, guessed, item={"kind": "draft", "post_id": "d1"}) == []


def test_both_threads_accounts_ticked_in_write_for_are_both_named():
    """Two accounts of one network ticked in "Write for" both get the post, and the reply names both."""
    state = _named([X, TH, TH2], [X, TH, TH2], "x", "threads")
    da.resolve_destination_account(state)
    assert [a[0] for a in da.version_accounts(state, chat_accounts(state))] == [X, TH, TH2]
    note = da.destination_notes(state, 1)[0]
    assert "Threads @walk_threads and @second_threads" in note, note
