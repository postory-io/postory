"""What we know about the creator, for the branches that must not guess.

The creation planner used to receive the user's message and nothing else. When
that message carried no topic — the empty composer sends the literal string
"Create", and a bare handle or a one-word line reads the same way — the planner
invented one, and users with a connected account and a hundred indexed posts got
generic productivity slop about Slack and calendars. This module supplies the
material the planner needed: the creator's bio, their AI-derived niches, and a
sample of what they actually post.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

# A handle on its own ("@oceanvibes", "jane_roe_photo", "studio_roe"). These arrive
# constantly and mean "look at this account", never "write posts about it".
HANDLE_RE = re.compile(r"^@?[A-Za-z0-9._]{3,30}(@threads\.net)?$")


def looks_like_bare_handle(message: str) -> bool:
    """True when the whole message is one social handle and nothing else.

    Only unambiguous shapes count: an ``@`` prefix, a ``threads.net`` suffix, or
    a lone word carrying a separator or a digit. A plain word never does, however
    long — length was the previous test and it swept up every one-word TOPIC of
    ten characters or more ("photography", "cybersecurity", "productivity"),
    sending them to the account-check branch instead of writing the post.

    Under-detecting is the safe direction: a genuine bare handle the shape test
    misses still reaches ACCOUNT_CHECK through the router's own classification,
    whereas a topic caught here never becomes a post at all.
    """
    msg = (message or "").strip()
    if not msg or " " in msg or "\n" in msg or msg.startswith("http"):
        return False
    if not HANDLE_RE.match(msg):
        return False
    if msg.startswith("@") or msg.lower().endswith("@threads.net"):
        return True
    # A separator is the only remaining shape that a plain word does not have.
    # A digit is not one: "web3" and "crypto2026" are topics people type.
    return any(c in msg for c in "_.")


def recent_post_samples(state: Any, limit: int = 5) -> list[str]:
    """The creator's most recent indexed posts, newest first.

    Reads the local corpus rather than the platform API: no network, no rate
    limit, and it is the same corpus voice matching already trains on. Which
    local corpus is `voice_corpus.archive_voice`'s call: the account-data
    archive (`x_imported_posts`) for X, Threads and Bluesky; a network with none
    (LinkedIn) has no samples.

    Returns [] whenever anything is missing — this is enrichment, never a gate.
    """
    connection_id = state.get("social_connection_id")
    if not connection_id:
        return []
    try:
        from sqlalchemy import text

        from app.database import SessionLocal

        db = SessionLocal()
        try:
            # The platform is read here rather than off `state`: this helper is
            # called from several graph nodes and the state key is not
            # guaranteed to be populated in all of them, and picking the wrong
            # store fails silently as "this creator has no posts".
            platform = db.execute(
                text("SELECT platform FROM social_connections WHERE id = CAST(:sc AS uuid)"),
                {"sc": str(connection_id)},
            ).scalar()
            from app.services.voice_corpus import archive_voice

            if not archive_voice(db, connection_id, platform):
                return []
            rows = db.execute(
                text(
                    "SELECT text FROM x_imported_posts "
                    "WHERE social_connection_id = CAST(:sc AS uuid) AND text IS NOT NULL "
                    "ORDER BY posted_at DESC NULLS LAST, created_at DESC LIMIT :lim"
                ),
                {"sc": str(connection_id), "lim": int(limit)},
            ).fetchall()
        finally:
            db.close()
    except Exception:
        logger.warning("[PROFILE] recent post sample lookup failed", exc_info=True)
        return []
    return [r[0].strip() for r in rows if r and r[0] and r[0].strip()]


def _sc_field(state: Any, field: str) -> Optional[str]:
    data = state.get("_social_connection_data")
    if isinstance(data, dict):
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def build_creator_profile(state: Any, with_samples: bool = False) -> str:
    """Compact profile block for a planner payload. '' when nothing is known."""
    lines: list[str] = []
    bio = _sc_field(state, "bio")
    niches = _sc_field(state, "enriched_bio")
    handle = state.get("social_connection_username")
    platform = state.get("social_connection_platform")
    if handle:
        lines.append(f"Account: @{handle}" + (f" on {platform}" if platform else ""))
    if bio:
        lines.append(f"Bio: {bio}")
    if niches and niches != bio:
        lines.append(f"Niches & topics: {niches}")
    if with_samples:
        samples = recent_post_samples(state)
        if samples:
            lines.append("Their recent posts (what they actually write about):")
            lines.extend(f"- {s[:280]}" for s in samples)
    return "\n".join(lines)

