"""Two reply lines a user saw.

l — "schedule it on both my Threads accounts" said "on Threads" and the same pacing
heads-up twice (one per account). Two accounts of one network are named by handle,
and one heads-up is said per kind and time, naming its accounts.

m — "Write a post for Threads … and schedule it for tomorrow at 9" with two Threads
accounts never said the time was kept. The placement that held the schedule (its
``needs_account`` with ``at``) now says it; the destination note keeps to the fact.
"""

from __future__ import annotations

from app.agents.graph.pipeline.create_place import PLAN_ACTIONS_KEY, placement_lines
from app.agents.graph.pipeline.destination_account import destination_notes
from app.agents.graph.schedule_finalize import result_line
from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY

TA = {"id": "th-a", "platform": "threads", "username": "anna"}
TB = {"id": "th-b", "platform": "threads", "username": "bob"}
X = {"id": "x-1", "platform": "x", "username": "me"}
AT = "2026-11-22T09:00:00+02:00"
STATE = {"_connected_accounts": [X, TA, TB], "_connected_accounts_known": True, "_timezone": "Europe/Kyiv"}
CLOSE = {"code": "too_close", "next_allowed_at": "2026-11-22T09:10:00+02:00"}


def _scheduled(ids, warnings, uk=False) -> str:
    r = {"op": "schedule", "ok": True, "code": "scheduled", "board_n": 1, "at": AT, "connection_ids": ids,
         "params": {"pace_warnings": warnings}}
    return result_line(dict(STATE), r, uk)


def test_both_accounts_of_one_network_are_named_and_one_heads_up_said():
    line = _scheduled(["th-a", "th-b"], [{**CLOSE, "connection_id": "th-a"}, {**CLOSE, "connection_id": "th-b"}])
    assert "on Threads @anna, Threads @bob." in line
    assert line.count("Heads-up") == 1 and "Threads @anna, Threads @bob have another post" in line
    uk = _scheduled(["th-a", "th-b"], [{**CLOSE, "connection_id": "th-a"}, {**CLOSE, "connection_id": "th-b"}], True)
    assert uk.count("Увага") == 1 and "Threads @anna, Threads @bob" in uk


def test_one_of_two_accounts_picked_is_named_by_handle():
    """"@anna" picked one of two Threads accounts; the reply said "on Threads"."""
    line = _scheduled(["th-a", "x-1"], [{**CLOSE, "connection_id": "th-a"}])
    assert "on X, Threads @anna." in line and "Heads-up: Threads @anna has another post" in line
    uk = result_line(dict(STATE), {"op": "schedule", "ok": True, "code": "queued", "board_n": 1, "at": AT,
                                   "connection_ids": ["th-b"], "params": {}}, True)
    assert "у Threads @bob" in uk


def test_the_only_account_on_a_network_keeps_its_network_name():
    state = {**STATE, "_connected_accounts": [X, TA]}
    r = {"op": "schedule", "ok": True, "code": "scheduled", "board_n": 1, "at": AT, "connection_ids": ["th-a", "x-1"],
         "params": {}}
    assert "on X, Threads." in result_line(state, r, False)


def test_different_times_stay_two_heads_ups():
    later = {**CLOSE, "next_allowed_at": "2026-11-22T09:30:00+02:00", "connection_id": "th-b"}
    assert _scheduled(["th-a", "th-b"], [{**CLOSE, "connection_id": "th-a"}, later]).count("Heads-up") == 2


def _held_state() -> dict:
    return {**STATE, TURN_DESTINATION_ACCOUNT_KEY: {"status": "several", "platform": "threads", "id": None,
                                                   "handles": ["anna", "bob"]},
            PLAN_ACTIONS_KEY: {"placement_schedule": True}}


def test_which_account_is_asked_once_and_two_of_one_name_are_named_once():
    """Two TikTok accounts of one handle, asked for by the destination and again by the setting."""
    from app.agents.graph.pipeline.schedule_settings_ops import settings_line

    ask = {"op": "set_settings", "ok": False, "code": "needs_account", "connection_ids": ["a", "b"],
           "params": {"network": "threads", "handles": ["anna", "anna"], "key": "reply_control"}}
    state = {**_held_state(), PLAN_ACTIONS_KEY: {}}
    state[TURN_DESTINATION_ACCOUNT_KEY]["handles"] = ["anna", "anna"]
    (note,) = destination_notes(state, 1)
    assert note.startswith("You have 2 Threads accounts (@anna), so") and "name it when" not in note
    assert "accounts (" not in settings_line(state, ask, False)
    assert settings_line(STATE, ask, False).startswith("You have 2 Threads accounts (@anna) —")


def test_a_held_schedule_says_the_time_is_kept():
    state = _held_state()
    (note,) = destination_notes(state, 1)
    assert note == "You have 2 Threads accounts (@anna, @bob), so it is on no account yet."
    lines = placement_lines(state, [{"op": "place", "code": "needs_account", "session_post_id": "p1", "at": AT}])
    assert lines == ["Name the account and it is scheduled for Sun Nov 22, 9:00, as you asked — "
                     "or pick one in Edit & Schedule on the post's card."]


def test_without_a_schedule_the_note_still_says_how_to_pick():
    state = {**_held_state(), PLAN_ACTIONS_KEY: {}}
    (note,) = destination_notes(state, 1)
    assert "pick one in Edit & Schedule on the post's card, or name it when you schedule" in note


def test_several_posts_on_no_account_take_a_subject():
    """created>1 read "so them are on no account yet"."""
    (note,) = destination_notes(_held_state(), 2)
    assert note == "You have 2 Threads accounts (@anna, @bob), so these posts are on no account yet."
    (note,) = destination_notes({**_held_state(), PLAN_ACTIONS_KEY: {}}, 2)
    assert "so these posts are on no account yet — pick one" in note and "them are" not in note
