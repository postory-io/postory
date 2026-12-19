"""Read a Studio-only shadow edit marker after an ambiguous COMMIT."""

from datetime import datetime, timezone
from uuid import UUID

from app.database import SessionLocal
from app.models.post import Post


def normalized_revision(value: datetime | None) -> datetime | None:
    """Postgres timestamptz reads are aware; normalize legacy naive values."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def committed_shadow_revision(post_id: UUID, user_id: UUID) -> tuple[bool, UUID | None]:
    """A fresh DB read distinguishes a missing row from a pre-marker shadow."""
    with SessionLocal() as fresh:
        row = fresh.query(Post.studio_edit_revision).filter(
            Post.id == post_id, Post.user_id == user_id,
        ).first()
        return (True, row[0]) if row else (False, None)
