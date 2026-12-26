"""Request helpers kept from the calendar task routes (removed).

The account-scope parsing and ownership check the Published feed uses, and the
browser-timezone write ``/api/auth/me`` makes.
"""
from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection


logger = logging.getLogger(__name__)


def require_connection(
    db: Session, user_id: UUID, social_connection_id: UUID
) -> SocialConnection:
    conn = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == social_connection_id,
            SocialConnection.user_id == user_id,
        )
        .first()
    )
    # A channel paused past the plan's channels is no scope to pick: 404,
    # like a foreign id. Its deliveries stay in the unscoped feed.
    from app.services.plan_limits import paused_connection_ids

    if not conn or conn.id in paused_connection_ids(db, user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Social connection not found",
        )
    return conn


def remember_user_tz(db: Session, user, tz: str) -> None:
    """Persist the latest browser-supplied tz on ``user.calendar_preferences.tz``.

    Background work (lifecycle email send windows, reminder notification times,
    the MCP server's days and hours) computes "local" against it instead of UTC.
    Best-effort — a failed write never blocks the request.
    """
    try:
        prefs = dict(user.calendar_preferences or {})
        if prefs.get("tz") == tz:
            return
        prefs["tz"] = tz
        user.calendar_preferences = prefs
        db.commit()
    except Exception:
        # Best-effort write, but a *persistent* failure here silently degrades
        # every background-task clock for this user to UTC with no other
        # signal — so surface it to product analytics instead of swallowing it.
        logger.error(
            "remember_user_tz: failed to persist calendar tz for user %s",
            getattr(user, "id", "?"),
            exc_info=True,
        )
        db.rollback()


def validate_scope(
    social_connection_id: Optional[str],
) -> tuple[Optional[UUID], bool, bool]:
    """Return (uuid_or_None, is_all, is_none).

    Accepts a UUID string, ``'all'`` (all connections), or ``'none'`` (the
    account-less scope). Mirrors the ``/posts`` ``"none"`` sentinel.
    """
    if social_connection_id is None or social_connection_id == "":
        return None, False, False
    if social_connection_id == "all":
        return None, True, False
    if social_connection_id == "none":
        return None, False, True
    try:
        return UUID(social_connection_id), False, False
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid social_connection_id")
