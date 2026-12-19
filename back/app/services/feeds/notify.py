"""The feed notifications: a new draft, and a pause (no credits, or failing).

All through ``notifications.upsert`` (the bell, and Telegram from there), each
with ``data.i18n`` so the bell words it in the reader's locale
(``front/src/components/notifications/notificationCopy.ts``: ``feed_draft``,
``feed_paused``) and a same-origin ``data.cta``. A pause is announced once per
episode: its dedup key carries the moment it began.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.models.feed import FeedEntry, FeedSource
from app.services import notifications
from app.services.turn_credits import BUY_CREDITS_PATH
from app.utils.posts_list_url import posts_list_post_path

logger = logging.getLogger(__name__)

TYPE_DRAFT = "feed_draft"
TYPE_PAUSED = "feed_paused"
FEEDS_PATH = "/settings/feeds"


def _feed_name(source: FeedSource) -> str:
    return (source.title or source.url or "")[:120]


def feed_draft(
    db: Session,
    source: FeedSource,
    entry: FeedEntry,
    post_id,
    *,
    placed: str,
    at: Optional[datetime] = None,
) -> None:
    """A feed item became a draft. ``placed``: ``draft`` | ``slot`` (a draft at a
    slot) | ``scheduled`` (auto-publish queued it at ``at``)."""
    feed = _feed_name(source)
    item = (entry.title or entry.url or "")[:200]
    try:
        notifications.upsert(
            db,
            source.user_id,
            type=TYPE_DRAFT,
            dedup_key=f"entry:{entry.id}",
            title=f"New draft from {feed}",
            body=item or None,
            data={
                "feed_id": str(source.id),
                "entry_id": str(entry.id),
                "post_id": str(post_id),
                "cta": posts_list_post_path(post_id),
                "i18n": notifications.i18n(
                    TYPE_DRAFT, feed=feed, title=item, placed=placed,
                    at=at.isoformat() if at else None,
                ),
            },
        )
    except Exception:
        db.rollback()
        logger.error("[FEEDS] draft notification failed entry=%s", entry.id, exc_info=True)


def feeds_paused_credits(db: Session, user_id, sources: Sequence[FeedSource], paused_at: datetime) -> None:
    """The user's feeds paused because their balance ran out — one row for all."""
    if not sources:
        return
    try:
        notifications.upsert(
            db,
            user_id,
            type=TYPE_PAUSED,
            dedup_key=f"credits:{int(paused_at.timestamp())}",
            title="Your feeds are paused: out of credits",
            body="New feed items wait until you buy credits; they resume on the next check after that.",
            data={
                "reason": "credits",
                "feed_ids": [str(source.id) for source in sources],
                "cta": BUY_CREDITS_PATH,
                "i18n": notifications.i18n(TYPE_PAUSED, reason="credits", count=len(sources)),
            },
        )
    except Exception:
        db.rollback()
        logger.error("[FEEDS] credits-pause notification failed user=%s", user_id, exc_info=True)


def feed_paused_failing(db: Session, source: FeedSource) -> None:
    """One feed paused after failing too many polls in a row."""
    feed = _feed_name(source)
    paused_at = source.paused_at
    try:
        notifications.upsert(
            db,
            source.user_id,
            type=TYPE_PAUSED,
            dedup_key=f"failing:{source.id}:{int(paused_at.timestamp()) if paused_at else 0}",
            title=f"Feed paused: {feed}",
            body="Postory could not read this feed several times in a row. Check the address, then turn it back on.",
            data={
                "reason": "failing",
                "feed_ids": [str(source.id)],
                "error": source.last_error,
                "cta": FEEDS_PATH,
                "i18n": notifications.i18n(TYPE_PAUSED, reason="failing", feed=feed, count=1),
            },
        )
    except Exception:
        db.rollback()
        logger.error("[FEEDS] failing-pause notification failed source=%s", source.id, exc_info=True)
