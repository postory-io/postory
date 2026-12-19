"""The Studio chat list (the rail) and a chat's rename."""

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.studio import (
    PaginatedStudioProjectsResponse,
    RenameStudioProjectRequest,
    StudioProjectRenameResponse,
)
from app.services import studio_projects
from app.services.adk_session import session_exists
from app.services.session_edit_lease import async_session_edit_lease

router = APIRouter(prefix="/studio", tags=["Studio"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Studio project not found")


@router.get("/projects", response_model=PaginatedStudioProjectsResponse)
def list_projects(
    current_user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None, max_length=1000),
    search: Optional[str] = Query(default=None, max_length=200),
) -> PaginatedStudioProjectsResponse:
    try:
        projects, next_cursor, has_more = studio_projects.list_studio_projects(
            db,
            current_user.id,
            limit=limit,
            cursor=cursor,
            search=search,
        )
    except studio_projects.InvalidStudioCursor:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Studio project cursor",
        ) from None
    return PaginatedStudioProjectsResponse(
        projects=projects, next_cursor=next_cursor, has_more=has_more
    )


@router.patch(
    "/ai-projects/{session_id}/title", response_model=StudioProjectRenameResponse
)
async def rename_ai_project(
    session_id: UUID,
    data: RenameStudioProjectRequest,
    current_user: CurrentUser,
) -> StudioProjectRenameResponse:
    if not await session_exists(current_user.id, str(session_id)):
        raise _not_found()
    try:
        async with async_session_edit_lease(current_user.id, str(session_id)) as token:
            await studio_projects.rename_ai_project(
                current_user.id, session_id, data.title, edit_lease_token=token
            )
    except studio_projects.StudioProjectNotFound:
        raise _not_found() from None
    return StudioProjectRenameResponse(id=session_id, type="ai", title=data.title)
