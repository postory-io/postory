import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class EmailLog(Base):
    """Log of lifecycle emails sent to users."""

    __tablename__ = "email_log"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    email_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    # Successful-delivery identity for episode-keyed transactional mail.  NULL
    # preserves the existing rolling-window semantics used by lifecycle and
    # one-shot billing messages; a value means that exact invoice,
    # subscription, grace deadline, or usage threshold was handed to SMTP.
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_email_log_user_sent_at", "user_id", "sent_at"),
        Index("ix_email_log_user_type", "user_id", "email_type"),
        Index(
            "uq_email_log_delivery_episode",
            "user_id",
            "email_type",
            "dedup_key",
            unique=True,
            postgresql_where=dedup_key.isnot(None),
        ),
    )


def log_email_sent(
    db, user_id, email_type: str, *, dedup_key: str | None = None
) -> EmailLog:
    """Record one sent email in the per-user ledger.

    Single write path for the "letters we've sent this user" record that drives
    cadence/cooldown queries. Callers commit (the row participates in their
    surrounding transaction). Not used for pure transactional auth mail
    (verification / password reset), which is out of the cadence surface.
    """
    row = EmailLog(user_id=user_id, email_type=email_type, dedup_key=dedup_key)
    db.add(row)
    return row
