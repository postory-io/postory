"""The voice: a text style profile built from the archive, no vectors.

The profile (``social_connections.voice_profile``) is written by ONE model call
together with the bio (``connectors.analysis.enrich_bio_best_effort``) over the
newest :data:`VOICE_SAMPLE_POSTS` archive posts. It is built free once — at
connect, or at the first data refresh of an account that has none — and after
that only by the paid 1-credit "Refresh writing profile" run (``force=True``). Nothing
rebuilds it when data refreshes or on a timer any more: the weekly TTL and the
vector back-fill this module used to run are gone.

Voice-ready is a POST count (:func:`voice_post_count`), not a vector count;
nothing reads or writes vectors.
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from app.models.x_import import XImportedPost, XImportedReply

logger = logging.getLogger(__name__)

#: How many of the newest archive posts the bio and voice profile read.
VOICE_SAMPLE_POSTS = 50
#: Below this many posts the voice is not offered (toggle off, writer ignores it).
VOICE_MIN_POSTS = 10


def _has_text(column):
    return and_(column.isnot(None), column != "")


def voice_post_count(db: Session, connection_id: UUID) -> int:
    """Archive posts with text — what the voice profile can read."""
    return (
        db.query(func.count(XImportedPost.id))
        .filter(
            XImportedPost.social_connection_id == connection_id,
            _has_text(XImportedPost.text),
        )
        .scalar()
    ) or 0


def voice_reply_count(db: Session, connection_id: UUID) -> int:
    """Archive replies with their own text."""
    return (
        db.query(func.count(XImportedReply.id))
        .filter(
            XImportedReply.social_connection_id == connection_id,
            _has_text(XImportedReply.text),
        )
        .scalar()
    ) or 0


def newest_post_texts(db: Session, connection_id: UUID, limit: int = VOICE_SAMPLE_POSTS) -> list[dict]:
    """The newest archive posts with text, as the ``{text, media_type}`` dicts the
    bio and voice prompt expects."""
    rows = (
        db.query(XImportedPost.text, XImportedPost.media_type)
        .filter(
            XImportedPost.social_connection_id == connection_id,
            _has_text(XImportedPost.text),
        )
        .order_by(XImportedPost.posted_at.desc().nulls_last(), XImportedPost.created_at.desc())
        .limit(limit)
        .all()
    )
    return [{"text": row.text, "media_type": row.media_type} for row in rows]


async def refresh_voice_if_due(db: Session, connection, *, force: bool = False) -> bool:
    """Build the bio and voice profile from the archive. Returns whether it was built.

    ``force=False`` builds only an account's FIRST profile (none stored yet): the
    free one at connect, or at the first data refresh of an account connected
    before profiles existed. ``force=True`` always builds — the connect run and the
    paid "Refresh writing profile" run, which charges only when this returns True.

    A failed model call stores nothing and returns False (``enrich_bio_best_effort``
    keeps the old bio and profile); an unchanged answer still counts as built.
    """
    if not force and connection.voice_profile is not None:
        return False
    from app.services.voice_corpus import voice_post_texts

    posts = voice_post_texts(
        db, connection.id, getattr(connection, "platform", None), VOICE_SAMPLE_POSTS
    )
    if not posts:
        return False

    from app.services.connectors import enrich_bio_best_effort

    before = connection.voice_refreshed_at
    # `db=`: the read ends before the model call (no transaction across it).
    # Built = a profile was written (it stamps `voice_refreshed_at`), not only a bio.
    # Read before the call: `enrich_bio_best_effort` commits, expiring the row.
    if not await enrich_bio_best_effort(connection, posts, db=db):
        db.rollback()
        return False
    db.commit()  # a bio-only answer still keeps its new bio
    return connection.voice_refreshed_at != before

