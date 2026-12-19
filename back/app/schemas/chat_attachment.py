"""Chat photos: upload, confirm (``api/routes/chat_attachments.py``)."""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel, Field


class ChatAttachmentUploadRequest(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=100)
    # Declared; the confirm reads the real size (at most 8 MB).
    file_size: int = Field(ge=1)


class ChatAttachmentUploadResponse(BaseModel):
    attachment_id: uuid.UUID
    # A presigned PUT to the photo's incoming key, valid 15 minutes; send the
    # file with the same Content-Type as ``mime_type``.
    upload_url: str


class ChatAttachmentResponse(BaseModel):
    """A confirmed photo: re-encoded without metadata, ready to send in a turn."""

    id: uuid.UUID
    url: str
    mime_type: str
    file_size: int
    width: Optional[int] = None
    height: Optional[int] = None
    # A document's: the file's name, a PDF's page count and how much text was read.
    name: Optional[str] = None
    pages: Optional[int] = None
    chars: Optional[int] = None


class ChatDocumentTextResponse(BaseModel):
    """The text read from one of the caller's chat documents, as the agent reads it."""

    id: uuid.UUID
    name: str
    pages: Optional[int] = None
    text: str


class ChatPhotoFromLibraryRequest(BaseModel):
    """One of the caller's library images, copied into the chat as an unsent photo."""

    asset_id: uuid.UUID


class ChatVideoFrameRequest(BaseModel):
    """The moment of a chat video to take as a still (Save frame), in seconds from its start."""

    at_seconds: float = Field(..., ge=0, le=36000)


class ChatDeletePreviewRequest(BaseModel):
    """The caller's chat photos and videos a "Delete everywhere" would take (the Studio Media tab: up to 100)."""

    attachment_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
