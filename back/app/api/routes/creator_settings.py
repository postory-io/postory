from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.creator_settings import (
    AgentPreferences,
    CreatorSettingsResponse,
    CreatorSettingsUpdate,
)
from app.services.creator_settings import get_agent_preferences, update_agent_preferences

router = APIRouter(prefix="/creator-settings", tags=["Creator Settings"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=CreatorSettingsResponse)
def get_settings(current_user: CurrentUser, db: DbSession):
    """Get the current user's creator settings."""
    prefs = get_agent_preferences(db, current_user)
    return CreatorSettingsResponse(agent_preferences=AgentPreferences(**prefs))


@router.put("", response_model=CreatorSettingsResponse)
def update_settings(
    data: CreatorSettingsUpdate,
    current_user: CurrentUser,
    db: DbSession,
):
    """Update the current user's creator settings."""
    prefs = update_agent_preferences(db, current_user, data.agent_preferences.model_dump(exclude_unset=True))
    return CreatorSettingsResponse(agent_preferences=AgentPreferences(**prefs))
