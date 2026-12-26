"""A thread part-way out, or a live post with a comment to come: how many parts are live and when the next one goes.

The one reading of the chain's part cursor (``tasks/publisher/chain.py``) for the
web's cards, calendar and chat; AI apps and the API read ``status._mark_waiting``.
"""

from __future__ import annotations

from datetime import timezone
from typing import Optional

from app.schemas.post_delivery import NextPartResponse
from app.services.publish import added_comment


def next_part(row) -> Optional[NextPartResponse]:
    """The wait of a ``publish_tasks`` or ``scheduled_posts`` row, or None.

    None while a worker is sending, for an async upload parked on the same cursor
    with nothing live yet (``async_delivery.stage`` words that), and once the owner
    asked to stop the rest."""
    published = int(getattr(row, "published_part_count", 0) or 0)
    at = getattr(row, "next_part_at", None)
    if (row.status != "publishing" and not added_comment.is_open(row)) or at is None or not published or getattr(row, "cancel_requested_at", None):
        return None
    return NextPartResponse(
        published=published,
        parts=max(len(getattr(row, "resolved_parts", None) or []), published + 1),
        at=at if at.tzinfo else at.replace(tzinfo=timezone.utc),
    )


__all__ = ["next_part"]
