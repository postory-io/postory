"""The data an edition keeps beside the core's: none here.

The core asks when it erases an account, removes a connection and runs its nightly retention.
"""

from datetime import datetime

from sqlalchemy.orm import Session

#: Columns holding an email address outside the core's tables, with how erasure reaches each.
ADDRESS_COLUMN_ERASURE: dict[tuple[str, str], tuple[str, str]] = {}

#: SQL that clears a removed connection's network data (``:cid``) from this edition's own rows.
FORGET_PLATFORM_DATA: tuple[str, ...] = ()


def prepare_purge(db: Session, user_id) -> list[str]:
    """Prepare for deletion before child rows go, returning any extra storage keys."""
    return []


def purge(db: Session, user) -> None:
    """Delete the user's rows, just before the account row goes."""


def disconnect(db: Session, connection) -> list[str]:
    """End what runs on a connection being removed; the background tasks to stop."""
    return []


def started_at(db: Session, connection, source_id, source_kind):
    """When the run that brought a snapshot of ``connection`` started."""
    return None


def enforce_retention(db: Session, cutoff: datetime) -> dict[str, int]:
    """The nightly rules for these tables; rows touched by each."""
    return {}
