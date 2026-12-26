"""``common.cap_text``: a field over its cap is cut on a sentence or a word and marked:
`` …`` after a sentence end, ``…`` after a word.

Long text fields were cut by ``text[:N]``,
mid-word and unmarked ("…Community reports also "). Punctuation only.
"""

from __future__ import annotations

import pytest

from app.mcp.common import ELLIPSIS, SENTENCE_ELLIPSIS, cap_text


@pytest.mark.parametrize("value", [None, 12, ["a"], {"a": 1}])
def test_a_non_string_is_none(value):
    assert cap_text(value, 50) is None


@pytest.mark.parametrize("text", ["", "Short.", "x" * 50])
def test_within_the_limit_is_unchanged(text):
    assert cap_text(text, 50) == text


def test_over_the_limit_cuts_after_the_last_sentence_end():
    text = "First sentence is here. Second one ends too! And the third runs on past it"
    assert cap_text(text, 60) == "First sentence is here. Second one ends too! …"


def test_a_sentence_end_cut_is_marked_with_a_space_never_glued():
    text = "Your reach dropped two weeks ago. Then it recovered a little and stayed"
    assert cap_text(text, 45) == "Your reach dropped two weeks ago. …"


def test_a_sentence_end_whose_mark_would_overflow_falls_back_to_an_earlier_cut():
    # The space after "rose." sits at index limit-1: "rose. …" would be limit+1.
    text = "Reach dropped a week ago. Then it rose. More text follows here"
    limit = text.index(" More") + 1
    assert cap_text(text, limit) == "Reach dropped a week ago. …"


def test_a_sentence_end_in_the_first_half_falls_back_to_a_word():
    text = "Short. Then a long run of words with no stop that goes on and on"
    shown = cap_text(text, 40)
    assert shown == "Short. Then a long run of words with no" + ELLIPSIS


def test_no_sentence_end_cuts_on_the_last_whitespace():
    text = "one two three four five six seven eight nine ten"
    assert cap_text(text, 20) == "one two three four" + ELLIPSIS


def test_a_full_stop_without_a_following_space_is_no_sentence_end():
    text = "Visit postory.io for the details and then come back to this page later"
    shown = cap_text(text, 30)
    assert shown == "Visit postory.io for the" + ELLIPSIS


def test_one_unbroken_token_is_cut_hard_and_marked():
    assert cap_text("x" * 100, 10) == "x" * 9 + ELLIPSIS


@pytest.mark.parametrize(
    "text",
    [
        "Ramp back up slowly. Community reports also say a week of quiet helps. " * 30,
        "word " * 400,
        "a" * 2000,
        "End? Yes! Then more.\nNew line follows here and continues " * 40,
    ],
)
def test_a_cut_stays_within_the_limit_ends_marked_and_on_a_boundary(text):
    for limit in (10, 41, 60, 299, 300, 1200):
        shown = cap_text(text, limit)
        assert len(shown) <= limit
        assert shown.endswith(ELLIPSIS)
        mark = SENTENCE_ELLIPSIS if shown.endswith(SENTENCE_ELLIPSIS) else ELLIPSIS
        kept = shown[: -len(mark)]
        assert text.startswith(kept) and kept == kept.rstrip()
        # A cut after a sentence end is spaced from it; a word cut is not.
        assert (mark == SENTENCE_ELLIPSIS) == kept.endswith((".", "!", "?"))
        rest = text[len(kept):]
        # On a boundary: what follows the kept text starts with whitespace — unless the
        # text had no whitespace to cut on at all.
        assert rest[:1].isspace() or not any(c.isspace() for c in text[:limit])
