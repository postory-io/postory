"""``POST /api/accounts/{id}/voice/refresh`` — the paid "Refresh writing profile".

One voice-profile rebuild, through the refresh core's paid run
(``account_voice.start_voice_refresh``): the hold is taken before the response, the
model call runs after it, and the run lands charged only when a profile was built.
A click while one is live returns that run. No credits → the global ``credit_limit``
429 (``main.limit_exceeded_handler``), which opens the buy-credits dialog.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.connectors import VoiceRefreshResponse
from app.services import account_voice

router = APIRouter(prefix="/accounts", tags=["Connectors"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/{connection_id}/voice/refresh", response_model=VoiceRefreshResponse, status_code=202)
def refresh_voice(
    connection_id: UUID,
    background: BackgroundTasks,
    current_user: CurrentUser,
    db: DbSession,
) -> VoiceRefreshResponse:
    """Start (or join) the 1-credit voice-profile rebuild of the caller's account."""
    from app.services.x_data import runs
    from app.services.x_data.refresh import RefreshNotSupported

    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == current_user.id)
        .first()
    )
    if connection is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    from app.services.x_data.voice import VOICE_MIN_POSTS

    try:
        run = account_voice.start_voice_refresh(db, connection, current_user)
    except account_voice.VoiceNeedsPosts:
        # The account page offers no refresh under the minimum; an API call gets the same answer.
        raise HTTPException(
            status_code=400,
            detail={"code": "voice_needs_posts", "message": f"Needs at least {VOICE_MIN_POSTS} posts to build a writing profile."},
        )
    except runs.ActiveRunConflict:
        raise HTTPException(
            status_code=409,
            detail={"code": "refresh_active", "message": "This account's data is refreshing. Try again in a minute."},
        )
    except RefreshNotSupported:
        raise HTTPException(
            status_code=400,
            detail={"code": "refresh_not_supported", "message": "This network has no posts to build a writing profile from."},
        )
    except runs.XUserIdMissing:
        raise HTTPException(
            status_code=400,
            detail={"code": "platform_user_id_missing", "message": "Reconnect this account to refresh its writing profile."},
        )
    if run.status == "pending":
        background.add_task(account_voice.execute_voice_run, run.id)
    return VoiceRefreshResponse(run_id=run.id, status=run.status)
