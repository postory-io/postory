"""A planner's quote counts only with whole-word edges in the user's text.

``quoted_this_turn`` matched a raw substring, so a wrong field the planner declared passed its one
guard on a quote cut out of a word: count "3" in "30 posts", "Thread" in "Threads", "about X" in
"a post about x-ray safety". A letter beside a digit ("9" of "9am") and a punctuation edge stay a
boundary. No model is called: each test hands code the quote a planner returned.
"""

from __future__ import annotations

import pytest

from app.agents.shared.turn_quotes import quoted_this_turn, remember_chat_messages


def _turn(message: str, *earlier_newest_first: str) -> dict:
    state = {"_turn_message": message}
    remember_chat_messages(state, list(earlier_newest_first))
    return state


@pytest.mark.parametrize("message, quote", [
    ("write 30 posts about our launch", "3"),
    ("one short Threads post about the launch", "Thread"),
    ("a post about x-ray safety", "a post about X"),
    ("a post about x-ray safety", "about X"),
    ("a post about my Xbox", "X"),
    ("a post about the x_ray badge", "x"),
    ("write 30 posts", "30 post"),
    ("post 12 of them", "2"),
    ("a post about x\u2011ray safety", "about X"),  # non-breaking hyphen
    ("a post about x\u2010ray safety", "about X"),  # Unicode hyphen
    ("don't post it today", "don"),
    ("don\u2019t post it today", "don"),
    ("donʼt post it today", "don"),
    ("don't post it today", "t post"),
    ("a post for the caféteria", "café"),
    ("a post for the cafe\u0301teria", "café"),  # text decomposed (NFD), quote composed
    ("a post for the caféteria", "cafe\u0301"),  # quote decomposed, text composed
    # the quote's edge is the in-word joiner itself (qa round 2)
    ("write a post about x\u2011ray safety", "about x\u2011"),
    ("write a post about x\u2010ray safety", "about x\u2010"),
    ("write a post about x-ray safety", "about x-"),
    ("write a post about x\u2010ray safety", "\u2010ray safety"),
    ("write a post about x\u2011ray safety", "\u2011ray safety"),
    ("write a post about x-ray safety", "-ray safety"),
    ("write a post about x-ray safety", "ray safety"),
    ("don\u02bct post it today", "don\u02bc"),
    ("don\u02bct post it today", "\u02bct post"),
    ("don\u2019t post it today", "\u2019t post"),
])
def test_a_quote_cut_out_of_a_word_fails(message, quote):
    assert not quoted_this_turn(_turn(message), quote)


@pytest.mark.parametrize("message, quote", [
    ("move it to 9:30pm tomorrow", "9:30"),
    ("schedule it at 9am", "9"),
    ("make it 5k characters", "5"),
    ("one short Threads post about the launch", "one short Threads post"),
    ("Запиши на п'ятницю, будь ласка", "на п'ятницю"),
    ("a post about X, please", "about X"),
    ("write 3-4 posts", "3"),
    ("post it on @janet_roe", "@janet_roe"),
    ("“Threads” it is", "\"Threads\""),
    ("a post about x\u2011ray safety", "x\u2011ray"),
    ("don\u2019t post it today", "don\u2019t post"),
    ("ask our users' opinion", "our users"),
    ("write a 'Threads' post", "'Threads'"),
    ("write a 'Threads' post", "Threads"),
    ("a post for the café today", "cafe\u0301"),  # quote decomposed, text composed
    ("a post for the cafe\u0301 today", "café"),  # text decomposed, quote composed
    ("ask our users\u02bc opinion", "users"),  # U+02BC is an apostrophe first, a letter to Unicode second
    ("ask our users\u02bc opinion", "our users\u02bc"),
    ("don\u02bct post it today", "don\u02bct post"),
    ("write a post about x\u2011ray safety", "about x\u2011ray"),
    ("write a post about x\u2010ray safety", "x\u2010ray safety"),
    ("write a post about x-ray safety", "about x-ray safety"),
    ("write 3-4 posts", "3-4"),
    ("write 3-4 posts", "4 posts"),
])
def test_a_quote_with_whole_word_edges_passes(message, quote):
    assert quoted_this_turn(_turn(message), quote)


def test_any_occurrence_with_whole_edges_passes():
    """The first "3" is inside "30"; the second stands alone."""
    assert quoted_this_turn(_turn("30 posts last week, 3 this week"), "3")
    assert quoted_this_turn(_turn("Threads? no — one Thread for X"), "Thread")


def test_chat_mode_spans_and_joined_messages_keep_whole_edges():
    state = _turn("at 9", "schedule post 2 on friday")
    assert quoted_this_turn(state, "friday … at 9", chat_ok=True)  # one span per message
    assert quoted_this_turn(state, "on friday at 9", chat_ok=True)  # the joined messages
    assert not quoted_this_turn(state, "frid … at 9", chat_ok=True)  # a span cut out of a word
    assert not quoted_this_turn(state, "friday … at 9", chat_ok=False)


def test_the_flagged_texts_keep_whole_edges_too():
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    state = {"_turn_message": "yes", ASKED_REQUEST_KEY: "write 30 posts about Threads"}
    assert quoted_this_turn(state, "30 posts", asked_ok=True)
    assert not quoted_this_turn(state, "3", asked_ok=True)
    assert not quoted_this_turn(state, "about Thread", asked_ok=True)
