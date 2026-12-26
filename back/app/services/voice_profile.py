"""The voice as a text style profile: its shape, its text and which one counts.

No model client and no vectors here, so the request paths (account settings,
chat session state, MCP) import it freely. The model call that writes the
profile lives in ``connectors/analysis.py`` (one call with the bio); this module
turns its answer plus the deterministic counters of ``text_style`` into the
stored ``voice_profile`` and renders the text the writer and the account page
read.
"""

from __future__ import annotations

import html
from typing import Any, Optional

from app.services.text_style import text_style

#: The model's fields, in the order the text shows them.
VOICE_FIELDS = ("tone", "punctuation", "casing", "length", "emoji", "hashtags")
#: Example posts kept in the profile, and the characters of each.
MAX_EXAMPLES = 3
EXAMPLE_CHARS = 280
MAX_PHRASES = 8
#: The counters kept from ``text_style`` (its flags and summary are advice, not style).
_COUNTER_KEYS = (
    "avg_length",
    "emoji_per_post",
    "hashtag_per_post",
    "mention_per_post",
    "link_per_post",
    "pct_with_emoji",
    "pct_with_hashtag",
    "pct_all_caps",
)
_LABELS = {
    "tone": "Tone",
    "punctuation": "Punctuation",
    "casing": "Casing",
    "length": "Length",
    "emoji": "Emoji",
    "hashtags": "Hashtags",
}


def _clean(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def build_voice_profile(voice: Optional[dict], posts: list[dict], platform: Optional[str]) -> Optional[dict]:
    """The stored profile: the model's description plus the counters over the same posts.

    None when the model returned no usable description, so a broken answer never
    replaces a working profile.
    """
    if not isinstance(voice, dict):
        return None
    profile: dict[str, Any] = {key: _clean(voice.get(key)) for key in VOICE_FIELDS}
    if not any(profile.values()):
        return None
    profile["phrases"] = [p for p in (_clean(x) for x in voice.get("phrases") or []) if p][:MAX_PHRASES]
    profile["examples"] = [
        e[:EXAMPLE_CHARS] for e in (_clean(x) for x in voice.get("examples") or []) if e
    ][:MAX_EXAMPLES]
    counters = text_style(posts, platform=platform or "threads")
    profile["counters"] = {key: counters[key] for key in _COUNTER_KEYS}
    profile["sample_size"] = len(posts)
    return profile


def _pct(value: Any) -> str:
    return f"{round(float(value or 0) * 100)}%"


def render_voice_profile(profile: Optional[dict]) -> str:
    """The profile as the text the writer reads and the account page shows; "" when none."""
    if not isinstance(profile, dict):
        return ""
    lines = [f"{_LABELS[key]}: {profile[key]}" for key in VOICE_FIELDS if _clean(profile.get(key))]
    counters = profile.get("counters")
    if isinstance(counters, dict) and profile.get("sample_size"):
        lines.append(
            f"Measured over {profile['sample_size']} posts: about {round(float(counters.get('avg_length') or 0))} "
            f"characters per post, emoji in {_pct(counters.get('pct_with_emoji'))} of posts, "
            f"hashtags in {_pct(counters.get('pct_with_hashtag'))}, "
            f"ALL CAPS in {_pct(counters.get('pct_all_caps'))}."
        )
    # X's posts are stored as its API sends them (``&amp;``, ``&gt;``): decoded on the way out, so
    # a profile already stored reads right too.
    phrases = [html.unescape(p) for p in profile.get("phrases") or [] if _clean(p)]
    if phrases:
        lines.append("Typical phrases: " + "; ".join(f"“{p}”" for p in phrases))
    examples = [html.unescape(e) for e in profile.get("examples") or [] if _clean(e)]
    if examples:
        lines.append("Example posts (style only):")
        # A post's own line breaks stay (they are style); indented, so each post reads as one item.
        lines.extend("- " + e.strip().replace("\n", "\n  ") for e in examples)
    return "\n".join(lines)


def user_voice_text(conn) -> str:
    """The user's own writing profile (their edit, auto off), or ""."""
    if not conn.voice_profile_auto and _clean(conn.voice_profile_override):
        return conn.voice_profile_override.strip()
    return ""


def resolved_voice_text(conn) -> str:
    """The voice text that counts: the user's edit while auto is off, else the built one."""
    return user_voice_text(conn) or render_voice_profile(conn.voice_profile)


def voice_ready(db, conn, posts: Optional[int] = None) -> bool:
    """Whether the account has a writing profile a writer may follow: the user's own
    edit always (a network Postory reads no posts from, e.g. LinkedIn, has only that),
    the built one at ``VOICE_MIN_POSTS`` archive posts. ``posts``:
    the corpus count when the caller already has it. The one gate behind the account
    page's switch, the writers, the chat's settings changes and MCP."""
    if user_voice_text(conn):
        return True
    from app.services.x_data.voice import VOICE_MIN_POSTS

    if posts is None:
        from app.services.voice_corpus import voice_corpus_counts

        posts = voice_corpus_counts(db, conn)[0]
    return posts >= VOICE_MIN_POSTS


def usable_voice_text(db, conn) -> str:
    """The voice text a writer follows, or "": matching off, no profile, or a built
    profile under ``VOICE_MIN_POSTS`` archive posts (:func:`voice_ready`)."""
    if not conn.voice_matching_enabled or not voice_ready(db, conn):
        return ""
    return resolved_voice_text(conn)


__all__ = [
    "build_voice_profile",
    "render_voice_profile",
    "resolved_voice_text",
    "usable_voice_text",
    "user_voice_text",
    "voice_ready",
]
