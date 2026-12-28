"""AI videos (``/api/videos``): the dialog's models, generate, and the poll.

Login session only; thin handlers over ``services/videos/jobs.py``. A refusal before
any provider call answers ``{"detail": {"code": …}}`` (the web words the code);
a shortfall is the standard ``credit_limit`` 429; the hourly and running limits
are 429 ``rate_limited`` (with ``retry_after``) / ``too_many_running``.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated, Callable, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter, user_rate_key
from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.schemas.videos import (
    GenerateVideoRequest,
    RefitVideoPromptRequest,
    RefitVideoPromptResponse,
    ChangeOptionsRequest,
    ChangeOptionsResponse,
    UpscaleOptionsRequest,
    UpscaleOptionsResponse,
    UpscaleVideoRequest,
    VideoAudioUsed,
    VideoFrameRef,
    VideoGenerationResponse,
    VideoGenerationsResponse,
    VideoModelsResponse,
    VideoQuotePhoto,
    VideoQuoteResponse,
    VideoReferenceUsed,
    VideoResult,
    VideoSkillUsed,
)
from app.services.videos import jobs
from app.services.videos.models import catalogue, expected_seconds

router = APIRouter(prefix="/videos", tags=["videos"])

#: A fast-model call per changed reference on an offer card's Edit, not charged.
VIDEO_REFIT_RATE_LIMIT = "20/minute"

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _frame(ref: Optional[dict]) -> Optional[VideoFrameRef]:
    return VideoFrameRef(kind=ref["kind"], id=ref["id"]) if ref else None


def _response(db: Session, row: VideoGeneration) -> VideoGenerationResponse:
    from app.api.routes.media import _media_to_response

    asset = jobs.asset_of(db, row)
    media = jobs.media_of(db, row)
    return VideoGenerationResponse(
        id=row.id, status=row.status, error_code=row.error_code, model=row.model,
        prompt=row.prompt or "", sent_prompt=row.sent_prompt,
        aspect=row.aspect, duration_s=row.duration_s, resolution=row.resolution, sound=row.sound,
        target=row.target, folder_id=row.folder_id,
        start_frame=_frame(row.start_ref), end_frame=_frame(row.end_ref),
        reference_videos=[VideoReferenceUsed(**r) for r in row.reference_videos or [] if r.get("seconds") is not None],
        reference_photos=[VideoFrameRef(kind=r["kind"], id=r["id"]) for r in row.reference_photos or []
                          if isinstance(r, dict)],
        reference_audios=[VideoAudioUsed(**r) for r in row.reference_audios or []
                          if isinstance(r, dict) and r.get("seconds") is not None],
        skills=[VideoSkillUsed(id=s["id"], slug=s.get("slug") or "", name=s.get("name") or "", auto=bool(s.get("auto")))
                for s in row.skills or []],
        price_credits=float(row.price_credits), credits_charged=float(row.credits_charged or 0),
        post_id=row.post_id, segment_id=row.target_segment_id, target_unplaced=bool(row.target_unplaced),
        replace_media_id=row.replace_media_id, placed=row.placed, place_reason=row.place_reason,
        media_id=row.media_id, asset_id=row.asset_id,
        media=_media_to_response(media) if media is not None else None,
        video=VideoResult(
            asset_id=asset.id, url=asset.public_url, poster_url=None, mime_type=asset.mime_type,
            file_size=asset.file_size, width=asset.width, height=asset.height,
            duration_seconds=asset.duration_seconds,
        ) if asset is not None else None,
        session_id=row.session_id, offer_id=row.offer_id, chat_attachment_id=row.chat_attachment_id,
        created_at=row.created_at, finished_at=row.finished_at,
        expected_seconds=expected_seconds(row.model, row.duration_s, row.resolution),
    )


@router.get("/models", response_model=VideoModelsResponse)
def list_video_models(current_user: CurrentUser) -> VideoModelsResponse:
    """The models the dialog offers with each choice's price, the defaults."""
    return VideoModelsResponse(**catalogue())


