"""Deterministic writing-style counters shared by voice profiles and post checks."""

import re

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F6FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F1FF"
    "]",
    flags=re.UNICODE,
)
# Skin-tone modifiers fall inside the main emoji range above, so _EMOJI_RE
# matches them on their own. They attach to a preceding base emoji, so we
# subtract them (and ZWJ joiners) to count visual glyphs, not codepoints.
_SKIN_TONE_RE = re.compile("[\U0001F3FB-\U0001F3FF]")
_HASHTAG_RE = re.compile(r"(?<!\w)#[\w\-]+", re.UNICODE)
_MENTION_RE = re.compile(r"(?<!\w)@[\w\.]+", re.UNICODE)
_LINK_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def _count_emoji(text: str) -> int:
    """Count emoji as visual glyphs, not raw codepoints: a ZWJ-joined
    sequence (👨‍👩‍👧) is one glyph, and skin-tone modifiers attach to a base."""
    count = len(_EMOJI_RE.findall(text))
    count -= text.count("\u200d")  # ZWJ joins N emoji into one glyph
    count -= len(_SKIN_TONE_RE.findall(text))  # modifiers attach to a base
    return max(count, 0)


def _caps_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 6:
        return 0.0
    upper = sum(1 for c in letters if c.isupper())
    return upper / len(letters)


def _per_post_style(text: str) -> dict:
    return {
        "length": len(text),
        "emojis": _count_emoji(text),
        "hashtags": len(_HASHTAG_RE.findall(text)),
        "mentions": len(_MENTION_RE.findall(text)),
        "links": len(_LINK_RE.findall(text)),
        "caps_ratio": _caps_ratio(text),
        "all_caps": _caps_ratio(text) >= 0.6 and len(text) >= 20,
    }


def text_style(posts: list[dict]) -> dict:
    """Per-post style counters averaged over ``posts``, and one line that says them in words.

    The line only describes: an AI app writes in the user's style from it, so it carries no advice and
    points at nothing the answer does not hold.
    """
    if not posts:
        return {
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
    rows = [_per_post_style(p.get("text") or "") for p in posts]
    n = len(rows)
    avg = lambda key: sum(r[key] for r in rows) / n
    pct = lambda key: round(sum(1 for r in rows if r[key] > 0) / n, 3)

    pct_all_caps = round(sum(1 for r in rows if r["all_caps"]) / n, 3)
    shares = {key: pct(key) for key in ("emojis", "hashtags", "mentions", "links")}
    said = {key: f"{round(share * 100)}%" for key, share in shares.items()}
    summary = (
        f"About {round(avg('length'))} characters a post on average. Emoji in {said['emojis']} of the posts, "
        f"hashtags in {said['hashtags']}, links in {said['links']}, mentions in {said['mentions']}."
    )
    if pct_all_caps:
        summary += f" {round(pct_all_caps * 100)}% are written in capitals."

    return {
        "avg_length": round(avg("length"), 1),
        "emoji_per_post": round(avg("emojis"), 2),
        "hashtag_per_post": round(avg("hashtags"), 2),
        "mention_per_post": round(avg("mentions"), 2),
        "link_per_post": round(avg("links"), 2),
        "pct_with_emoji": shares["emojis"],
        "pct_with_hashtag": shares["hashtags"],
        "pct_with_mention": shares["mentions"],
        "pct_with_link": shares["links"],
        "pct_all_caps": pct_all_caps,
        "summary": summary,
    }
