"""The one post-length counter: X weighted (twitter-text v3), Threads, Bluesky, LinkedIn."""

import pytest

from app.services.post_length import (
    account_limit,
    grapheme_length,
    post_length,
    publish_limit,
    utf16_length,
    x_links,
    x_weighted_length,
)


@pytest.mark.parametrize(
    "text, expected",
    [
        # twitter-text's own example: 13 + 3 CJK x2 + space + emoji 2 + space + URL 23.
        ("english text 日本語 😷 https://example.com", 46),
        ("Привіт, світе!", 14),  # Cyrillic weighs 1
        ("a…b•c→d—e", 12),  # '…' '•' '→' weigh 2; the em dash is in X's light range
        ("👨‍👩‍👧 🇺🇦 1️⃣", 8),  # a ZWJ family, a flag and a keycap are one emoji each
        ("http://twitter.com/これは日本語です。example.com中国語", 70),
        ("e.g. i.e. U.S. version 1.2.3", 28),  # no link: no TLD
        ("me@x.com", 8),  # an email's domain is not a link
    ],
)
def test_x_weighted_length(text, expected):
    assert x_weighted_length(text) == expected


def test_x_links_with_and_without_protocol():
    assert x_links("postory.io and file.py, not test.mp4") == ["postory.io", "file.py"]
    long_url = "https://postory.io/blog/x-growth-test?utm_source=a&utm_medium=b"
    assert x_weighted_length(f"Read: {long_url}") == 6 + 23
    # Trailing punctuation stays outside the link; a balanced paren stays in.
    assert x_links("see www.google.com/search?q=1.") == ["www.google.com/search?q=1"]
    assert x_links("https://en.wikipedia.org/wiki/Foo_(bar)).") == [
        "https://en.wikipedia.org/wiki/Foo_(bar)"
    ]


def test_threads_counts_characters_and_bluesky_graphemes():
    text = "👨‍👩‍👧 hi"
    assert post_length("threads", text) == len(text)
    assert post_length("bluesky", text) == grapheme_length(text) == 4


#: The cases measured in LinkedIn's own composer 11-21; the same in postLength.test.ts.
MATH_BOLD_A = "\U0001D400"  # 𝐀


@pytest.mark.parametrize(
    "text, expected",
    [
        ("a" * 3001, 3001),  # "1 character over"
        ("a" * 2990 + MATH_BOLD_A * 10, 3010),  # "10 over": a styled letter is 2
        ("\U0001F44D", 2),  # 👍
        ("\U0001F468\u200d\U0001F469\u200d\U0001F467", 8),  # 3-person family ZWJ emoji
        ("a\nb", 3),  # a line break is 1
        ("ab\ud83d", 3),  # an unpaired surrogate is 1 unit, as JS string.length
    ],
)
def test_linkedin_counts_utf16_units(text, expected):
    assert post_length("linkedin", text) == utf16_length(text) == expected


def test_linkedin_over_limit_by_utf16_but_not_code_points():
    text = "a" * 2990 + MATH_BOLD_A * 10
    assert len(text) == 3000  # code points: would pass
    assert post_length("linkedin", text) - account_limit("linkedin") == 10


def test_account_limits():
    assert account_limit("x", None) == 280
    assert account_limit("x", "blue") == 25000
    assert account_limit("x", "none", "Basic") == 25000  # Premium Basic: no checkmark
    assert account_limit("x", "none", None) == 280
    assert account_limit("threads") == 500
    assert account_limit("bluesky") == 300
    # Each platform's own limit, never X's free 280.
    assert account_limit("linkedin") == 3000
    assert account_limit("instagram") == 2200
    assert account_limit("facebook") == 63206
    assert account_limit(None) == 280


def test_publish_limit_refuses_past_280_only_for_a_known_free_x_account():
    """An unread subscription may be Premium Basic, which X lets
    post long text (a verified_type "none" account published 355)."""
    assert publish_limit("x", "none", "None") == 280
    assert publish_limit("x", None, "none") == 280
    assert publish_limit("x", "none", None) == 25000
    assert publish_limit("x", "none", "Basic") == 25000
    assert publish_limit("x", "blue", "None") == 25000
    assert publish_limit("threads", None, "None") == 500
    assert publish_limit("bluesky") == 300
    assert publish_limit("instagram", None, "None") == 2200
    assert publish_limit("facebook") == 63206
    assert publish_limit("linkedin") == 3000
