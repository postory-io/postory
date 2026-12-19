"""The two kinds of archive row a provider ingestion may fill in: placeholders.

Split out of ``ingest.py`` when the legacy stub pushed that file past
the 500-line cap. The seam is "which rows are not yet the provider's version":
the predicates that say so, the known-id set that must leave them out, and the
pre-select that counts an upgrade. ``ingest`` re-exports ``existing_ids``, so
``ingest.existing_ids`` (the walker's spelling) is unchanged.

* **PROVISIONAL** — ``x_data/writeback.py``'s placeholder for a post Postory just
  published: zero metrics, no vector, our R2 media links.
* **STUB** — a legacy row copied out of
  ``user_post_embeddings``: text (sometimes cut at ~280 characters) and a vector,
  and nothing else — no metrics, no permalink, no media. It has no marker
  column, so it is recognised by what only it lacks: never written by an import
  run, not provisional, and no permalink. Every provider row carries a permalink
  (``x_connector_tweet_parser`` sets one on every id, and ``ingest._rows_for``
  derives one when a parser ever does not), so an upgraded stub stops being one
  and is never upgraded — or counted — twice.

Stub ids that are not X snowflakes (``upe:<uuid>``: the embedding had no post
id) can never meet a provider row, so they stay stubs for good.
"""

from __future__ import annotations

import re
from typing import Optional
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .classify import MODELS as _MODELS

_SNOWFLAKE = re.compile(r"[0-9]+")

#: The metric columns a stub does not have. Zeros in the table, unknown in fact.
METRIC_KEYS = ("views", "likes", "replies", "reposts", "quotes")


def stub_clause(model):
    """SQL: this row is a legacy stub (see the module docstring)."""
    return and_(
        model.import_run_id.is_(None),
        model.provisional.is_(False),
        model.permalink.is_(None),
    )


def upgradable_clause(model):
    """SQL: a placeholder a provider ingestion upgrades in place."""
    return or_(model.provisional.is_(True), stub_clause(model))


def is_stub(row) -> bool:
    """The Python twin of ``stub_clause``, for a row already loaded."""
    return (
        getattr(row, "import_run_id", None) is None
        and not getattr(row, "provisional", False)
        and getattr(row, "permalink", None) is None
    )


def snowflake_permalink(platform_post_id: Optional[str]) -> Optional[str]:
    """``https://x.com/i/web/status/<id>`` for a numeric X id; None otherwise.

    Never for a ``upe:`` id: that is not a post X knows, and a link to it 404s.
    """
    if platform_post_id and _SNOWFLAKE.fullmatch(str(platform_post_id)):
        return f"https://x.com/i/web/status/{platform_post_id}"
    return None


def existing_ids(db: Session, connection_id: UUID, stream: str) -> set[str]:
    """Every AUTHORITATIVE platform post id archived for this connection + stream.

    Placeholders — provisional rows and legacy stubs — are excluded on purpose:
    "known" here means "we already have the provider's version of it", and a
    placeholder is exactly the row an import must be offered again so
    ``ingest._insert_batch`` can upgrade it in place. A stub counted as known is
    what let an import "see" 212 posts and upgrade none.
    """
    model = _MODELS[stream]
    return {
        row[0]
        for row in db.execute(
            select(model.platform_post_id).where(
                model.social_connection_id == connection_id,
                ~upgradable_clause(model),
            )
        )
    }


def upgradable_ids(db: Session, model, connection, ids: list[str]) -> set[str]:
    """Which of ``ids`` this connection currently holds as placeholders."""
    if not ids:
        return set()
    return {
        row[0]
        for row in db.execute(
            select(model.platform_post_id).where(
                model.social_connection_id == connection.id,
                model.platform_post_id.in_(ids),
                upgradable_clause(model),
            )
        )
    }