@router.post("/quote", response_model=VideoQuoteResponse)
def quote_video(body: GenerateVideoRequest, current_user: CurrentUser, db: DbSession) -> VideoQuoteResponse:
    """The set a Generate of this request would send and its price: the request's own references,
    then the files of the ``@slug`` elements its words and skills name, within the model's limits, none beside a
    frame; the left out named. The Generate video window shows it and sends it back as it is
    (``element_references`` off). Nothing written or charged; the same coded refusals as ``/generate``."""
    from app.models.media_asset import MediaAsset
    from app.services.images import references as image_refs

    r = jobs.resolve_request(
        db, current_user, model=body.model, prompt=body.prompt,
        aspect=body.aspect, duration_s=body.duration_s, resolution=body.resolution, sound=body.sound,
        start_ref=body.start_frame.model_dump(mode="json") if body.start_frame else None,
        end_ref=body.end_frame.model_dump(mode="json") if body.end_frame else None,
        target=body.target, post_id=body.post_id, segment_id=body.segment_id,
        target_unplaced=body.target_unplaced, session_id=body.session_id, folder_id=body.folder_id,
        replace_media_id=body.replace_media_id, skill_ids=body.skill_ids,
        reference_videos=[v.model_dump(mode="json") for v in body.reference_videos],
        reference_photos=[p.model_dump(mode="json") for p in body.reference_photos],
        reference_audios=[a.model_dump(mode="json") for a in body.reference_audios],
        element_references=body.element_references, prompt_as_is=body.prompt_as_is,
        continue_video=body.continue_video.model_dump(mode="json") if body.continue_video else None,
    )
    library = [p.id for p in r.photos if p.kind == image_refs.LIBRARY]
    urls = ({a.id: a.public_url for a in db.query(MediaAsset).filter(
        MediaAsset.user_id == current_user.id, MediaAsset.id.in_(library))} if library else {})
    return VideoQuoteResponse(
        model=r.model.id, price_credits=float(r.price),
        reference_photos=[VideoQuotePhoto(kind=p.kind, id=p.id, url=urls.get(p.id)) for p in r.photos],
        reference_videos=[VideoReferenceUsed(**c.as_json()) for c in r.clips],
        reference_audios=[VideoAudioUsed(**a.as_json()) for a in r.audios],
        element_map=r.element_map, left_out=r.left_out,
        max_reference_photos=r.model.max_reference_photos if r.model.takes_reference_photos else 0,
    )


@router.post("/refit-prompt", response_model=RefitVideoPromptResponse)
@limiter.limit(VIDEO_REFIT_RATE_LIMIT, key_func=user_rate_key)
def refit_video_prompt(
    request: Request, response: Response, body: RefitVideoPromptRequest, current_user: CurrentUser, db: DbSession,
) -> RefitVideoPromptResponse:
    """A chat offer card's Edit changed the clip's references: the set checked as its Generate would
    check it (the same coded refusals) and the finished prompt rewritten where the change touches it
    (``videos.prompt_refit``). Nothing stored or charged; Generate sends both as they are."""
    from app.services.videos import prompt_refit

    r = jobs.resolve_request(
        db, current_user, model=body.model, prompt=body.prompt,
        reference_videos=[v.model_dump(mode="json") for v in body.reference_videos],
        reference_photos=[p.model_dump(mode="json") for p in body.reference_photos],
        reference_audios=[a.model_dump(mode="json") for a in body.reference_audios],
        element_references=False, prompt_as_is=True,
        start_ref=body.start_frame.model_dump(mode="json") if body.start_frame else None,
        end_ref=body.end_frame.model_dump(mode="json") if body.end_frame else None,
        continue_video=body.continue_video.model_dump(mode="json") if body.continue_video else None,
    )
    changed = prompt_refit.changed_files(db, current_user.id, body.before, body, r)
    db.commit()  # no connection held through the model call
    return RefitVideoPromptResponse(prompt=prompt_refit.refit(
        r.words, changed, prompt_max=r.model.prompt_max, clip_gone=bool(body.before.reference_videos and not r.clips)))


