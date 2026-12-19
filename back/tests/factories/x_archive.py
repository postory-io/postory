"""Factories for the X account-data archive (``x_imported_posts``).

Not re-exported from ``tests.factories`` — import it by full path::

    from tests.factories.x_archive import make_x_imported_post

This table, not ``user_post_embeddings``, is the voice corpus and
the language sample for an X connection (``x_data/voice.py``,
``session_connection_state._language_sample``), so a test that wants an X
account to "have posts" seeds here.

Contract per §0.4: session first, keyword-only, every field defaulted,
``flush()`` never ``commit()``, ORM object returned.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.models.x_import import XImportedPost
from tests.factories.clock import created_stamp

__all__ = ["make_x_imported_post"]


def make_x_imported_post(
    db: Session,
    user: User,
    connection: SocialConnection,
    *,
    text: Optional[str] = "a past post",
    platform_post_id: Optional[str] = None,
    posted_at: Optional[datetime] = None,
    media_type: str = "TEXT",
    **extra: Any,
) -> XImportedPost:
    """One archived original post."""
    row = XImportedPost(
        id=uuid.uuid4(),
        user_id=user.id,
        social_connection_id=connection.id,
        platform_post_id=platform_post_id or uuid.uuid4().hex[:16],
        text=text,
        posted_at=posted_at or datetime.now(timezone.utc),
        media_type=media_type,
        **{"created_at": created_stamp(), **extra},
    )
    db.add(row)
    db.flush()
    return row
