"""AI images (``/api/images``): the dialog's models, generate, and the poll.

Login session only; thin handlers over ``services/images/jobs.py``. A refusal
before any provider call answers ``{"detail": {"code": …}}`` (the web words the
code); a shortfall is the standard ``credit_limit`` 429.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.api.routes.media import _media_to_response
from app.database import get_db
from app.middleware.rate_limit import limiter, user_rate_key
from app.models.image_generation import ImageGeneration
from app.models.user import User
from app.schemas.images import (
    GenerateImageRequest,
    ImageChatPhoto,
    ImageGenerationResponse,
    ImageModelResponse,
    ImageModelsResponse,
    ImageReference,
    ImageResolutionResponse,
)
from app.services import elements
from app.services.chat_attachments import element_photos
from app.services.images import jobs
from app.services.images.models import ASPECTS, IMAGE_MODELS, MATCH_CANDIDATES, PROMPT_MAX, default_model_id
from app.services.images.references import LIBRARY

router = APIRouter(prefix="/images", tags=["images"])

#: Generations one account may start per hour (the request bucket; the service also
#: counts the account's starts by every path, ``jobs.HOURLY_LIMIT``).
IMAGE_GENERATE_RATE_LIMIT = "30/hour"

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _response(db: Session, row: ImageGeneration) -> ImageGenerationResponse:
    media = jobs.media_of(db, row)
    photo = jobs.chat_photo_of(db, row)
    asset = jobs.asset_of(db, row) if row.to_library else None
    return ImageGenerationResponse(
        id=row.id,
        status=row.status,
        error_code=row.error_code,
        post_id=row.post_id,
        model=row.model,
        aspect=row.aspect,
        resolution=row.resolution,
        prompt=row.prompt,
        price_credits=float(row.price_credits),
        credits_charged=float(row.credits_charged or 0),
        media=_media_to_response(media) if media is not None else None,
        asset_id=asset.id if asset is not None else None,
        asset_url=asset.public_url if asset is not None else None,
        created_at=row.created_at,
        # A library file (an AI app's Elements image) is none of the dialog's own kinds.
        references=[ImageReference(**r) for r in row.references or [] if r.get("kind") != LIBRARY],
        replace_media_id=row.replace_media_id,
        session_id=row.session_id,
        chat_attachment_id=row.chat_attachment_id,
        chat_photo=ImageChatPhoto(id=photo.id, url=photo.public_url, width=photo.width, height=photo.height)
        if photo is not None else None,
        sent_prompt=row.sent_prompt,
    )


@router.get("/models", response_model=ImageModelsResponse)
def list_image_models(current_user: CurrentUser) -> ImageModelsResponse:
    """The models the dialog offers, each with its tiers and most credits per image."""
    return ImageModelsResponse(
        models=[
            ImageModelResponse(
                id=m.id, label=m.label, price_credits=m.price_credits,
                price_credits_with_photos=m.price_credits_with_photos, max_references=m.max_references,
                match_aspects=list(m.match_aspects),
                resolutions=[
                    ImageResolutionResponse(
                        id=r.id, side=r.side, price_credits=m.tier_price(r, 0),
                        price_credits_with_photos=m.tier_price(r, 1),
                    )
                    for r in m.resolutions
                ],
                default_resolution=m.default_resolution,
                subscription=m.subscription,
            )
            for m in IMAGE_MODELS.values()
        ],
        default_model=default_model_id(),
        aspects=list(ASPECTS),
        match_aspects=list(MATCH_CANDIDATES),
        prompt_max=PROMPT_MAX,
    )


@router.post("/generate", response_model=ImageGenerationResponse, status_code=status.HTTP_202_ACCEPTED)
# A paid model call per request; a person presses Generate a few times a minute.
# Keyed on the account: people behind one NAT never share a bucket, and a fresh IP
# never buys a fresh one. Over it, the 429 carries ``retry_after`` (app/main.py).
@limiter.limit(IMAGE_GENERATE_RATE_LIMIT, key_func=user_rate_key)
def generate_image(
    request: Request,
    response: Response,
    body: GenerateImageRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ImageGenerationResponse:
    """Start one generation, or ``variants`` of them (or answer the ones this idempotency key made)."""
    keys = jobs.variant_keys(body.idempotency_key, body.variants)
    existing = jobs.by_key(db, current_user.id, body.idempotency_key)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _response(db, existing).model_copy(update={"variant_ids": [
            r.id for r in (jobs.by_key(db, current_user.id, k) for k in keys) if r is not None]})
    skill_ids, guidance = _skills(db, current_user.id, body.skill_ids)
    found = element_photos.for_library_image(db, current_user.id, body.prompt, body.references)
    started = jobs.request_variants(
        db,
        current_user,
        body.variants,
        post_id=body.post_id,
        segment_id=body.segment_id,
        unplaced=body.unplaced,
        target=body.target,
        folder_id=body.folder_id,
        prompt=found.prompt,
        model_id=body.model,
        aspect=body.aspect,
        resolution=body.resolution,
        idempotency_key=body.idempotency_key,
        references=found.references,
        match=found.match,
        replace_media_id=body.replace_media_id,
    )
    row, created = started[0]
    if created and found.items:
        elements.stamp_used(found.items)
        from app.services.videos.element_refs import capture_used

        capture_used(current_user.id, found.items, "image", row.id)  # element_used
    for each, made in started:
        if not made:
            continue
        from app.tasks.images import generate_image as task

        try:
            # The window's words are an ask, not a finished prompt: the worker writes the prompt
            # from them and the post, the part's unsaved text with it.
            # The skills' text goes to the image model after the prompt, never stored with it; the
            # worker stamps them used as it calls the provider (as MCP's ``generate_image``).
            # No skill named: the worker picks those that fit, as a chat turn does.
            task.delay(str(each.id), source=body.source, write_prompt=True, post_text=body.post_text,
                       **({"guidance": guidance, "skill_ids": skill_ids} if guidance else {}),
                       **({} if skill_ids else {"auto_skills": True}))
        except Exception:
            jobs.mark_failed(db, each.id, "internal_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "queue_unavailable"}
            ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return _response(db, row).model_copy(update={"variant_ids": [r.id for r, _ in started]})


def _skills(db: Session, user_id: UUID, ids: list[UUID]) -> tuple[list[str], str]:
    """``(ids, guidance)`` of the request's skills: each the user's, on, of an image kind
    (``skill_ops.find``'s refusals as MCP's ``generate_image`` gives them, coded), and the
    image model's text for them (``skill_ops.image_guidance``); ``([], "")`` with none."""
    from app.mcp import skill_ops
    from app.mcp.errors import McpFailure

    wanted = list(dict.fromkeys(str(i) for i in ids))
    for skill_id in wanted:
        try:
            skill_ops.find(db, user_id, skill_id, skill_ops.IMAGE_KINDS)
        except McpFailure as exc:
            code = exc.code if exc.code in ("not_found", "invalid_argument") else "invalid_argument"
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND if code == "not_found" else 422,
                detail={"code": code, "skill_id": skill_id},
            ) from None
    return wanted, skill_ops.image_guidance(db, user_id, wanted)


@router.get("/generations/{generation_id}", response_model=ImageGenerationResponse)
def get_image_generation(
    generation_id: UUID, current_user: CurrentUser, db: DbSession,
) -> ImageGenerationResponse:
    """One generation, polled by the dialog until it is done."""
    return _response(db, jobs.get_generation(db, current_user.id, generation_id))
