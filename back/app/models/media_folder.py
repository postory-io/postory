"""The user-owned tree that organises media library assets."""

import uuid
from typing import Optional

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MediaFolder(Base):
    __tablename__ = "media_folders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_media_folders_user_id"),
        ForeignKeyConstraint(
            ["user_id", "parent_id"], ["media_folders.user_id", "media_folders.id"],
            name="fk_media_folders_parent", ondelete="CASCADE",
        ),
        Index(
            "uq_media_folders_sibling_name", "user_id", "parent_id", func.lower(name),
            unique=True, postgresql_nulls_not_distinct=True,
        ),
    )