@router.post("/generate", response_model=VideoGenerationResponse, status_code=status.HTTP_202_ACCEPTED)
# No limit per hour: the credits and ``jobs.RUNNING_LIMIT`` at once bound the paid calls.
async def generate_video(
    response: Response,
    body: GenerateVideoRequest,
    current_user: CurrentUser,
    db: DbSession,
    idempotency_key: Annotated[Optional[UUID], Header(alias="Idempotency-Key")] = None,
) -> VideoGenerationResponse:
    """Start one generation, or ``variants`` of them (or answer the ones this idempotency key made). A chat offer
    card's Generate sends its ``offer_id``, which is the key when none is given (one take: a chat asks for more
    by more cards). A made video's Edit names its chat (``card_session_id``): the new take's card goes to its end."""
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.turn_skills import typed_slugs
    from app.services.videos import chat as video_chat

    key = body.idempotency_key or idempotency_key or body.offer_id
    if key is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "idempotency_key_required"})
    to_chat = body.card_session_id if body.offer_id is None else None
    if to_chat:
        await run_off_loop(jobs._require_chat, db, current_user.id, to_chat)
    started = await run_off_loop(
        jobs.request_variants,
        db, current_user, body.variants if body.offer_id is None and not to_chat else 1, model=body.model, prompt=body.prompt,
        aspect=body.aspect, duration_s=body.duration_s, resolution=body.resolution, sound=body.sound,
        start_ref=body.start_frame.model_dump(mode="json") if body.start_frame else None,
        end_ref=body.end_frame.model_dump(mode="json") if body.end_frame else None,
        target=body.target, post_id=body.post_id, segment_id=body.segment_id,
        target_unplaced=body.target_unplaced, session_id=body.session_id, folder_id=body.folder_id,
        replace_media_id=body.replace_media_id, idempotency_key=key,
        source=body.source or ("chat" if body.offer_id is not None or body.target == "chat" else "dialog"),
        offer_id=key if to_chat else body.offer_id,
        post_text=body.post_text,
        skill_ids=body.skill_ids,
        # A chat offer card's video, or the window's with no skill named: the router may add the
        # user's fitting skills, as a chat turn's.
        auto_skills=body.offer_id is not None or not (body.skill_ids or typed_slugs(body.prompt or "")),
        reference_videos=[r.model_dump(mode="json") for r in body.reference_videos],
        reference_photos=[r.model_dump(mode="json") for r in body.reference_photos],
        reference_audios=[r.model_dump(mode="json") for r in body.reference_audios],
        element_references=body.element_references,
        prompt_as_is=body.prompt_as_is,
        continue_video=body.continue_video.model_dump(mode="json") if body.continue_video else None,
    )
    row, created = started[0]
    if not created and body.offer_id is not None and row.offer_id != body.offer_id:
        # A key another press used, sent with this offer: never answered as this card's.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "idempotency_key_reused"})
    if created and to_chat:
        await _card_to_chat(current_user.id, to_chat, row, partial(video_chat.take_entry, db))
    if not created:
        response.status_code = status.HTTP_200_OK
    answer = await run_off_loop(_response, db, row)
    return answer.model_copy(update={"variant_ids": [r.id for r, _ in started]})


@router.get("/generations", response_model=VideoGenerationsResponse)
def list_post_video_generations(
    current_user: CurrentUser, db: DbSession, post_id: Optional[UUID] = None,
) -> VideoGenerationsResponse:
    """The post videos still being made, and those of the last day their post could not take (in the library): what
    a post's card and its window pick up after a reload or on another device. ``post_id``: that post's alone."""
    return VideoGenerationsResponse(
        generations=[_response(db, row) for row in jobs.of_posts(db, current_user.id, post_id)])


@router.get("/generations/{generation_id}", response_model=VideoGenerationResponse)
def get_video_generation(
    generation_id: UUID, current_user: CurrentUser, db: DbSession,
) -> VideoGenerationResponse:
    """One generation, polled by the dialog until it is done (another user's is a 404)."""
    return _response(db, jobs.get_generation(db, current_user.id, generation_id))


