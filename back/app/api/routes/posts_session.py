"""HTTP adapters for Studio post shadows, saved drafts and customization."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.post import CreatePostFromSessionRequest, CustomizePostRequest
from app.schemas.session import CreateSessionResponse
from app.schemas.session_post import CreateSessionShadowRequest
from app.services.adk_session import session_exists
from app.services.session_edit_lease import async_session_edit_lease
from app.services.sessions import post_shadow_create, post_from_session, post_customize

router = APIRouter(prefix="/posts", tags=["Posts"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


async def _shadow_edit_token(data: CreateSessionShadowRequest, current_user: CurrentUser):
    if not await session_exists(current_user.id, data.session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, data.session_id) as token:
        yield token


ShadowEditToken = Annotated[str, Depends(_shadow_edit_token)]


async def _from_session_edit_token(data: CreatePostFromSessionRequest, current_user: CurrentUser):
    if not await session_exists(current_user.id, data.session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    async with async_session_edit_lease(current_user.id, data.session_id) as token:
        yield token


FromSessionEditToken = Annotated[str, Depends(_from_session_edit_token)]


@router.post("/session-shadow", status_code=status.HTTP_201_CREATED)
async def create_session_shadow(
    data: CreateSessionShadowRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: ShadowEditToken,
) -> dict:
    """Create a shadow DB post for a session post to enable media uploads."""
    return await post_shadow_create.create_session_shadow(data, current_user, db, edit_lease_token)


@router.post("/from-session", response_model=dict)
async def create_post_from_session(
    data: CreatePostFromSessionRequest,
    current_user: CurrentUser,
    db: DbSession,
    edit_lease_token: FromSessionEditToken,
) -> dict:
    """Save a session post as its draft (once; a later save updates that draft)."""
    return await post_from_session.create_post_from_session(data, current_user, db, edit_lease_token)


@router.post("/customize", response_model=CreateSessionResponse)
async def customize_post(
    data: CustomizePostRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> CreateSessionResponse:
    """Create a new session from a post with the content pre-loaded."""
    return await post_customize.customize_post(data, current_user, db)
