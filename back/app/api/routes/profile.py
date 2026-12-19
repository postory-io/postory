"""The signed-in user's photo. Beside ``/api/auth/profile`` (name, language), not under it: nginx
holds ``/api/auth/`` to 32 KB bodies and ten requests a minute, for sign-in."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter, user_rate_key
from app.models.user import User
from app.schemas.auth import AvatarUploadRequest, UserResponse
from app.services import user_avatar

router = APIRouter(prefix="/profile", tags=["Profile"])
DbSession = Annotated[Session, Depends(get_db)]
ActiveUser = Annotated[User, Depends(get_current_active_user)]


@router.put("/avatar", response_model=UserResponse, summary="Upload the user's photo")
@limiter.limit("20/minute", key_func=user_rate_key)
def put_avatar(request: Request, data: AvatarUploadRequest, current_user: ActiveUser, db: DbSession) -> User:
    """Replace the user's photo: cut to its centre square, kept without metadata."""
    return user_avatar.set_avatar(db, current_user, data.image)


@router.delete("/avatar", response_model=UserResponse, summary="Remove the user's photo")
def delete_avatar(current_user: ActiveUser, db: DbSession) -> User:
    """Remove the photo the user uploaded."""
    return user_avatar.remove_avatar(db, current_user)
