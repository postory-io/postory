"""The owner's controls for a chat's public link.

Login session only, and the chat's owner only: a viewer who can open another user's chat can
never make it public (404, as for anyone). Thin handlers over ``services/chat_share_links.py``;
the public read is ``public_chat.py``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.shared_chat import ChatShareLinkResponse, ChatShareLinkStateResponse
from app.services import chat_share_links as service
from app.services.adk_session import get_session
from app.services.adk_session_queries import has_user_message
from app.services.coded_http_error import CHAT_EMPTY, CodedHTTPException
from app.services.loop_safe_locks import run_off_loop
from app.services.shared_chat_view import is_shareable

router = APIRouter(prefix="/sessions", tags=["Sessions"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


async def _own_chat(user: User, session_id: str) -> None:
    session = await get_session(user.id, session_id, with_events=False)
    if session is None or not is_shareable(session.state):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")


def _response(link) -> ChatShareLinkResponse:
    return ChatShareLinkResponse(url=service.share_url(link.token), created_at=link.created_at)


@router.get("/{session_id}/share-link", response_model=ChatShareLinkStateResponse)
async def get_chat_share_link(session_id: str, current_user: CurrentUser, db: DbSession) -> ChatShareLinkStateResponse:
    """The chat's live public link, if it is public."""
    await _own_chat(current_user, session_id)
    link = await run_off_loop(service.live_link, db, current_user.id, session_id)
    return ChatShareLinkStateResponse(link=_response(link) if link is not None else None)


@router.post("/{session_id}/share-link", response_model=ChatShareLinkResponse)
async def create_chat_share_link(session_id: str, current_user: CurrentUser, db: DbSession) -> ChatShareLinkResponse:
    """Make the chat public; its existing link when it already is."""
    await _own_chat(current_user, session_id)
    if not await has_user_message(current_user.id, session_id):
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This chat is empty. Send a message first.", code=CHAT_EMPTY,
        )
    return _response(await run_off_loop(service.create_link, db, current_user.id, session_id))


@router.delete("/{session_id}/share-link", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_chat_share_link(session_id: str, current_user: CurrentUser, db: DbSession) -> Response:
    """Make the chat private: its public URL answers 404 from now on."""
    await _own_chat(current_user, session_id)
    await run_off_loop(service.revoke_link, db, current_user.id, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
