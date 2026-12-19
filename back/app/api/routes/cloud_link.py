"""``/api/cloud-link``: this copy linked to its user's account on Postory Cloud (the open edition alone).

Browser-only: the key is pasted by the person it belongs to. What the link gives (the accounts, AI) the chat,
MCP and the API use like the copy's own.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter, user_rate_key
from app.models.user import User
from app.schemas.cloud_link import CloudChoices, CloudKey, CloudLinkView
from app.services.cloud_link import link

ActiveUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

router = APIRouter(prefix="/cloud-link", tags=["Postory Cloud"])


@router.get("", response_model=CloudLinkView)
def read_link(user: ActiveUser, db: DbSession) -> dict:
    return link.view(db, user)


@router.post("", response_model=CloudLinkView)
@limiter.limit("20/minute", key_func=user_rate_key)
def make_link(request: Request, data: CloudKey, user: ActiveUser, db: DbSession) -> dict:
    link.connect(db, user, data.key)
    return link.view(db, user)


@router.patch("", response_model=CloudLinkView)
def choose(data: CloudChoices, user: ActiveUser, db: DbSession) -> dict:
    link.choose(db, user, use_ai=data.use_ai, sync_content=data.sync_content)
    return link.view(db, user)


@router.post("/sync", response_model=CloudLinkView)
@limiter.limit("20/minute", key_func=user_rate_key)
def sync_now(request: Request, user: ActiveUser, db: DbSession) -> dict:
    link.sync_now(db, user)
    return link.view(db, user)


@router.delete("", status_code=204)
def end_link(user: ActiveUser, db: DbSession) -> None:
    link.disconnect(db, user)
