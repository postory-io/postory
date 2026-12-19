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


def text_style(posts: list[dict], *, platform: str = "threads") -> dict:
    """Per-post style counters aggregated into simple averages + flags."""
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
            "flags": [],
            "summary": "",
        }
    rows = [_per_post_style(p.get("text") or "") for p in posts]
    n = len(rows)
    avg = lambda key: sum(r[key] for r in rows) / n
    pct = lambda key: sum(1 for r in rows if r[key] > 0) / n

    # Shares rounded once, as stored: these flags and issues/style.py print one number.
    pct_all_caps = round(sum(1 for r in rows if r["all_caps"]) / n, 3)
    hashtag_per_post = avg("hashtags")
    emoji_per_post = avg("emojis")
    link_per_post = avg("links")
    avg_length = avg("length")
    pct_with_hashtag = round(pct("hashtags"), 3)
    pct_with_link = round(pct("links"), 3)

    flags: list[str] = []
    platform_label = {"x": "X", "threads": "Threads", "bluesky": "Bluesky", "linkedin": "LinkedIn"}.get(
        platform, "this platform"
    )
    # Only flag overuse, never "too few".
    if hashtag_per_post >= 2 or pct_with_hashtag >= 0.4:
        flags.append(
            f"Hashtag overuse ({hashtag_per_post:.1f}/post, {int(round(pct_with_hashtag * 100))}% of posts). "
            f"Multiple hashtags make posts harder to read on {platform_label} — use at most one."
        )
    # Emojis: >2-3 per post reads AI-generated.
    if emoji_per_post >= 2.5:
        flags.append(
            f"Emoji overload ({emoji_per_post:.1f}/post). Posts with this many emojis read as AI-written. "
            "Cut to 0-1 per post."
        )
    # Links can make a feed feel promotional; do not make an unverified
    # platform-distribution claim.
    if pct_with_link >= 0.3:
        flags.append(
            f"Links in {int(round(pct_with_link * 100))}% of posts. Lead with useful context so the "
            "feed does not read like a stream of outbound promotions."
        )
    if pct_all_caps >= 0.15:
        flags.append("Frequent ALL-CAPS posts — reads like shouting / low-effort.")
    if avg_length >= 400:
        flags.append(
            f"Long-form default (~{int(avg_length)} chars avg). Test shorter posts (100-250 chars) to check reach lift."
        )
    if avg_length <= 60 and n >= 10:
        flags.append(
            f"Very short posts (~{int(avg_length)} chars avg) — may feel thin without a strong hook."
        )

    # One-line summary: tell the user the overall read at a glance.
    if not flags:
        summary = "No overuse of emojis, hashtags or links in these posts, and length is reasonable."
    else:
        issues = []
        if emoji_per_post >= 2.5:
            issues.append("emoji overload")
        if hashtag_per_post >= 2 or pct_with_hashtag >= 0.4:
            issues.append("hashtag overuse")
        if pct_with_link >= 0.3:
            issues.append("too many link posts")
        if pct_all_caps >= 0.15:
            issues.append("all-caps posts")
        if avg_length >= 400:
            issues.append("long-form default")
        elif avg_length <= 60 and n >= 10:
            issues.append("very short posts")
        if issues:
            joined = ", ".join(issues[:-1]) + (f" and {issues[-1]}" if len(issues) > 1 else issues[0])
            summary = f"Some patterns stand out in these posts: {joined}. See the notes below."
        else:
            summary = "These posts are mostly clean — see the notes below for small tune-ups."

    return {
        "avg_length": round(avg_length, 1),
        "emoji_per_post": round(emoji_per_post, 2),
        "hashtag_per_post": round(hashtag_per_post, 2),
        "mention_per_post": round(avg("mentions"), 2),
        "link_per_post": round(link_per_post, 2),
        "pct_with_emoji": round(pct("emojis"), 3),
        "pct_with_hashtag": pct_with_hashtag,
        "pct_with_mention": round(pct("mentions"), 3),
        "pct_with_link": pct_with_link,
        "pct_all_caps": pct_all_caps,
        "flags": flags,
        "summary": summary,
    }
