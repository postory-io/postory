"""``strip_reply_mention``: the @handle X already prepends to a reply, dropped once.

X adds ``@<author of the answered post>`` to every reply sent with
``in_reply_to_tweet_id``. A draft that starts with it went out as
"@author @author ...". The rule is pure; its two callers are
``mcp/reply_target_ops.py`` (save) and ``tasks/publisher/options.py`` (send).
"""

from __future__ import annotations

import pytest

from app.services.publish.reply_text import strip_reply_mention


@pytest.mark.parametrize(
    ("text", "author", "expected"),
    [
        # The plain case.
        ("@maker_dev Thanks! The scheduler does it", "maker_dev", "Thanks! The scheduler does it"),
        # Case-insensitive on the handle, both ways.
        ("@Maker_Dev thanks", "maker_dev", "thanks"),
        ("@maker_dev thanks", "MAKER_DEV", "thanks"),
        # A run of repeats goes in one pass, with the whitespace after it.
        ("@a @a  hi", "a", "hi"),
        ("@a\n@A\thi there", "a", "hi there"),
        # A snapshot stored with its "@" still names the same handle.
        ("@fan hi", "@fan", "hi"),
        # Blanks before the mention are still "leading".
        ("  @fan hi", "fan", "hi"),
    ],
)
def test_the_leading_run_of_the_authors_handle_is_dropped(text, author, expected):
    assert strip_reply_mention(text, author) == expected


@pytest.mark.parametrize(
    ("text", "author"),
    [
        # Someone else first: the writer chose that order; leave all of it.
        ("@other @fan hi", "fan"),
        # A longer handle that merely starts with the author's is not a mention of it.
        ("@maker_devs hi", "maker_dev"),
        # Not followed by whitespace: outside the rule, kept narrow on purpose.
        ("@fan, hi", "fan"),
        # A bare mention (or only mentions): stripping would leave nothing.
        ("@fan", "fan"),
        ("@fan @fan  ", "fan"),
        # Mid-text is the writer's own mention.
        ("hi @fan and thanks", "fan"),
        # No author: nothing to compare against.
        ("@fan hi", None),
        ("@fan hi", ""),
        ("@fan hi", "@"),
        # Nothing to strip.
        ("", "fan"),
        ("thanks!", "fan"),
    ],
)
def test_everything_else_is_returned_byte_identical(text, author):
    assert strip_reply_mention(text, author) == text


def test_a_regex_character_in_the_handle_is_taken_literally():
    """X handles are ``[A-Za-z0-9_]``, but the snapshot is data: never a pattern."""
    assert strip_reply_mention("@a.b hi", "a.b") == "hi"
    assert strip_reply_mention("@axb hi", "a.b") == "@axb hi"
