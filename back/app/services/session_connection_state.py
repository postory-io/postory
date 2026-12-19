"""The `_social_connection_data` block seeded into every chat session's state.

Both session creation and every send-message turn build this block; they used to
build it twice, inline and byte-identical, which is how ``enriched_bio`` came to
be read by the agents (``state_helpers._get_niches_topics_display``) but never
written by either route — the consultant's "Creator niches & topics" section was
permanently "not set", so idea generation had nothing personal to draw on.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.plans import FEATURE_VOICE_MATCHED
from app.services.account_settings import get_resolved_bio
from app.services.plan_limits import has_feature


def build_social_connection_state(
    db: Session, connection: SocialConnection, user: User
) -> dict[str, Any]:
    """Resolved per-account settings the agents read out of session state."""
    # Through `voice_profile`, never `post_embeddings`: that module imports litellm
    # at module level, which a fresh web worker paid on its first chat create and
    # first send (tests/test_session_state_import_boundary.py).
    from app.services.networks.registry import PROVIDERS
    from app.services.voice_profile import usable_voice_text

    # Voice matching is plan-gated: free users silently fall back to a
    # generic voice instead of erroring.
    voice_on = bool(connection.voice_matching_enabled and has_feature(user, FEATURE_VOICE_MATCHED))

    provider = PROVIDERS.get(getattr(connection, "platform", None))
    return {
        "media_item_limit": provider.media_item_limit(connection) if provider else None,
        "bio": get_resolved_bio(connection),
        # The AI-derived niches/topics summary. Read by the consultant and the
        # creation planner to ground ideas in what this creator actually posts
        # about; without it a topicless "Create" has nothing to anchor on.
        "enriched_bio": connection.enriched_bio,
        "writer_instructions": connection.writer_instructions,
        "voice_matching_enabled": voice_on,
        # The style profile the writers follow (the user's edit while
        # auto is off, else the built one), or "" — matching off, under
        # `VOICE_MIN_POSTS` posts, or no profile yet. Writers gate on emptiness.
        "voice_profile": usable_voice_text(db, connection) if voice_on else "",
        # X tier: a free X account publishes 280 characters at most, a hard limit
        # `post_limits.resolve_char_limit` applies like Threads/Bluesky. Premium
        # Basic has no badge: only `subscription_type` shows it is paid
        # (`post_limits.x_account_limit`, the X provider's advise_limit).
        "verified_type": connection.verified_type,
        "subscription_type": getattr(connection, "subscription_type", None),
        # The language the account's own posts are in, as last read, and when:
        # Studio writes a new post in it when the user names none, and re-reads it
        # when missing or stale (agents/graph/pipeline/account_language.py).
        "posting_language": connection.posting_language,
        "posting_language_at": (
            connection.posting_language_at.isoformat() if connection.posting_language_at else None
        ),
        # "user": the user set it on the Writing profile card, never re-read.
        "posting_language_source": connection.posting_language_source,
    }
