"""Chat photos and the media library.

Thin handlers over ``services/chat_attachments/library.py``: a library image into
the chat (an unsent photo, the same as a confirmed upload), and a chat photo into
the library (the library's room and duplicate rules). Login session only.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.api.routes.chat_attachments import _response
from app.api.routes.media_library import _counted
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.chat_attachment import ChatAttachmentResponse, ChatPhotoFromLibraryRequest
from app.schemas.media_library import MediaAssetResponse
from app.services.chat_attachments import library

router = APIRouter(prefix="/chat-attachments", tags=["Chat photos"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/from-library", response_model=ChatAttachmentResponse)
# A server-side copy and a re-encode of up to 8 MB: bounded like a confirm.
@limiter.limit("60/minute")
def chat_photo_from_library(
    request: Request, data: ChatPhotoFromLibraryRequest, current_user: CurrentUser, db: DbSession,
) -> ChatAttachmentResponse:
    """Copy one of your library images into the chat as an unsent photo, re-encoded
    without metadata (JPEG, PNG, WebP or GIF up to 8 MB; else refused by ``code``); a
    library video or audio is linked as it is. Send it in a turn by ``attachment_ids``."""
    return _response(library.from_library(db, current_user, data.asset_id, audio=True))


@router.post("/{attachment_id}/save-to-library", response_model=MediaAssetResponse)
# A server-side copy into the library: bounded like the library's own save.
@limiter.limit("60/minute")
def save_chat_photo_to_library(
    request: Request, attachment_id: UUID, current_user: CurrentUser, db: DbSession,
) -> MediaAssetResponse:
    """Put a chat photo in your media library; 429 ``media_library_full`` when it does
    not fit. The same bytes already there answer that file with ``duplicate``."""
    asset, duplicate = library.save_to_library(db, current_user, attachment_id)
    return _counted(db, asset, duplicate=duplicate)
