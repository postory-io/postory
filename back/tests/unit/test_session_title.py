"""A chat's rail title stops at a word, never inside one ."""

import pytest

from app.services.sessions.naming import SESSION_NAME_MAX, session_title


@pytest.mark.parametrize(
    "message,title",
    [
        ("my X account got banned yesterday, what do I do now?", "my X account got banned yesterday, what…"),
        ("Why was I suspended?", "Why was I suspended?"),
        ("line one\n\nline   two", "line one line two"),
        ("a" * 60, "a" * 39 + "…"),
    ],
)
def test_the_title_is_cut_at_a_word_and_marked_as_cut(message, title):
    assert session_title(message) == title


def test_the_limit_holds_with_the_ellipsis_included():
    assert len(session_title("word " * 30)) <= SESSION_NAME_MAX
