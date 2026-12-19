"""One published delivery's numbers for the calendar's stats popover.

The web twin of MCP ``get_post_stats`` (``mcp/stats_ops.py``), keyed by the
delivery the calendar card stands for (a ``scheduled_posts`` row), so it never
needs an account choice: the latest counts are the archive row's
(``x_imported_posts``, else ``x_imported_replies``) for the delivery's root
``platform_post_id``, the days are ``post_metric_days``
(``analytics_overview.post_days``) and ``history_since`` is the account's first
day of history. Saved data only: nothing here calls a platform or writes a row.
Bluesky has no views, so ``views`` keys are left out there (never a 0).
Numbers come from a refresh of the account.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scheduled_post import ScheduledPost
from app.services.analytics_overview import post_days
from app.services.x_data import metric_days
from app.services.x_data.classify import ARCHIVE_PLATFORMS, MODELS
from app.services.x_data.placeholders import is_stub
from app.services.x_data.platform_metrics import metrics_known
from app.services.x_import_items import metrics_as_of

#: The days the popover's sparkline covers (the history keeps 180).
DAYS_DEFAULT, DAYS_MAX = 30, 180


class DeliveryNotFound(LookupError):
    """No delivery of this id for this user."""


def _root_id(sp: ScheduledPost) -> Optional[str]:
    ids = [str(pid) for pid in (sp.platform_post_ids or []) if pid]
    return ids[0] if ids else (str(sp.platform_post_id) if sp.platform_post_id else None)


def archive_row(db: Session, connection_id: UUID, platform_post_id: str):
    """``(stream, row)`` of the account's archive row for this platform id, else ``(None, None)``."""
    for stream, model in MODELS.items():
        row = db.execute(
            select(model).where(
                model.social_connection_id == connection_id,
                model.platform_post_id == platform_post_id,
            )
        ).scalar_one_or_none()
        if row is not None:
            return stream, row
    return None, None


def latest_totals(row, platform: str) -> Optional[dict]:
    """The row's latest counts, or None when it holds none yet (also MCP ``get_post_stats``)."""
    if row.provisional or is_stub(row) or not metrics_known(platform, row.posted_at):
        return None
    totals = {"likes": row.likes, "replies": row.replies, "reposts": row.reposts, "quotes": row.quotes}
    if platform != "bluesky":
        totals["views"] = row.views
    return totals


def delivery_stats(db: Session, user_id, scheduled_post_id: UUID, days: int = DAYS_DEFAULT) -> dict:
    """The popover's body for one of the user's deliveries; ``DeliveryNotFound`` else."""
    sp = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.id == scheduled_post_id, ScheduledPost.user_id == user_id)
        .one_or_none()
    )
    if sp is None:
        raise DeliveryNotFound(str(scheduled_post_id))
    conn = sp.social_connection
    platform = conn.platform if conn is not None else None
    body: dict = {
        "scheduled_post_id": str(sp.id),
        "platform": platform,
        "views_available": platform != "bluesky",
        "metrics_available": False,
        "totals": None,
        "metrics_as_of": None,
        "days": days,
        "daily": [],
        "history_since": None,
    }
    pid = _root_id(sp)
    if sp.status != "published" or conn is None or pid is None or platform not in ARCHIVE_PLATFORMS:
        return body
    stream, row = archive_row(db, conn.id, pid)
    if row is not None:
        totals = latest_totals(row, platform)
        if totals is not None:
            as_of = metrics_as_of(db, [row]).get(row.id)
            body.update(
                metrics_available=True,
                totals=totals,
                metrics_as_of=as_of.isoformat() if as_of else None,
            )
    first = datetime.now(timezone.utc).date() - timedelta(days=days - 1)
    body["daily"] = post_days(db, conn.id, stream or "posts", pid, first, views=platform != "bluesky")
    since = metric_days.history_since(db, conn.id)
    body["history_since"] = since.isoformat() if since else None
    return body


__all__ = ["DAYS_DEFAULT", "DAYS_MAX", "DeliveryNotFound", "archive_row", "delivery_stats", "latest_totals"]
