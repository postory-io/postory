"""Read the stored account voice — its style profile — and style counters from its archive posts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from app.mcp.archive_freshness import freshness_block
from app.mcp.auth import McpCaller
from app.mcp.common import ARCHIVE_PLATFORMS, iso, read_scope_connections
from app.mcp.scopes import SCOPE_IMPORT

#: Posts sampled for the live writing-style counters.
STYLE_SAMPLE = 50
#: How far back the examples are chosen from.
EXAMPLE_DAYS = 90
#: Characters of one example's text.
EXAMPLE_CAP = 400
#: The style counters returned by this tool.
_STYLE_KEYS = (
    "avg_length",
    "emoji_per_post",
    "hashtag_per_post",
    "mention_per_post",
    "link_per_post",
    "pct_all_caps",
    "summary",
)


def _style_from(raw: Optional[dict]) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    out = {}
    for key in _STYLE_KEYS:
        value = raw.get(key)
        if isinstance(value, float):
            value = round(value, 2)
        if value not in (None, ""):
            out[key] = value
    return out or None




def _live_style(db, connection_id: UUID, platform: str = "x") -> tuple[Optional[dict], int]:
    """Counters over the newest archive posts with text (``voice_corpus``)."""
    from app.services.text_style import text_style
    from app.services.voice_corpus import voice_post_texts

    posts = voice_post_texts(db, connection_id, platform, STYLE_SAMPLE)
    if not posts:
        return None, 0
    return _style_from(text_style(posts, platform=platform)), len(posts)


def _examples(db, connection_id: UUID, count: int) -> list[dict]:
    """The best recent own posts with text, by likes+replies+reposts+quotes."""
    if count <= 0:
        return []
    from sqlalchemy import not_

    from app.models.x_import import XImportedPost
    from app.services.x_data.content import decoded_text
    from app.services.x_data.performance import engagement_of
    from app.services.x_data.placeholders import upgradable_clause

    since = datetime.now(timezone.utc) - timedelta(days=EXAMPLE_DAYS)
    eng = engagement_of(XImportedPost)
    rows = (
        db.query(XImportedPost.platform_post_id, XImportedPost.text, XImportedPost.posted_at, eng)
        .filter(
            XImportedPost.social_connection_id == connection_id,
            XImportedPost.text.isnot(None),
            XImportedPost.posted_at >= since,
            not_(upgradable_clause(XImportedPost)),
        )
        .order_by(eng.desc(), XImportedPost.posted_at.desc())
        .limit(count)
        .all()
    )
    out = []
    for post_id, text, posted_at, engagement in rows:
        text = decoded_text(text)
        item = {
            "id": post_id,
            "text": text[:EXAMPLE_CAP],
            "posted_at": iso(posted_at),
            "engagement": int(engagement),
        }
        if len(text) > EXAMPLE_CAP:
            item["text_truncated"] = True
        out.append(item)
    return out


def _writer_instructions(conn, user) -> Optional[str]:
    """The instructions in-app drafting follows, resolved by ITS helper.

    ``preference_helpers._get_writer_preferences_content`` reads a session
    state: the global ``writer_preferences`` and the connection's own after them.
    The state is built here from the same fields the chat session puts there
    (``session_connection_state``, ``sessions/chat.py``) so the two cannot drift.
    """
    from app.agents.shared.preference_helpers import _get_writer_preferences_content

    state = {
        "_social_connection_data": {"writer_instructions": conn.writer_instructions},
        "_agent_preferences": getattr(user, "agent_preferences", None),
    }
    return _get_writer_preferences_content(state) or None


def _writing_style(conn) -> Optional[dict]:
    """The style profile in-app writers follow: the user's edit while
    auto is off (``source: user``), else the built profile and its fields."""
    from app.services.voice_profile import VOICE_FIELDS, resolved_voice_text

    text = resolved_voice_text(conn)
    if not text:
        return None
    if not conn.voice_profile_auto and (conn.voice_profile_override or "").strip():
        return {"source": "user", "text": text}
    profile = conn.voice_profile or {}
    fields = {key: profile[key] for key in VOICE_FIELDS if profile.get(key)}
    for key in ("phrases", "examples"):
        if profile.get(key):
            fields[key] = profile[key]
    return {"source": "auto", "text": text, **fields}


def voice_profile(caller: McpCaller, connection_id: Optional[UUID], examples: int) -> dict:
    from app.database import SessionLocal
    from app.models.user import User
    from app.plans import FEATURE_VOICE_MATCHED
    from app.services.account_settings import get_resolved_bio
    from app.services.plan_limits.limits import has_feature
    from app.services.voice_corpus import voice_corpus_counts
    from app.services.voice_profile import voice_ready

    db = SessionLocal()
    try:
        scoped, _ids, _handles = read_scope_connections(
            db, caller, connection_id, ARCHIVE_PLATFORMS
        )
        conn = scoped[0]
        user = db.get(User, caller.user_id)
        overridden = not conn.bio_auto_enabled and conn.bio_override is not None
        corpus_posts, corpus_replies = voice_corpus_counts(db, conn)
        body: dict = {
            "voice_ready": voice_ready(db, conn, corpus_posts),
            # What the voice reads: the user's own posts and replies on this account.
            "voice_corpus": {"posts": corpus_posts, "replies": corpus_replies},
            "voice_refreshed_at": iso(conn.voice_refreshed_at),
            "bio": {
                "text": get_resolved_bio(conn),
                "source": "user" if overridden else (
                    "profile" if conn.enriched_bio else f"{conn.platform}_bio"
                ),
            },
            "writer_instructions": _writer_instructions(conn, user),
            "voice_matching": bool(
                conn.voice_matching_enabled and user is not None
                and has_feature(user, FEATURE_VOICE_MATCHED)
            ),
        }
        writing_style = _writing_style(conn)
        if writing_style:
            body["writing_style"] = writing_style
        style, sample = _live_style(db, conn.id, conn.platform)
        if style:
            body["style"] = {**style, "source": "recent_posts", "sample_size": sample}
        body["examples"] = _examples(db, conn.id, examples)
        body["freshness"] = freshness_block(
            db, conn, ("posts",), has_import_scope=SCOPE_IMPORT in caller.scopes
        )
        return body
    finally:
        db.close()


__all__ = ["voice_profile"]
