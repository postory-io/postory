"""The attention strip's style reminder: "@handle's writing profile was updated 30+ days ago"
(account-data).

Nothing rebuilds a style profile on a timer; the user does,, on the
account's AI-profile tab. This names each account whose profile the writer still
follows ("Fit drafts to this channel's past posts" on, enough posts) and that was last built over
``STALE_STYLE_DAYS`` ago. The switch off, never built, or an account with a bigger
problem (reconnect, paused by the plan) shows no row.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.schemas.home import HomeAttentionAccount, HomeStaleStyle
from app.services.x_data.classify import ARCHIVE_PLATFORMS

#: How old a style profile is before Home suggests refreshing it.
STALE_STYLE_DAYS = 30


def stale_styles_section(
    db: Session,
    connections: list[SocialConnection],
    scope: Optional[SocialConnection],
    accounts: list[HomeAttentionAccount],
    *,
    now: Optional[datetime] = None,
) -> list[HomeStaleStyle]:
    """Per account in scope, a style profile the writer follows that is over 30 days old."""
    from app.services.voice_corpus import voice_corpus_counts
    from app.services.x_data.voice import VOICE_MIN_POSTS

    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=STALE_STYLE_DAYS)
    blocked = {a.connection_id for a in accounts if a.needs_reconnect or a.suspended}
    rows: list[HomeStaleStyle] = []
    for c in connections:
        if scope is not None and c.id != scope.id:
            continue
        if (
            c.platform not in ARCHIVE_PLATFORMS
            or not c.voice_matching_enabled
            or c.voice_refreshed_at is None
            or c.voice_refreshed_at >= cutoff
            or c.id in blocked
        ):
            continue
        # The toggle's own gate (the AI-profile tab shows it off below it), and the
        # refresh refuses under it: never suggest a refresh that would be refused.
        if voice_corpus_counts(db, c)[0] < VOICE_MIN_POSTS:
            continue
        rows.append(HomeStaleStyle(
            connection_id=c.id, handle=c.platform_username, platform=c.platform,
            refreshed_at=c.voice_refreshed_at,
        ))
    return sorted(rows, key=lambda r: r.refreshed_at)
