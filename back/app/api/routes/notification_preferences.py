from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.config import settings
from app.database import get_db
from app.models.user import User
from app.schemas.notification_preferences import (
    NotificationPreferencesResponse,
    NotificationPreferencesUpdate,
)
from app.services.email_preferences import (
    apply_preference_updates,
    ensure_preferences,
)

router = APIRouter(prefix="/notification-preferences", tags=["Notification Preferences"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=NotificationPreferencesResponse)
def get_notification_preferences(
    current_user: CurrentUser, db: DbSession
) -> NotificationPreferencesResponse:
    """Get the current user's notification preferences."""
    prefs = ensure_preferences(db, current_user.id)
    db.commit()
    db.refresh(prefs)

    return _answer(prefs)


@router.put("", response_model=NotificationPreferencesResponse)
def update_notification_preferences(
    data: NotificationPreferencesUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> NotificationPreferencesResponse:
    """Update the current user's notification preferences."""
    prefs = ensure_preferences(db, current_user.id)
    update_data = data.model_dump(exclude_unset=True, exclude_none=True)
    apply_preference_updates(db, prefs, update_data, source="settings")

    db.commit()
    db.refresh(prefs)
    return _answer(prefs)


def _answer(prefs) -> NotificationPreferencesResponse:
    answer = NotificationPreferencesResponse.model_validate(prefs)
    answer.mail_available = settings.sends_letters
    return answer
