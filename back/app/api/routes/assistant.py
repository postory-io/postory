"""Rate-limited HTTP adapter for the in-modal post assistant."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter, user_rate_key
from app.models.user import User
from app.schemas.assistant import AssistantEditRequest, AssistantEditResponse
from app.services import assistant_edit as edit_service

router = APIRouter(prefix="/assistant", tags=["assistant"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]
_EDIT_RATE_LIMIT = "20/minute"


async def _wait_for_disconnect(request: Request) -> bool:
    """True when the client leaves (the composer's Stop aborts the fetch).

    The body is read by then, so the next ASGI message is the disconnect. Awaited in
    a task for the request's life: ``Request.is_disconnected`` polls under a cancelled
    scope, which BaseHTTPMiddleware's wrapped receive never answers. A
    receive that fails proves nothing: False, and the edit settles as it would.
    """
    try:
        while (await request.receive())["type"] != "http.disconnect":
            pass
    except Exception:
        return False
    return True


@router.post("/edit", response_model=AssistantEditResponse)
@limiter.limit(_EDIT_RATE_LIMIT, key_func=user_rate_key)
async def assistant_edit(
    request: Request,
    req: AssistantEditRequest,
    current_user: CurrentUser,
    db: DbSession,
    background: BackgroundTasks,
) -> AssistantEditResponse:
    """Apply a quick edit; costs credits and records bounded audit evidence.

    A served edit's credit settlement and edit log run after the response.
    """
    watcher = asyncio.create_task(_wait_for_disconnect(request))
    try:
        return await edit_service.assistant_edit(
            req, current_user, db, background,
            received_at=getattr(request.state, "received_at", None),
            disconnect=watcher,
        )
    finally:
        watcher.cancel()
