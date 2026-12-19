"""Writing-style counters shared by voice profiles and post checks."""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.text_style import (
    _caps_ratio,
    _count_emoji,
    _per_post_style,
    text_style,
)
from tests.support.time import NOW, freeze


def _post(pid: str = "p1", **kw) -> dict:
    return {"id": pid, "text": "", "post_type": "text", **kw}


def _texts(*bodies: str) -> list[dict]:
    return [_post(f"p{i}", text=b) for i, b in enumerate(bodies)]


# ---------------------------------------------------------------------------
# Emoji / caps counting
# ---------------------------------------------------------------------------


def test_count_emoji_treats_a_zwj_sequence_as_one_glyph():
    """A ZWJ family is 3 codepoints the regex all match. Counting codepoints turns a
    single emoji into "3 emojis" and can push a normal post over the 2.5 AI-writing
    threshold that drives the "emoji overload" advice."""
    family = "\U0001F468\u200d\U0001F469\u200d\U0001F467"
    assert _count_emoji(family) == 1


def test_count_emoji_treats_a_skin_tone_modifier_as_part_of_its_base():
    """Skin-tone modifiers sit inside the main emoji range, so they self-match. Left
    uncorrected, every user who types a toned emoji is counted twice."""
    assert _count_emoji("\U0001F44D\U0001F3FD") == 1


def test_count_emoji_ignores_accents_symbols_and_punctuation():
    """The ranges deliberately stop short of Latin-1 and general punctuation; pulling
    ™ or … in would flag ordinary copywriting as emoji spam."""
    assert _count_emoji("héllo") == 0
    assert _count_emoji("™") == 0
    assert _count_emoji("…") == 0


def test_caps_ratio_ignores_posts_with_too_few_letters():
    """"HI!" is not shouting. Without the 6-letter floor, short acronym posts drag
    `pct_all_caps` over 0.15 and the report accuses the user of shouting."""
    assert _caps_ratio("HI!") == 0.0


def test_all_caps_needs_both_a_high_ratio_and_real_length():
    """The 20-char length gate is the second half of the shouting test; a short
    all-caps line is a header, not a low-effort post."""
    assert _per_post_style("THIS IS ALL CAPS SHOUTING")["all_caps"] is True
    assert _per_post_style("THIS IS ALL CAPS SH")["all_caps"] is False


def test_hashtag_count_requires_a_standalone_hash():
    """The negative lookbehind is what stops "issue#3" and URL fragments counting as
    hashtags — the difference between "hashtag overuse" advice and silence."""
    assert _per_post_style("a#tag #tag")["hashtags"] == 1


# ---------------------------------------------------------------------------
# text_style aggregation
# ---------------------------------------------------------------------------


def test_text_style_returns_the_full_zero_shape_for_an_empty_feed():
    """This dict is validated as part of `ProfileAuditResultPayload`; a missing key
    degrades a completed, paid run to `result: null` in the API response."""
    assert text_style([]) == {
        "avg_length": 0.0,
        "emoji_per_post": 0.0,
        "hashtag_per_post": 0.0,
        "mention_per_post": 0.0,
        "link_per_post": 0.0,
        "pct_with_emoji": 0.0,
        "pct_with_hashtag": 0.0,
        "pct_with_mention": 0.0,
        "pct_with_link": 0.0,
        "pct_all_caps": 0.0,
        "flags": [],
        "summary": "",
    }


def test_text_style_summary_names_a_single_issue_without_a_conjunction():
    """The join is hand-rolled: with one issue the "a and b" branch must not fire,
    or the user reads "Some patterns stand out in these posts:  and all-caps posts"."""
    out = text_style(_texts(*["THIS IS A SHOUTED POST ABOUT THINGS"] * 5))
    assert len(out["flags"]) == 1
    assert "stand out in these posts: all-caps posts." in out["summary"]


def test_text_style_summary_joins_five_issues_with_commas_and_a_final_and():
    """Five simultaneous flags is the worst-case join; the ordering is what the user
    reads as a priority list."""
    body = (
        "BUILDING IN PUBLIC EVERY SINGLE DAY AND SHIPPING FAST. " * 8
        + "#GROWTH #BUILD HTTPS://EXAMPLE.COM/POST \U0001F680\U0001F389\U0001F525"
    )
    out = text_style(_texts(*[body] * 5))
    assert len(out["flags"]) == 5
    assert (
        "stand out in these posts: emoji overload, hashtag overuse, too many link posts, "
        "all-caps posts and long-form default." in out["summary"]
    )


def test_very_short_flag_needs_ten_posts():
    """Averaging length over <10 posts is noise; flagging "thin posts" at n=9 would
    scold every account that just connected."""
    nine = text_style(_texts(*["n" * 50] * 9))
    assert nine["flags"] == []
    ten = text_style(_texts(*["n" * 50] * 10))
    assert len(ten["flags"]) == 1
    assert "Very short posts" in ten["flags"][0]


# ---------------------------------------------------------------------------
# Batching
# ---------------------------------------------------------------------------
