"""Put an image on a background: the app's routes over ``services/backdrops``. Login session only,
but the ready-made backgrounds, which are the same pictures for everyone."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.api.routes.media_library import _counted
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.backdrop import BackdropRequest, BackdropResult, BackdropState
from app.services.backdrops import presets, service

router = APIRouter(tags=["Media"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("/media-library/backdrop", response_model=BackdropResult)
# Decodes and draws two images (a second or two of CPU): bounded.
@limiter.limit("30/minute")
def put_image_on_background(
    request: Request, data: BackdropRequest, current_user: CurrentUser, db: DbSession,
) -> BackdropResult:
    """Your image on a background, saved in Media beside the original, which is not changed. On an image
    already on a background it starts from its original, and a setting left out keeps its present value;
    ``background`` "none" answers the original. No AI and no credits. 404 ``image_not_found``,
    ``background_not_found``; 409 ``original_gone``, ``background_gone``; 422 ``background_required``,
    ``background_which`` (with ``images``), ``image_animated``, ``image_unreadable``, ``image_too_large``,
    ``background_unreadable``; the upload quota and the library's room as an upload."""
    try:
        done = service.put_on_background(db, current_user, data.image_id, data.model_dump(exclude={"image_id"}))
    except service.BackdropRefused as exc:
        raise service.http_refusal(exc) from None
    shown = _counted(db, done.asset, duplicate=done.duplicate)
    return BackdropResult(**shown.model_dump(), backdrop=service.recipe_response(db, current_user.id, done.asset))


@router.get("/media-library/backdrop/{image_id}", response_model=BackdropState)
def read_backdrop(image_id: UUID, current_user: CurrentUser, db: DbSession) -> BackdropState:
    """What the "Put on a background" window opens with: the image that goes on a background (a framed
    image's original; none when it was deleted) and, for a framed image, its background and settings."""
    try:
        return BackdropState(**service.describe(db, current_user, image_id))
    except service.BackdropRefused as exc:
        raise service.http_refusal(exc) from None


@router.get(
    "/media-library/backdrop-presets/{name}.jpg", response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}, "description": "The background."}},
)
def backdrop_preset(name: str) -> Response:
    """One of the ready-made backgrounds; public, the same for everyone."""
    if name not in presets.NAMES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Background not found.")
    return Response(content=presets.read(name), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=604800"})
