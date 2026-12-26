"""Suppression list: addresses that bounced, complained or unsubscribed.

Keyed by email address rather than ``user_id``: bounces and complaints arrive
for addresses that may not map to a user row (contact-form recipients, deleted
accounts, aliases). Upserting by address also makes whatever feeds it
naturally idempotent, so a mail provider's at-least-once retries are safe
without a separate event-dedup table.

Severity matters. A hard bounce means the mailbox does not exist, so *nothing*
should be sent there again — including password resets. A spam complaint or
unsubscribe means the person doesn't want marketing, but a password reset they
themselves requested must still go through. ``is_suppressed`` encodes that
split via the ``transactional`` flag.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, String, func, select, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# Permanent failure — the address itself is bad. Blocks every kind of mail.
REASON_HARD_BOUNCE = "bounce"
# Recipient-intent signals. Block marketing only.
REASON_SPAM_REPORT = "spamreport"
REASON_UNSUBSCRIBE = "unsubscribe"
REASON_GROUP_UNSUBSCRIBE = "group_unsubscribe"
# A recipient-side block that says the mailbox is dead (full, invalid, no MX),
# seen on two sends >= 7 days apart. Blocks marketing only; a later delivery
# to the address lifts it.
REASON_REPEAT_DEAD_BLOCK = "repeat_dead_block"

# Reasons that also block transactional mail.
_BLOCKS_TRANSACTIONAL = frozenset({REASON_HARD_BOUNCE})


class EmailSuppression(Base):
    """One row per suppressed address."""

    __tablename__ = "email_suppression"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        unique=True,
        index=True,
    )
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    # Raw SMTP response / classification, kept for debugging a suppression.
    detail: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    sg_event_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


def suppress_email(
    db,
    email: str,
    *,
    reason: str,
    detail: Optional[str] = None,
    sg_event_id: Optional[str] = None,
) -> bool:
    """Add an address to the suppression list. Idempotent.

    Returns True if a new row was created. An existing row is upgraded when the
    new reason is more severe (intent signal -> hard bounce) but never
    downgraded, so a later unsubscribe can't un-block a dead mailbox. Caller
    commits.
    """
    email = (email or "").strip().lower()
    if not email:
        return False

    existing = db.execute(
        select(EmailSuppression).where(EmailSuppression.email == email)
    ).scalar_one_or_none()

    if existing is not None:
        if reason in _BLOCKS_TRANSACTIONAL and existing.reason not in _BLOCKS_TRANSACTIONAL:
            existing.reason = reason
            existing.detail = detail
            existing.sg_event_id = sg_event_id
        return False

    db.add(
        EmailSuppression(
            email=email,
            reason=reason,
            detail=detail,
            sg_event_id=sg_event_id,
        )
    )
    return True


def is_suppressed(db, email: str, *, transactional: bool = False) -> bool:
    """True if we must not send to this address.

    ``transactional=True`` (password reset, email verification) only honours
    hard bounces — a spam complaint shouldn't lock someone out of their own
    account recovery.
    """
    email = (email or "").strip().lower()
    if not email:
        return False

    row = db.execute(
        select(EmailSuppression.reason).where(EmailSuppression.email == email)
    ).scalar_one_or_none()
    if row is None:
        return False
    return row in _BLOCKS_TRANSACTIONAL if transactional else True
