"""One user-owned gallery file or upload reservation.

PostMedia.asset_id and ChatAttachment.source_asset_id identify consumers.
keep_in_library protects explicitly saved files from ordinary cleanup.
An incomplete multipart upload holds its declared size until confirmed,
cancelled or swept. Legacy assets were all explicitly kept."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MediaAsset(Base):
    __tablename__ = "media_assets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Unranked files appear newest first, ahead of files placed by a manual reorder.
    sort_rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    r2_key: Mapped[str] = mapped_column(Text, nullable=False)
    public_url: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="uploaded", server_default="uploaded")
    is_direct_upload: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    keep_in_library: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    # How the file arrived (``media_library.SOURCES``): upload · post · chat · ai · api. A
    # duplicate keeps its first source.
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="upload", server_default="upload")
    multipart_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    upload_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    frame_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # The alt a new attachment of this file starts with; each post's own copy
    # keeps its own ``post_media.alt_text``.
    alt_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    content_etag: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    original_etag: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    original_size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # What a file Postory made by code was made from; NULL for any other. An image put on a background
    # (``services/backdrops``): ``{kind: "backdrop", original: <asset id>, background: {preset} | {asset},
    # shape, padding, corners, shadow}``.
    made_from: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "folder_id"], ["media_folders.user_id", "media_folders.id"],
            name="fk_media_assets_folder", ondelete="SET NULL (folder_id)",
        ),
        Index("ix_media_assets_user_created", "user_id", "created_at"),
        Index("ix_media_assets_user_folder_created", "user_id", "folder_id", "created_at"),
        Index("ix_media_assets_user_etag", "user_id", "content_etag"),
        Index("ix_media_assets_user_original_etag", "user_id", "original_etag"),
        Index("ix_media_assets_made_from", "user_id", postgresql_where=text("made_from IS NOT NULL")),
    )


class MediaObjectRetirement(Base):
    """Detached storage keys to reclaim even if the process stops after DB commit."""
    __tablename__ = "media_object_retirements"

    r2_key: Mapped[str] = mapped_column(Text, primary_key=True)
    legacy_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    verified_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
