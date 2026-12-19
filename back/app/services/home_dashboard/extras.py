"""The attention strip's archive side: answers to received replies that failed
to send, per X, Threads or Bluesky account (``ARCHIVE_PLATFORMS``).

One grouped statement whatever the number of accounts; narrow columns, never an
entity load.
"""

import uuid
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.models.x_received_reply import XReceivedReply
from app.schemas.home import HomeFailedReplies
from app.services.x_data.classify import ARCHIVE_PLATFORMS
from app.services.x_data.received_filters import failed_answer_clause


def archive_ids(connections: Iterable[SocialConnection]) -> list[uuid.UUID]:
    """Every connection with an Account data archive (X, Threads, Bluesky)."""
    return [c.id for c in connections if c.platform in ARCHIVE_PLATFORMS]


def archive_ids_in_scope(
    connections: Iterable[SocialConnection], scope: Optional[SocialConnection]
) -> list[uuid.UUID]:
    """The archive connections the attention strip reads: the scoped one, or all."""
    if scope is not None:
        return [scope.id] if scope.platform in ARCHIVE_PLATFORMS else []
    return archive_ids(connections)


def failed_replies_section(
    db: Session, user: User, ids: list[uuid.UUID], handles: dict, platforms: dict
) -> list[HomeFailedReplies]:
    """Per archive account, received replies whose shown answer failed to send.

    The clause is the Data page's ``answer=failed`` filter, so "N replies
    couldn't send" is exactly the length of the list its Review link opens. A
    failed answer whose parent reply was never imported is not counted: that
    page could not show it.
    """
    if not ids:
        return []
    rows = (
        db.query(XReceivedReply.social_connection_id, func.count(XReceivedReply.id))
        .filter(
            XReceivedReply.social_connection_id.in_(ids),
            failed_answer_clause(user.id),
        )
        .group_by(XReceivedReply.social_connection_id)
        .all()
    )
    return [
        HomeFailedReplies(
            connection_id=cid, handle=handles.get(cid),
            platform=platforms.get(cid) or "x", count=int(n),
        )
        for cid, n in sorted(rows, key=lambda r: str(handles.get(r[0]) or ""))
        if n
    ]
