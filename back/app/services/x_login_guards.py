"""The refusals of sign-in / sign-up with X, beside ``x_login``.

``guard_new_user``: a new account is refused for the reasons every signup path
refuses one.

``refuse_if_connected_elsewhere``: connecting X to a Google/email account never
made X a way into that account — an agency or teammate may have connected it.
So when "Continue with X" meets an X id that ``users.x_user_id`` does not know
but a non-exempt ``SocialConnection`` holds, sign-in creates nothing, links
nothing and issues no ticket, unless X's ``confirmed_email`` is the owner's own
address (the normal link path). The refusal says how the owner signs in.
The same refusal meets a legacy duplicate made before it:
a user whose ``x_user_id`` is that X id but who holds no connection of its own.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.user import User
from app.services import oauth_attempts
from app.services.owner import refuse_closed_registration
from app.services.social_account_ownership import (
    find_social_account_owner,
    sign_in_hint,
)

logger = logging.getLogger(__name__)

X_CONNECTED_ELSEWHERE_CODE = "x_connected_elsewhere"


def guard_email_domain(email: str) -> None:
    """Refuse an address on a domain no signup may use."""
    from app.schemas.auth import BLOCKED_EMAIL_DOMAINS

    if email.lower().split("@")[-1] in BLOCKED_EMAIL_DOMAINS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration with this email domain is not allowed",
        )


def guard_new_user(db: Session, email: str) -> None:
    """Refuse a new account for the same reasons every other signup path does."""
    guard_email_domain(email)
    refuse_closed_registration(db)


def x_connected_elsewhere(owner_hint: dict) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        # Literal at the boundary for the frozen server-string scanner.
        detail={
            "code": X_CONNECTED_ELSEWHERE_CODE,
            "message": "This X account is connected to another Postory account. "
            "Sign in to that account the way it signs in.",
            "owner_hint": owner_hint,
        },
    )


def refuse_if_connected_elsewhere(
    db: Session, profile: dict, *, current_user: User | None = None
) -> None:
    """Raise when this X id is another user's connection and X does not vouch
    for that user's address. Call after the ``users.x_user_id`` miss, or on a
    hit with ``current_user`` (the matched user, which then is not refused
    when it is the owner itself)."""
    x_user_id = profile.get("id")
    if not x_user_id:
        return
    owner = find_social_account_owner(db, platform="x", platform_user_id=x_user_id)
    if owner is None:
        return
    if current_user is not None and owner.id == current_user.id:
        return
    confirmed = (profile.get("confirmed_email") or "").strip().lower()
    if confirmed and confirmed == (owner.email or "").strip().lower():
        return
    hint = sign_in_hint(owner)
    logger.info(
        "X sign-in refused: X account is another user's connection",
        extra={"failure_kind": X_CONNECTED_ELSEWHERE_CODE, "owner_id": str(owner.id)},
    )
    oauth_attempts.note_failure(oauth_attempts.REASON_CONNECTED_ELSEWHERE)
    raise x_connected_elsewhere(hint)
