"""A chat's public link: make, revoke, resolve.

A chat is public while it has a live link (``models/chat_share_link.py``) and private
otherwise; there is no other flag. Only its owner makes one, on purpose: the Share dialog
or their own ask in the chat. What the link shows is ``services/shared_chat_view.py``.
Blocking: an async caller goes through ``run_off_loop``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.chat_share_link import ChatShareLink
from app.services.post_share_links import new_token


def share_url(token: str) -> str:
    from app.config import settings

    return f"{settings.frontend_url.rstrip('/')}/share/{token}"


def live_link(db: Session, user_id: UUID, session_id: str) -> Optional[ChatShareLink]:
    return (
        db.query(ChatShareLink)
        .filter(
            ChatShareLink.user_id == user_id,
            ChatShareLink.session_id == session_id,
            ChatShareLink.revoked_at.is_(None),
        )
        .one_or_none()
    )


def create_link(db: Session, user_id: UUID, session_id: str) -> ChatShareLink:
    """The chat's live link, made if it has none. Idempotent: a second call, or a race with
    another, answers the same link. The caller has proved the chat is the user's. Commits."""
    existing = live_link(db, user_id, session_id)
    if existing is not None:
        return existing
    link = ChatShareLink(token=new_token(), user_id=user_id, session_id=session_id)
    db.add(link)
    try:
        db.commit()
    except IntegrityError:
        # Another request made the live link first (the partial unique index).
        db.rollback()
        existing = live_link(db, user_id, session_id)
        if existing is None:
            raise
        return existing
    db.refresh(link)
    return link


def revoke_link(db: Session, user_id: UUID, session_id: str) -> bool:
    """Make the chat private: its URL answers 404 for good. False when it had no link. Commits."""
    link = live_link(db, user_id, session_id)
    if link is None:
        return False
    link.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return True


def resolve(db: Session, token: str) -> Optional[tuple[UUID, str]]:
    """``(owner id, session id)`` behind a live token, or None (unknown, revoked, or a blocked
    or deleted owner: all one 404)."""
    from app.models.user import BLOCKED_STATUSES, User

    if not token or len(token) > 64:
        return None
    row = (
        db.query(ChatShareLink.user_id, ChatShareLink.session_id, User.status)
        .join(User, User.id == ChatShareLink.user_id)
        .filter(ChatShareLink.token == token, ChatShareLink.revoked_at.is_(None))
        .one_or_none()
    )
    if row is None or row.status in BLOCKED_STATUSES:
        return None
    return row.user_id, row.session_id


__all__ = ["create_link", "live_link", "resolve", "revoke_link", "share_url"]
