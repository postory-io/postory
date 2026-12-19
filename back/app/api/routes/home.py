"""Authenticated HTTP adapter for the start page: its attention strip and its setup card."""

import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.schemas.home import HomeAttentionRead, HomeSetupRead
from app.services.home_dashboard.attention import attention_read
from app.services.home_dashboard.setup import setup_read

router = APIRouter(prefix="/home", tags=["home"])


@router.get("/attention", response_model=HomeAttentionRead)
def get_home_attention(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[Session, Depends(get_db)],
    connection_id: Annotated[
        Optional[uuid.UUID],
        Query(description="Scope the attention to this connected account."),
    ] = None,
) -> HomeAttentionRead:
    """What needs the user's attention: the keys, their counts and the roster.

    Sync (``def``) on purpose: the body is blocking SQLAlchemy start to finish,
    so FastAPI runs it on the threadpool rather than the event loop.

    ``connection_id`` scopes the keys to one account; the roster comes whole
    (only the fields a row reads), so the front can name every account.
    """
    return attention_read(db, current_user, connection_id)


@router.get("/setup", response_model=HomeSetupRead)
def get_home_setup(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[Session, Depends(get_db)],
) -> HomeSetupRead:
    """The facts the start page band picks its blocks by (its setup steps, the Studio uses made), each from real rows.

    Sync for the same reason as ``/attention``: blocking SQLAlchemy throughout.
    """
    return setup_read(db, current_user)