@router.post("/upscale/options", response_model=UpscaleOptionsResponse)
def upscale_options(body: UpscaleOptionsRequest, current_user: CurrentUser, db: DbSession) -> UpscaleOptionsResponse:
    """What each upscaler would do with this video: its price, time and whether it takes the clip.
    Nothing written or charged; 422 ``reference_unavailable`` / ``reference_not_video`` / ``upscale_size_unknown``."""
    from app.services.videos import upscale

    return UpscaleOptionsResponse(**upscale.options(db, current_user.id, body.video.model_dump(mode="json")))


@router.post("/upscale", response_model=VideoGenerationResponse, status_code=status.HTTP_202_ACCEPTED)
async def upscale_video(
    response: Response,
    body: UpscaleVideoRequest,
    current_user: CurrentUser,
    db: DbSession,
    idempotency_key: Annotated[Optional[UUID], Header(alias="Idempotency-Key")] = None,
) -> VideoGenerationResponse:
    """Recreate a video in 1080p (or answer the one this key or offer made): a paid generation, charged only for a
    stored clip, never more than its price. Refusals as ``/generate``'s, plus ``upscaler_unknown``,
    ``upscale_not_needed`` and ``upscale_too_long`` (``max``). Started from a chat's video (``session_id``, no
    offer card), its card goes to the chat's end: "making" with its progress, then the 1080p video."""
    from app.services.loop_safe_locks import run_off_loop
    from app.services.videos import upscale

    from app.services.sessions.turn_skills import typed_slugs

    key = body.idempotency_key or idempotency_key or body.offer_id
    if key is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "idempotency_key_required"})
    to_chat = body.session_id is not None and body.offer_id is None
    row, created = await run_off_loop(
        upscale.request_upscale,
        db, current_user, body.video.model_dump(mode="json"), body.upscaler, session_id=body.session_id,
        folder_id=body.folder_id, idempotency_key=key,
        source="chat" if body.offer_id is not None or body.session_id else "dialog",
        offer_id=key if to_chat else body.offer_id,
    )
    if not created and body.offer_id is not None and row.offer_id != body.offer_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "idempotency_key_reused"})
    if created and to_chat:
        await _card_to_chat(current_user.id, body.session_id, row, upscale.chat_entry)
    if not created:
        response.status_code = status.HTTP_200_OK
    return await run_off_loop(_response, db, row)


@router.post("/change/options", response_model=ChangeOptionsResponse)
def change_options(body: ChangeOptionsRequest, current_user: CurrentUser, db: DbSession) -> ChangeOptionsResponse:
    """What each changer would do with this video and this many photos: its price, time and whether it
    takes them. Nothing written or charged; 422 ``reference_unavailable`` / ``reference_not_video`` /
    ``change_size_unknown``."""
    from app.services.videos import change

    return ChangeOptionsResponse(**change.options(db, current_user.id, body.video.model_dump(mode="json"), body.photos))


async def _card_to_chat(user_id: UUID, session_id: str, row: VideoGeneration, entry_of: Callable) -> None:
    """The card (``entry_of(row, state, ts)``) of a video started from the chat's own one, at the chat's end. A chat
    busy with a turn (its lease held) or gone keeps none: the finished video still comes in as the chat's own
    (``chat_turn.late``)."""
    import logging
    import time

    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.adk_session import get_session, update_session_state
    from app.services.session_edit_lease import async_session_edit_lease
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions import video_turn

    try:
        async with async_session_edit_lease(user_id, session_id) as token:
            session = await get_session(user_id, session_id, with_events=False)
            if not session:
                return
            state = session.state or {}
            entry = await run_off_loop(entry_of, row, state, time.time())
            await update_session_state(
                user_id, session_id, {ACTION_CARDS_LOG_KEY: video_turn.with_entry(state.get(ACTION_CARDS_LOG_KEY), entry)},
                with_events=False, edit_lease_token=token,
            )
    except HTTPException:
        logging.getLogger(__name__).info("video %s: chat %s busy, its card comes late", row.id, session_id)
