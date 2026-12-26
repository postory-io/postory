"""8-10: a redo keeps the account its post is on (8), placement takes the
free slots of each post's own accounts (9), and a multi-post redo's new post takes the
replaced cards' place (10).

No model is called; the placement tests run on the real database.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline import destination_account
from app.agents.graph.pipeline.destination_account import (
    apply_destination_account,
    destination_notes,
    keep_own_accounts,
    own_pick,
    resolve_destination_account,
)
from app.agents.graph.pipeline.regeneration import replacement_slot, settle_regeneration
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.preference_helpers import build_writer_preferences_display
from app.agents.tools.post_limits import (
    TURN_DESTINATION_KEY,
    content_platform_for_turn,
    resolve_char_limit,
    writing_state,
)
from app.agents.tools.post_order import SLOT_BEFORE_KEY, SLOT_INDEX_KEY, place_pending_posts
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.services.publish import queue
from app.services.studio_placement import place
from tests.factories import make_threads_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_studio_placement import H, _monday, _session_post, _state, account  # noqa: F401

X1, THREADS_ONLY = "x-1", "threads-9"


def _x_chat(*posts: dict) -> dict:
    """A chat on one free X account; the user's Threads account is not in it."""
    return {
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None, "writer_instructions": "End every post with BANANA."},
        "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Start with KIWI."}},
        "social_connection_ids": [X1],
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": THREADS_ONLY, "platform": "threads", "username": "me_th"}],
        "posts": list(posts),
    }


@pytest.fixture
def threads_context(monkeypatch):
    monkeypatch.setattr(destination_account, "_load_context",
                        lambda state, account_id: {"writer_instructions": None, "username": "me_th"})


# ---------------------------------------------------------------------------
# 8 — a redo keeps the account its post is on
# ---------------------------------------------------------------------------


def test_redoing_a_threads_post_in_an_x_chat_writes_it_for_threads_again(threads_context):
    state = _x_chat(make_session_post(id="p1", post="t" * 300, social_connection_id=THREADS_ONLY))

    pick = resolve_destination_account(state, ["p1"])

    assert pick["id"] == THREADS_ONLY and pick["platform"] == "threads" and pick["kept"]
    assert state[TURN_DESTINATION_KEY] == "threads"
    platform = content_platform_for_turn(state)
    assert platform == "threads" and resolve_char_limit(state, None, platform)[0] == 500
    prefs = build_writer_preferences_display(writing_state(state))
    assert "KIWI" in prefs and "BANANA" not in prefs  # Threads has none of its own: the global ones
    # The new post goes on Threads, and the reply says nothing: nothing moved.
    state["_pending_post:n1"] = make_session_post(id="n1", post="new")
    apply_destination_account(state, "n1")
    assert state["_pending_post:n1"]["social_connection_id"] == THREADS_ONLY
    assert destination_notes(state, 1) == []


def test_redoing_the_chats_own_post_changes_nothing(threads_context):
    state = _x_chat(make_session_post(id="p1", post="x", social_connection_id=X1))
    assert resolve_destination_account(state, ["p1"]) is None
    assert state.get(TURN_DESTINATION_KEY) is None
    assert resolve_char_limit(state, None, content_platform_for_turn(state))[0] == 280


def test_a_redo_of_posts_on_two_accounts_has_no_one_pick_and_keeps_each_ones(threads_context):
    """Each redone post comes back for its own account, not the chat's main one."""
    state = _x_chat(make_session_post(id="p1", post="a", social_connection_id=THREADS_ONLY),
                    make_session_post(id="p2", post="b", social_connection_id=X1))
    assert resolve_destination_account(state, ["p1", "p2"]) is None
    keep_own_accounts(state, state["posts"])
    assert [own_pick(state, n)["id"] for n in (0, 1)] == [THREADS_ONLY, X1]


def test_a_network_named_this_turn_still_wins_over_the_posts_account(threads_context):
    state = _x_chat(make_session_post(id="p1", post="a", social_connection_id=THREADS_ONLY))
    state[TURN_DESTINATION_KEY] = "x"  # "redo post 1 for X": the chat's main account, as named
    assert resolve_destination_account(state, ["p1"]) is None
    assert content_platform_for_turn(state) == "x"


# ---------------------------------------------------------------------------
# 9 — placement takes the free slots of each post's own accounts
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_a_threads_post_in_an_x_chat_takes_threads_free_slots(db, account):
    user, x = account  # X's slots: 10:00 and 16:00
    threads = make_threads_connection(db, user)
    db.add(ConnectionPublishPrefs(connection_id=threads.id, user_id=user.id,
                                  slots=[s.as_dict() for s in queue.every_day(("12:00",))]))
    db.commit()
    monday = _monday()
    state = _state(x, social_connection_ids=[str(x.id)])
    on_x, on_threads = _session_post(x, 1), _session_post(threads, 2)

    results, saved = place(db, user, state, [on_x, on_threads], {"kind": "free_slots", "per_day": 1},
                           now=monday - 2 * H)

    by_post = {r["session_post_id"]: r for r in results if r.get("code") == "draft_saved"}
    assert by_post["p1"]["at"] == (monday + 10 * H).isoformat()   # X's first slot
    assert by_post["p2"]["at"] == (monday + 12 * H).isoformat()   # Threads' own, not X's Tuesday 10:00
    assert by_post["p2"]["connection_ids"] == [str(threads.id)]
    assert set(saved) == {"p1", "p2"}


# ---------------------------------------------------------------------------
# 10 — a multi-post redo's new post takes the replaced cards' place
# ---------------------------------------------------------------------------


def test_the_new_post_of_a_three_to_one_redo_goes_where_the_first_replaced_card_was():
    p0 = make_session_post(id="p0", post="old 1", saved_draft_id="d0")
    p1 = make_session_post(id="p1", post="old 2", saved_draft_id="d1")
    p2 = make_session_post(id="p2", post="old 3", saved_draft_id="d2")
    tail = make_session_post(id="p3", post="other")
    state = {"posts": [p0, p1, p2, tail], "_turn_archived_count": 0,
             "_pending_post:new0": make_session_post(id="new0", post="one new")}

    settle_regeneration(state, ["p0", "p1", "p2"], [{"success": True, "post_id": "new0"}], 1)

    new = state.pop("_pending_post:new0")
    assert (new[SLOT_BEFORE_KEY], new[SLOT_INDEX_KEY]) == ("p1", 0)
    board = place_pending_posts(state["posts"], [new])
    assert [p["id"] for p in board] == ["new0", "p1", "p2", "p3"]  # was: p1, p2, p3, new0


def test_replacement_slot_reads_the_first_archived_card():
    board = [{"id": i} for i in ("a", "b", "c", "d")]
    assert replacement_slot(board, ["b", "c"]) == {SLOT_BEFORE_KEY: "d", SLOT_INDEX_KEY: 1}
    assert replacement_slot(board, ["d"]) == {SLOT_BEFORE_KEY: None, SLOT_INDEX_KEY: 3}
    assert replacement_slot(board, []) is None
