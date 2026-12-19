"""Delete a published post from its platform — the web's confirm dialog —
and edit its text there (``edit_published``, Facebook first).

Login session only (``get_current_active_user`` refuses API keys and MCP
tokens): these are the web dialog's routes. The same writers run for
``/api/v1/posts/{post_id}/edit-on-network`` and ``…/delete-from-network`` and
MCP's ``edit_published_post``; the delete is never MCP's.
Thin handlers over ``services/publish/platform_delete.py`` and
``platform_edit.py``.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.services.networks.base import CapState
from app.services.publish import platform_delete as service
from app.services.publish import platform_edit

router = APIRouter(prefix="/posts", tags=["Posts"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class PlatformDeleteRequest(BaseModel):
    """What the user confirmed in the dialog: the ticked deliveries (``delivery_ids``)
    or, from an older client, whole accounts (``connection_ids``); only those go."""

    connection_ids: list[UUID] = Field(default_factory=list, max_length=50)
    delivery_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _names_something(self) -> "PlatformDeleteRequest":
        if not self.connection_ids and not self.delivery_ids:
            raise ValueError("Name the deliveries or accounts to delete from")
        return self


class PlatformDeliveryResponse(BaseModel):
    delivery_kind: Literal["scheduled", "direct"]
    delivery_id: str
    connection_id: Optional[str] = None
    platform: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    # Whether this account may delete there (Threads: not_available_yet).
    capability: CapState
    status: Literal["published", "partly_deleted", "deleted", "in_flight"]
    parts_total: int
    parts_deleted: int
    # Why the last attempt stopped (networks/deletion.FAILURE_CODES); None when fine.
    failure_code: Optional[Literal["auth", "rate_limited", "forbidden", "not_deleted", "platform_error"]] = None
    # Whether this account may edit the live post's text (Facebook); None where not read (a delete's answer).
    edit_capability: Optional[CapState] = None
    # Part 1's text as it went out; None where not read.
    text: Optional[str] = None


class PlatformEditRequest(BaseModel):
    """The delivery the user edits and part 1's new text."""

    delivery_id: UUID
    text: str = Field(min_length=1, max_length=70000)


class PlatformDeletionsResponse(BaseModel):
    deliveries: list[PlatformDeliveryResponse]


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")


@router.get("/{post_id}/platform-deletions", response_model=PlatformDeletionsResponse)
def get_platform_deletions(post_id: UUID, current_user: CurrentUser, db: DbSession) -> PlatformDeletionsResponse:
    """The post's published deliveries: whether each may be deleted from its platform (how far it got)
    or edited there, with part 1's text as it went out."""
    try:
        items = platform_edit.platform_edit_state(db, current_user, post_id)
    except service.PostNotFound:
        raise _not_found()
    return PlatformDeletionsResponse(deliveries=items)


@router.post("/{post_id}/delete-from-platform", response_model=PlatformDeletionsResponse)
@limiter.limit("20/minute")
async def delete_from_platform(
    request: Request, post_id: UUID, body: PlatformDeleteRequest, current_user: CurrentUser, db: DbSession,
) -> PlatformDeletionsResponse:
    """Delete the post from the named accounts' platforms, newest part first. Cannot be undone."""
    try:
        items = await service.request_platform_delete(
            db, current_user, post_id, body.connection_ids, body.delivery_ids,
        )
    except service.PostNotFound:
        raise _not_found()
    return PlatformDeletionsResponse(deliveries=items)


@router.post("/{post_id}/edit-on-platform", response_model=PlatformDeliveryResponse)
@limiter.limit("20/minute")
async def edit_on_platform(
    request: Request, post_id: UUID, body: PlatformEditRequest, current_user: CurrentUser, db: DbSession,
) -> PlatformDeliveryResponse:
    """Replace part 1's text of one published delivery on its platform; Postory's copy follows."""
    try:
        item = await platform_edit.request_platform_edit(db, current_user, post_id, body.delivery_id, body.text)
    except (service.PostNotFound, platform_edit.DeliveryNotFound):
        raise _not_found()
    return PlatformDeliveryResponse(**item)
