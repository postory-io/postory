"""Fix the address of an X sign-up that typed it and never verified it.

X hands out no address for some accounts, so the person types one. A typo there
left the account stuck: the link went nowhere, no screen showed the address,
and signing in with X again returned the same account.

Only such an account qualifies: nobody has ever proven its mailbox, it has no
password or Google identity, and its X sign-in is what holds the session.
"""

import logging
import secrets
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.email_suppression import is_suppressed
from app.models.user import User
from app.services import analytics, signup_refusals
from app.services.coded_http_error import EMAIL_BOUNCES, CodedHTTPException
from app.services.email import send_verification_email
from app.services.email_cooldown import (
    FLOW_EMAIL_CHANGE,
    FLOW_VERIFICATION,
    try_reserve_email_send,
)
from app.services.signup_welcome import welcome_state
from app.services.x_login_guards import guard_email_domain
from app.utils.security import emailed_token_digest

logger = logging.getLogger(__name__)


def can_change_unverified_email(user: User) -> bool:
    return (
        not user.is_admitted
        and user.email_verified_at is None
        and bool(user.x_user_id)
        and not user.password_hash
        and not user.google_id
        and user.status not in {"banned", "suspended"}
        # Armed only by a typed-address X sign-up still waiting for its click.
        and welcome_state(user) == "awaiting_verification"
    )


async def change_unverified_email(db: Session, user: User, email: str) -> None:
    """Move the account to ``email`` and send the verification link there."""
    from app.services.auth import (
        EMAIL_VERIFICATION_TTL,
        get_user_by_email,
        resend_verification_email,
    )

    refused = HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="This account's email can't be changed here",
    )
    if not can_change_unverified_email(user):
        raise refused
    email = email.strip()
    if email.lower() == user.email.lower() and not is_suppressed(
        db, email, transactional=True
    ):
        await resend_verification_email(db, user.email)
        return
    guard_email_domain(email)
    taken = HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="That email is already registered",
    )
    if email.lower() != user.email.lower() and await get_user_by_email(db, email):
        raise taken
    if is_suppressed(db, email, transactional=True):
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mail to that address bounces. Check the spelling.",
            code=EMAIL_BOUNCES,
        )
    # Per account, so the form cannot be used to mail a stream of strangers.
    if not try_reserve_email_send(FLOW_EMAIL_CHANGE, str(user.id)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many changes. Try again later.",
        )

    # Asked again under the row lock: a click on the old link may have verified
    # the account meanwhile, and a proven account never changes address here.
    # Nothing awaits between this lock and the commit.
    db.refresh(user, with_for_update=True)
    if not can_change_unverified_email(user):
        db.rollback()
        raise refused
    was_bounced = is_suppressed(db, user.email, transactional=True)
    token = secrets.token_urlsafe(32)
    user.email = email
    # Rotated with the address: the link sent to the old one stops working, and
    # so does any password reset requested for it.
    user.email_verification_token = emailed_token_digest(token)
    user.email_verification_expires = datetime.now(timezone.utc) + EMAIL_VERIFICATION_TTL
    user.password_reset_token = None
    user.password_reset_expires = None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise taken

    if try_reserve_email_send(FLOW_VERIFICATION, email):
        await send_verification_email(email, token, "/welcome", user_id=user.id)
    else:
        signup_refusals.verification_email_skipped(user.id, "cooldown", path="email_change")
    try:
        analytics.capture(
            distinct_id=user.id,
            event="signup_email_changed",
            properties={"was_bounced": was_bounced, "source": "server"},
        )
    except Exception:
        logger.warning("signup_email_changed capture failed", exc_info=True)
