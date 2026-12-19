"""Chat v2's board carries each post's delivery state per account, read fresh once a turn.

qa of: a board post scheduled in the Calendar after the chat said it had no time; "move post 1
two hours later" was answered from the chat's history (no time) and get_post_setup was never called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2 import nodes
from app.agents.graph.agent_v2.nodes import BOARD_LOCKS_KEY, read_board_locks
from app.agents.graph.agent_v2.prompt import BOARD_LEGEND, DELIVERY_LEGEND, board_block
from app.services.sessions import card_issues
from app.services.sessions.card_issues import board_locks, card_locks, load_board_locks
from tests.factories import make_connection, make_post, make_scheduled_post
from tests.unit.agents.test_thread_after_set_accounts import LI, TH, X, _state

AT = "2026-12-04T07:00:00+00:00"  # 09:00 in Kyiv


def _board(locks, **extra) -> str:
    state = _state(post="One text.", per_connection_settings={X: {"target": True}})
    state.update({"_timezone": "Europe/Kyiv", **extra})
    if locks is not ...:
        state[BOARD_LOCKS_KEY] = locks
    return board_block(state)


@pytest.mark.parametrize("lock, mark", [
    ({"lock": "queued", "at": AT}, " (queued Fri 2026-12-04 09:00)"),
    ({"lock": "publishing", "at": AT}, " (publishing)"),
    ({"lock": "published", "at": AT}, " (published)"),
    ({"lock": None, "failed": True, "at": AT}, " (failed)"),
])
def test_each_accounts_delivery_is_marked_on_its_board_line(lock, mark):
    board = _board({"p1": {X: lock}})
    assert f"[1] chars 9 · LinkedIn @me_li, X @me_x{mark}: One text." in board
    assert f"{BOARD_LEGEND} {DELIVERY_LEGEND}" in board


def test_a_queued_time_is_the_chats_zone_and_utc_without_one():
    assert "X @me_x (queued Fri 2026-12-04 07:00)" in _board({"p1": {X: {"lock": "queued", "at": AT}}}, _timezone=None)


def test_no_delivery_leaves_no_mark_and_the_legend_says_what_none_means():
    board = _board({})
    assert "[1] chars 9 · LinkedIn @me_li, X @me_x: One text." in board and DELIVERY_LEGEND in board


def test_an_account_a_delivery_keeps_is_listed_though_off_the_picker():
    board = _board({"p1": {TH: {"lock": "queued", "at": AT}}})
    assert "LinkedIn @me_li, X @me_x, Threads @me_th (queued Fri 2026-12-04 09:00): One text." in board
    # a failed delivery keeps no account ticked (card_issues.card_accounts)
    assert "Threads" not in _board({"p1": {TH: {"lock": None, "failed": True}}}).split("[1]")[1].split(":")[0]


@pytest.mark.parametrize("locks", [None, ...])
def test_an_unread_board_is_listed_as_before(locks):
    board = _board(locks)
    assert DELIVERY_LEGEND not in board and BOARD_LEGEND in board
    assert "[1] chars 9 · LinkedIn @me_li, X @me_x: One text." in board


def test_a_failed_read_gives_none_and_never_fails_the_turn(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(card_issues, "board_locks", boom)
    assert load_board_locks("11111111-1111-1111-1111-111111111111", [{"id": "p1", "saved_draft_id": LI}]) is None


async def test_the_turn_reads_the_boards_deliveries_once_in_agent_source(monkeypatch):
    calls = []
    monkeypatch.setattr(card_issues, "load_board_locks", lambda uid, posts: calls.append((uid, posts)) or {"p1": {}})
    got = await read_board_locks({"_user_id": "u1", "posts": [{"id": "p1"}, "junk"]})
    assert got == {"p1": {}} and calls == [("u1", [{"id": "p1"}])]
    assert nodes.BOARD_LOCKS_KEY == BOARD_LOCKS_KEY


def test_one_read_gives_each_board_posts_latest_delivery_per_account(db, test_user, monkeypatch):
    x = make_connection(db, test_user, platform="x")
    th = make_connection(db, test_user, platform="threads")
    draft, shadow, other = (make_post(db, test_user) for _ in range(3))
    soon = datetime.now(timezone.utc) + timedelta(hours=3)
    make_scheduled_post(db, test_user, draft, x, scheduled_at=soon)
    make_scheduled_post(db, test_user, shadow, th, status="published", published_at=soon)
    make_scheduled_post(db, test_user, other, x, status="failed")
    make_scheduled_post(db, test_user, other, th, status="cancelled")
    posts = [{"id": "a", "saved_draft_id": str(draft.id), "db_post_id": str(shadow.id)},
             {"id": "b", "saved_draft_id": str(other.id)}, {"id": "c"}]
    queries, real = [], card_issues._lock_rows
    monkeypatch.setattr(card_issues, "_lock_rows", lambda *a: queries.append(a) or real(*a))
    out = board_locks(db, test_user, posts)
    assert len(queries) == 1  # one read for the whole board
    monkeypatch.setattr(card_issues, "_lock_rows", real)
    assert out["a"][str(x.id)] == {"lock": "queued", "at": soon.isoformat()}
    assert out["a"][str(th.id)]["lock"] == "published"
    assert out["b"] == {str(x.id): {"lock": None, "failed": True, "at": out["b"][str(x.id)]["at"]}}
    assert "c" not in out
    assert out["a"] == card_locks(db, test_user, posts[0]) and out["b"] == card_locks(db, test_user, posts[1])
