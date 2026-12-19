"""Archive-aware helpers for ``routes/connectors.py``.

A separate module because ``connectors.py`` is already 700+ lines and must not
grow, and because the helper here is about the X archive rather than about
connections in general.

``attach_data_summaries`` is the reason this exists at all: the accounts page
polls ``GET /api/accounts`` once a second while a connection is processing, so
the per-card data line has to come from ONE aggregate over every connection in
the list, never a query per card.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def attach_data_summaries(db: Session, connections, items, *, user=None) -> None:
    """Fill ``data_summary`` on the X, Threads and Bluesky items of a connector list, in place.

    One query for the whole list. Best-effort: the accounts page is the app's
    front door, so a failure here degrades to cards without a data line rather
    than a 500 on the listing.

    ``user`` is kept for callers that pass it; the card no longer needs the
    owner's balance (the auto-update schedule it explained is gone).
    """
    del user
    from app.services.x_data.classify import ARCHIVE_PLATFORMS

    ids = [c.id for c in connections if c.platform in ARCHIVE_PLATFORMS]
    if not ids:
        return
    try:
        from app.services.x_data.read import data_summaries_for_connections

        summaries = data_summaries_for_connections(db, ids)
    except Exception:
        db.rollback()
        logger.error(
            "Could not read X data summaries for the accounts list — serving "
            "cards without a data line",
            exc_info=True,
        )
        return
    for item in items:
        summary = summaries.get(item.id)
        if summary is not None:
            item.data_summary = summary
