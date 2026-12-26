"""Photos in the Studio chat: upload, confirm, delete, attach to a post.

Thin handlers over ``services/chat_attachments``; a turn sends confirmed photos
by ``SendMessageRequest.attachment_ids``. Login session only.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.chat_attachment import ChatAttachment
from app.models.user import User
from app.schemas.chat_attachment import (
    ChatDocumentTextResponse,
    ChatAttachmentResponse,
    ChatAttachmentUploadRequest,
    ChatAttachmentUploadResponse,
    ChatDeletePreviewRequest,
    ChatVideoFrameRequest,
)
from app.schemas.chat_photo_attach import (
    ChatPhotoAttachRequest,
    ChatPhotoAttachResponse,
    ChatPhotoReplaceRequest,
    ChatPhotoReplaceResponse,
)
from app.schemas.media_library import MediaImpact
from app.services import media_upload_events as upload_events
from app.services import video_frames
from app.services.chat_attachments import post_attach, post_replace, removal, uploads

router = APIRouter(prefix="/chat-attachments", tags=["Chat photos"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _response(row: ChatAttachment) -> ChatAttachmentResponse:
    document = row.text_content is not None
    return ChatAttachmentResponse(
        id=row.id, url=row.public_url, mime_type=row.mime_type, file_size=row.file_size,
        width=row.width, height=row.height,
        name=row.file_name if document else None, pages=row.page_count if document else None,
        chars=len(row.text_content) if document else None,
    )


@router.post("/upload", response_model=ChatAttachmentUploadResponse)
@limiter.limit("60/minute")
def upload_chat_photo(
    request: Request, data: ChatAttachmentUploadRequest, current_user: CurrentUser, db: DbSession,
) -> ChatAttachmentUploadResponse:
    """Start a chat photo: JPEG, PNG, WebP or GIF up to 8 MB. PUT the file to
    ``upload_url`` within 15 minutes, then confirm."""
    attempt = dict(
        user_id=current_user.id, surface=upload_events.SURFACE_CHAT, mime_type=data.mime_type,
        size_bytes=data.file_size,
    )
    try:
        started = uploads.request_upload(db, current_user, data.file_name, data.mime_type, data.file_size)
    except Exception as exc:
        upload_events.requested(**attempt, outcome=upload_events.OUTCOME_REFUSED, refusal=exc)
        raise
    upload_events.requested(**attempt, outcome=upload_events.OUTCOME_PRESIGNED, upload_id=started["attachment_id"])
    return ChatAttachmentUploadResponse(**started)


@router.post("/{attachment_id}/confirm", response_model=ChatAttachmentResponse)
# Decodes and re-encodes up to 8 MB: bounded like the presign.
@limiter.limit("60/minute")
def confirm_chat_photo(
    request: Request, attachment_id: UUID, current_user: CurrentUser, db: DbSession, temporary: bool = False,
) -> ChatAttachmentResponse:
    """Re-encode the uploaded photo without its metadata and make it sendable.
    A replay answers the same photo; a file we do not keep is refused by ``code``
    and forgotten. ``temporary``: it stays out of the media library (a video's still for the next message)."""
    try:
        row = uploads.confirm_upload(db, current_user, attachment_id, temporary=temporary)
    except Exception as exc:
        upload_events.confirmed(
            user_id=current_user.id, surface=upload_events.SURFACE_CHAT, upload_id=attachment_id,
            outcome=upload_events.OUTCOME_FAILED, failure=exc, media_type="image",
            row=upload_events.attempt_row(db, ChatAttachment, attachment_id, current_user.id),
        )
        raise
    upload_events.confirmed(
        user_id=current_user.id, surface=upload_events.SURFACE_CHAT, upload_id=attachment_id,
        outcome=upload_events.OUTCOME_OK, row=row, media_type="image",
    )
    return _response(row)


@router.get("/{attachment_id}/text", response_model=ChatDocumentTextResponse)
def chat_document_text(attachment_id: UUID, current_user: CurrentUser, db: DbSession) -> ChatDocumentTextResponse:
    """The text read from your chat document (PDF, DOCX, TXT, MD) — what the agent reads. 404 for a photo, a
    deleted or expired document, or another user's."""
    row = uploads.owned(db, current_user.id, attachment_id)
    if row.status != "uploaded" or row.text_content is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return ChatDocumentTextResponse(id=row.id, name=row.file_name or "Document", pages=row.page_count,
                                    text=row.text_content)


@router.post("/{attachment_id}/frame", response_model=ChatAttachmentResponse)
# Decodes a video frame (a second or two of CPU and a ranged read of storage): bounded tighter than an upload.
@limiter.limit("20/minute")
def chat_video_frame(
    request: Request, attachment_id: UUID, data: ChatVideoFrameRequest, current_user: CurrentUser, db: DbSession,
) -> ChatAttachmentResponse:
    """The frame of your chat video at ``at_seconds`` as an unsent chat photo (Save frame, when the browser could
    not take it): send it by ``attachment_ids``, save it to the library, download it. 404 ``video_not_found``;
    422 ``frame_time_out_of_range`` past the end, ``frame_unreadable``; the upload quota and the library's room as
    an upload."""
    try:
        row, _ = video_frames.frame_to_chat(db, current_user, attachment_id, data.at_seconds)
    except video_frames.FrameRefused as exc:
        raise video_frames.http_refusal(exc) from None
    return _response(row)


@router.post("/delete/preview", response_model=MediaImpact)
def preview_delete_everywhere(data: ChatDeletePreviewRequest, current_user: CurrentUser, db: DbSession) -> MediaImpact:
    """What "Delete everywhere" on these chat photos and videos takes: the library files they show, the space it
    frees and the posts, chats, elements and skills that lose them (the Media library's delete preview)."""
    return MediaImpact(**removal.everywhere_impact(db, current_user.id, data.attachment_ids))


@router.delete("/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_photo(
    attachment_id: UUID, current_user: CurrentUser, db: DbSession, everywhere: bool = False, force: bool = False,
) -> Response:
    """Delete a chat photo or video at once: its file, and from its chat when sent (409
    ``generation_in_progress`` while that chat's turn runs). Copies on posts stay; a library file it shows (an AI
    or edited one) stays in Media. ``everywhere``: that library file is deleted too, from Media and every post,
    element and skill using it — 409 ``asset_in_use`` (``post_ids``…) before anything is removed, unless
    ``force``."""
    if everywhere:
        await removal.delete_everywhere(db, current_user.id, attachment_id, force=force)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    await removal.delete_photo(db, current_user.id, attachment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{attachment_id}/attach", response_model=ChatPhotoAttachResponse)
# A server-side copy per call, like a library attach.
@limiter.limit("60/minute")
async def attach_chat_photo_to_post(
    request: Request, attachment_id: UUID, data: ChatPhotoAttachRequest, current_user: CurrentUser, db: DbSession,
) -> ChatPhotoAttachResponse:
    """Copy a photo of this chat onto one of its posts (``post_id``: the board
    post's id; ``part``: a thread's part, 422 ``part_out_of_range`` when it has none such): onto its saved draft, else its media shadow (made if none). 409
    ``generation_in_progress`` while the chat's turn runs; 422
    ``chat_photo_post_full`` past the network's photo limit (X and Bluesky 4,
    Threads 20, Instagram and Facebook 10). A post that went out (``closed``:
    published, or deleted from its network since) takes it on a new draft copying it,
    added to the chat's board (``new_post_id``); 409 ``saved_draft_gone`` when its
    draft is otherwise gone. ``draft_id`` (the Edit Post window): onto that very post, at
    ``segment_id`` / ``unplaced``, or 409 ``saved_draft_gone``. Answers the post's media and the
    new one's ``media_id``; ``added`` false when the photo was already on it."""
    window = post_attach.Window(data.draft_id, data.segment_id, data.unplaced) if data.draft_id else None
    return ChatPhotoAttachResponse(**await post_attach.attach_to_board_post(
        db, current_user, attachment_id, data.session_id, data.post_id, data.part, window,
    ))


@router.post("/{attachment_id}/replace", response_model=ChatPhotoReplaceResponse)
# A server-side copy per post, like an attach.
@limiter.limit("60/minute")
async def replace_with_chat_photo(
    request: Request, attachment_id: UUID, data: ChatPhotoReplaceRequest, current_user: CurrentUser, db: DbSession,
) -> ChatPhotoReplaceResponse:
    """Put a photo of this chat in place of another version of its image on the chat's posts (``post_ids``; none:
    every post holding one), keeping each one's part and position. Each post answers on its own: ``code``
    ``already_on_post``, ``no_version``, ``post_closed`` (it went out: never changed), ``post_gone`` or the attach's.
    409 with the first post's code when none could be changed; ``generation_in_progress`` while the chat's turn runs."""
    return ChatPhotoReplaceResponse(**await post_replace.replace_on_board(
        db, current_user, attachment_id, data.session_id, data.post_ids,
    ))
