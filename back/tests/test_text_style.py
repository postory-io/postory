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
    single emoji into "3 emojis", and an AI app writes the user three."""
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
    """"HI!" is not shouting. Without the 6-letter floor, short acronym posts raise
    `pct_all_caps` and the profile says the user shouts."""
    assert _caps_ratio("HI!") == 0.0


def test_all_caps_needs_both_a_high_ratio_and_real_length():
    """The 20-char length gate is the second half of the shouting test; a short
    all-caps line is a header, not a low-effort post."""
    assert _per_post_style("THIS IS ALL CAPS SHOUTING")["all_caps"] is True
    assert _per_post_style("THIS IS ALL CAPS SH")["all_caps"] is False


def test_hashtag_count_requires_a_standalone_hash():
    """The negative lookbehind is what stops "issue#3" and URL fragments counting as
    hashtags the user never wrote."""
    assert _per_post_style("a#tag #tag")["hashtags"] == 1


# ---------------------------------------------------------------------------
# text_style aggregation
# ---------------------------------------------------------------------------


def test_text_style_returns_the_full_zero_shape_for_an_empty_feed():
    """The stored voice profile reads its counters by key: a missing one breaks the build."""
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
        "summary": "",
    }


def test_text_style_summary_says_the_counts_and_no_more():
    """An AI app reads this line as the user's style. It once said "hashtag overuse. See the notes below."
    of posts with half a hashtag each, in an answer with no notes."""
    out = text_style(_texts("Ship it \U0001F680 #build", "Ship it again, a little better", "One more small step", "Done for today"))
    assert out["hashtag_per_post"] == 0.25
    assert out["summary"] == (
        "About 20 characters a post on average. Emoji in 25% of the posts, hashtags in 25%, links in 0%, "
        "mentions in 0%."
    )
    assert "flags" not in out


def test_text_style_summary_names_capitals_only_when_there_are_some():
    out = text_style(_texts(*["THIS IS A SHOUTED POST ABOUT THINGS"] * 5))
    assert out["summary"].endswith("mentions in 0%. 100% are written in capitals.")


# ---------------------------------------------------------------------------
# Batching
# ---------------------------------------------------------------------------
