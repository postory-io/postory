"""Elements routes: a user's saved texts and images."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.element import Element
from app.models.user import User
from app.schemas.element import (
    ElementResponse,
    ElementsListResponse,
    CreateElementRequest,
    UpdateElementRequest,
)
from app.services import elements as service
from app.services.coded_http_error import CodedHTTPException
from app.services.plan_limits import plan_features

router = APIRouter(prefix="/elements", tags=["Elements"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _refusal(exc: service.ElementRefused) -> CodedHTTPException:
    if isinstance(exc, service.ElementSlugTaken):
        return CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An element with this slug already exists",
            code=service.ELEMENT_SLUG_TAKEN,
        )
    if isinstance(exc, service.ElementSlugTakenByConnector):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A connector already uses this slug",
            code=service.ELEMENT_SLUG_TAKEN_BY_CONNECTOR,
            fields={"slug": exc.slug},
        )
    if isinstance(exc, service.ElementLimitReached):
        return CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum of {service.MAX_ELEMENTS_PER_USER} elements allowed",
            code=service.ELEMENT_LIMIT_REACHED,
            fields={"limit": service.MAX_ELEMENTS_PER_USER},
        )
    if isinstance(exc, service.ElementAssetUnavailable):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="That file is not in your media library",
            code=service.ELEMENT_ASSET_UNAVAILABLE,
            fields={"asset_ids": exc.asset_ids},
        )
    if isinstance(exc, service.ElementCategoryRequired):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pick a category for an element with files",
            code=service.ELEMENT_CATEGORY_REQUIRED,
        )
    if isinstance(exc, service.ElementVideoNotAllowed):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A character, prop or location takes photos only",
            code=service.ELEMENT_VIDEO_NOT_ALLOWED,
            fields={"category": exc.category},
        )
    if isinstance(exc, service.ElementAudioNotAllowed):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only a voice keeps audio",
            code=service.ELEMENT_AUDIO_NOT_ALLOWED,
        )
    if isinstance(exc, service.ElementVoiceSample):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
            code=service.ELEMENT_VOICE_SAMPLE,
        )
    if isinstance(exc, service.ElementLinkInvalid):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
            code=service.ELEMENT_LINK_INVALID,
            fields={"field": exc.field, "ref": exc.ref},
        )
    if isinstance(exc, service.ElementEmpty):
        return CodedHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Add a text or an image",
            code=service.ELEMENT_EMPTY,
        )
    return CodedHTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Element not found", code=service.ELEMENT_NOT_FOUND
    )


def _answer(db: Session, item: Element) -> ElementResponse:
    return service.responses(db, item.user_id, [item])[0]


@router.get("", response_model=ElementsListResponse)
def list_items(current_user: CurrentUser, db: DbSession) -> ElementsListResponse:
    """The user's elements in order. An image whose file was deleted is
    `available: false` with no `url`."""
    items = service.list_elements(db, current_user.id)
    return ElementsListResponse(
        items=service.responses(db, current_user.id, items), limit=plan_features.cap(current_user, "elements")
    )


@router.post("", response_model=ElementResponse, status_code=status.HTTP_201_CREATED)
def create(data: CreateElementRequest, current_user: CurrentUser, db: DbSession) -> ElementResponse:
    """Create an element: a text, up to 4 library images or videos, or both, and its category
    (`text` when left out with no files; required with files). Max 100 per user; the slug is
    derived from the name when left out."""
    try:
        return _answer(db, service.create_element(db, current_user.id, data))
    except service.ElementRefused as exc:
        raise _refusal(exc) from exc


@router.put("/{item_id}", response_model=ElementResponse)
def update(
    item_id: UUID, data: UpdateElementRequest, current_user: CurrentUser, db: DbSession
) -> ElementResponse:
    """Change an item; a field left out stays as it is. `asset_ids` replaces the images:
    one the item already holds may stay even after its file was deleted. `voice` `""` unlinks
    a character's voice; `locations`, `props` and `characters` replace the links."""
    try:
        return _answer(db, service.update_element(db, current_user.id, item_id, data))
    except service.ElementRefused as exc:
        raise _refusal(exc) from exc


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(item_id: UUID, current_user: CurrentUser, db: DbSession) -> None:
    """Delete an item; its images stay in the media library."""
    try:
        service.delete_element(db, current_user.id, item_id)
    except service.ElementRefused as exc:
        raise _refusal(exc) from exc
