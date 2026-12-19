"""Which archive counts each platform can give, said on every read.

The archive stores five counts per row on every platform — views, likes,
replies, reposts, quotes — because that is the table (no new column).
Two platforms cannot fill all of them, and a stored 0 there is not a
count:

* **Bluesky has no view counts at all.** ``views`` is 0 on every row; an item
  drops the key and says ``views_available: false``, and a summary drops every
  views-derived number and says the ranking is by engagement.
* **Threads has no counts before 2024-04-13** (``pages_threads.INSIGHTS_START``:
  Meta's insights API refuses earlier posts). Such a row drops all five keys
  and says ``metrics_available: false`` — the shape of a provisional row
  — and a summary leaves it out instead of counting it as zero.

Nothing is stored for either: both facts follow from the platform and the
post's date, so the read derives them.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Optional

from sqlalchemy.orm import Session

from .pages_threads import INSIGHTS_START, insights_known
from .placeholders import METRIC_KEYS

#: Platforms that count no views at all.
NO_VIEW_PLATFORMS = frozenset({"bluesky"})
#: The sentence a Bluesky summary carries.
BLUESKY_VIEWS_NOTE = (
    "Bluesky has no view counts: views and engagement rates are left out, and "
    "everything is ranked by engagement (likes + replies + reposts + quotes)."
)
#: The sentence a Threads summary carries when its period reaches before the
#: insights start.
THREADS_EARLY_NOTE = (
    f"Threads gives no counts for posts before {INSIGHTS_START.isoformat()}; "
    "those posts are left out of the numbers."
)


def platforms_of(db: Session, connection_ids) -> dict:
    """``{connection_id: platform}`` — one query."""
    from app.models.social_connection import SocialConnection

    ids = list({cid for cid in connection_ids if cid is not None})
    if not ids:
        return {}
    return dict(
        db.query(SocialConnection.id, SocialConnection.platform)
        .filter(SocialConnection.id.in_(ids))
        .all()
    )


def metrics_known(platform: Optional[str], posted_at: Optional[datetime]) -> bool:
    """False for a row whose counts the platform never gives."""
    if platform == "threads":
        return insights_known(posted_at)
    return True


def measured_since(platform: Optional[str]) -> Optional[datetime]:
    """The earliest post a platform has counts for (None = every post)."""
    if platform == "threads":
        return datetime.combine(INSIGHTS_START, time.min, tzinfo=timezone.utc)
    return None


def shape_item(item: dict, platform: Optional[str], posted_at: Optional[datetime]) -> dict:
    """An archive item as the platform can state it, in place."""
    if not metrics_known(platform, posted_at):
        for key in METRIC_KEYS:
            item.pop(key, None)
        item.pop("metrics_as_of", None)
        item["metrics_available"] = False
    elif platform == "tiktok":
        item.pop("quotes", None)
    elif platform == "bluesky":
        item.pop("views", None)
        item["views_available"] = False
    return item


def shape_page(page: dict, platform: Optional[str]) -> dict:
    """A web content page (``read.list_content``) shaped like :func:`shape_item`.

    The items carry their ``timestamp`` as ISO text; an X page is untouched.
    """
    from app.services.networks.registry import supports

    if platform == "x" or not supports(platform, "archive"):
        return page
    for item in page.get("items") or []:
        stamp = item.get("timestamp")
        posted_at = datetime.fromisoformat(stamp) if stamp else None
        shape_item(item, platform, posted_at)
    return page


#: Summary keys that are views or a ratio over views.
_VIEW_KEYS = ("views", "avg_views", "engagement_rate_pct", "engagement_rate", "no_views")


def strip_views(value):
    """A summary with every views-derived number removed, recursively."""
    if isinstance(value, dict):
        return {k: strip_views(v) for k, v in value.items() if k not in _VIEW_KEYS}
    if isinstance(value, list):
        return [strip_views(v) for v in value]
    return value


__all__ = [
    "BLUESKY_VIEWS_NOTE",
    "NO_VIEW_PLATFORMS",
    "THREADS_EARLY_NOTE",
    "measured_since",
    "metrics_known",
    "platforms_of",
    "shape_item",
    "shape_page",
    "strip_views",
]
