"""Post media schemas for request/response validation."""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class MediaUploadRequest(BaseModel):
    """Schema for requesting a presigned upload URL."""

    file_name: str
    mime_type: str
    # Client-declared, so it is only advisory until `confirm_upload` re-reads R2's
    # ContentLength — but until then it is what the per-file caps and the rolling
    # byte quota meter. A non-positive value passes every `size > cap` check and,
    # once summed by `count_upload_bytes_in_window`, subtracts from consumed bytes.
    # The ceiling is the BigInteger column's own (no plan cap comes near it), so the
    # per-file 413/429 still fire first and the structured upgrade dialog is kept.
    file_size: int = Field(gt=0, le=2**63 - 1)
    content_md5: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    # The thread part the file goes on: a saved part 2.N by its
    # segment id — on it at once — or ``unplaced`` for a part only the composer has
    # (on no part until a save lists it). Neither: part 1.
    segment_id: uuid.UUID | None = None
    unplaced: bool = False


class PresignedUploadResponse(BaseModel):
    """Schema for presigned upload URL response."""

    media_id: uuid.UUID
    upload_url: str | None
    attached: Optional["PostMediaResponse"] = None
    r2_key: str
    public_url: str


class PostMediaResponse(BaseModel):
    """Schema for a single media item response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    public_url: str
    media_type: str
    mime_type: str
    file_size: int
    file_name: str
    status: str
    position: int
    uploaded_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    # A video's facts from its moov; None for images and for a
    # file whose moov could not be read. Width/height as displayed.
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    frame_rate: Optional[float] = None
    # Alt text sent with the file (None: none), and the library file it came
    # from or went into (None: not in the library).
    alt_text: Optional[str] = None
    asset_id: Optional[uuid.UUID] = None
    # A ``removed`` row: "retention" when the user's media auto-delete took
    # its file (the post's placeholder says so), None otherwise.
    removed_reason: Optional[str] = None


class MediaAltRequest(BaseModel):
    """Set or clear (null or "") one attachment's alt text."""

    alt_text: Optional[str] = Field(default=None, max_length=1000)


class MediaPictureRequest(BaseModel):
    """The library image an attached image shows from now on."""

    asset_id: uuid.UUID


class ReorderMediaRequest(BaseModel):
    """Schema for reordering media items."""

    media_ids: list[uuid.UUID]
