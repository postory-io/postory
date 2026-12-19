"""The board says which account holds its own version, as it stands now.

X's version of a LinkedIn + X + Threads post was split and the split undone on the card; "make post 2
a thread" answered "Its X version is already split", the agent's earlier reply its only source.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.prompt import BOARD_CUT_LINE, BOARD_FULL_CHARS, BOARD_LEGEND, board_block
from tests.unit.agents.test_thread_after_set_accounts import LI, TH, X, _state

pytestmark = pytest.mark.unit

TARGET = {"target": True}
WHERE = "LinkedIn @me_li, X @me_x{x}, Threads @me_th"


def _board(x: dict, **post) -> str:
    return board_block(_state(**{"post": "One text for all.", **post,
                                 "per_connection_settings": {X: {**TARGET, **x}, TH: TARGET}}))


@pytest.mark.parametrize("own, mark", [
    ({"parts_override": ["First SECRET.", "Second."]}, " (own text, 2 parts)"),
    ({"parts_override": ["Short 👍"]}, " (own text, 1 part, chars 8)"),  # X's count: an emoji is 2
    ({"content_override": "Typed on the card SECRET"}, " (own text, 1 part, chars 24)"),
    ({"content_override": ""}, " (own text, 1 part, chars 0)"),  # an own blank caption
    ({}, ""),
    ({"parts_override": None, "content_override": None}, ""),
    ({"parts_override": []}, ""),
])
def test_an_accounts_own_version_is_marked_with_its_parts_and_never_its_text(own, mark):
    board = _board(own)
    line = f"[1] chars 17 · {WHERE.format(x=mark)}: One text for all."
    assert line in board and "SECRET" not in board


def test_an_undone_split_leaves_no_mark():
    split = _board({"parts_override": ["First.", "Second."], "content_override": None})
    undone = _board({})
    assert "X @me_x (own text, 2 parts)" in split
    assert "own text" not in undone.replace(BOARD_LEGEND, "")


def test_the_main_account_and_a_threads_accounts_are_marked_too():
    board = board_block(_state(post="One.", parts=["One.", "Two."], per_connection_settings={
        LI: {"content_override": "One post there"}, X: TARGET}))
    assert "LinkedIn @me_li (own text, 1 part, chars 14), X @me_x" in board and "· part 1 only" not in board
    shared = board_block(_state(post="One.", parts=["One.", "Two."], per_connection_settings={X: TARGET}))
    assert "LinkedIn @me_li, X @me_x · part 1 only: LinkedIn" in shared


def test_a_cut_board_marks_it_too():
    board = _board({"parts_override": ["First.", "Second.", "Third."]}, post="w " * BOARD_FULL_CHARS)
    assert BOARD_CUT_LINE in board and "X @me_x (own text, 3 parts), Threads @me_th" in board


def test_a_version_of_an_account_the_post_no_longer_goes_to_is_not_listed():
    board = board_block(_state(post="One.", per_connection_settings={X: {"content_override": "Left over"}}))
    assert "[1] chars 4 · LinkedIn @me_li: One." in board and "own text" not in board.replace(BOARD_LEGEND, "")


def test_the_legend_does_not_contradict_part_1_only():
    board = board_block(_state(post="One.", parts=["One.", "Two."], per_connection_settings={}))
    assert "part 1 only: LinkedIn" in board and "whole unless under part 1 only" in BOARD_LEGEND
