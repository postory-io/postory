"""The worker's half of an AI video: submit, poll, the durable
finalisation and the charge. ``app.tasks.videos`` calls in; ``jobs`` is the request.

* :func:`run_submit` (``submit_video``) claims a ``queued`` row (``running``; one queued
  past the stale line is closed, never drawn), writes the motion prompt
  (``prompt_writer``; any failure → the words as they are; a ``prompt_as_is`` row's goes as
  it is), reads the frames
  (``images.references.load`` → ``frames.prepare_frame`` at the row's shape) and its reference photos (whole:
  ``frames.prepare_reference_photo``) and its reference videos and audio (presigned HTTPS URLs), submits
  (``provider_job_id``, ``submitted_at``) and enqueues the first poll in
  :data:`POLL_EVERY_S`. Nothing is open across the writer, R2 or the provider.
* :func:`run_poll` (``poll_video``) reads the job: pending → polled again until
  ``submitted_at`` + ``recovery.poll_deadline`` (then ``timeout``); failed / cancelled /
  expired → failed with ``JobStatus.failure``; completed → :func:`finalize`. A status
  call that fails is read again at the next poll.
* :func:`finalize` is durable, not only fenced. It claims ``finalizing`` with
  ``finalize_claimed_at`` (a second worker stops; a claim older than
  :data:`TAKEOVER_AFTER` is taken over), fixes the result's ids on the row
  (``stored_*_id``) in their own commit before any storage helper runs — the helpers
  create with that id or return the row already there — downloads to a temp file
  (always removed), makes it H.264 where the model gave another picture
  (``encode.playable``), stores it (``store``), then commits the charge
  (``models.credits_for(shown, cost)``: one ``video`` ledger row), ``credits_charged``,
  ``provider_cost_usd``, the result and ``succeeded`` in ONE transaction under the
  credits lock, re-checked as still this worker's claim and inside the stale line (a row
  past it is never charged). A replayed or concurrent run therefore makes one file, one
  reservation, one charge. A download or storage error that may pass puts the row back
  to ``running`` and polls again (inside the deadline).

A subscription model's row (``videos.subscription``; its model id says so, no column) runs the same
claim, fences, store and settle on the bridge's ``/video`` job instead of OpenRouter's: the submit binds the user's
stored opt-in and the model's source (its writer and router on that subscription; a refusal fails the row with its
``subscription_*`` code), the poll reads ``/video/status`` (:func:`job_status`), finalize reads ``/video/result``
— the bridge keeps the clip, so a download or store that fails is read again by the next finalize, never made
again — and ``/video/ack`` only after the settle's commit (:func:`forget_job` when a row closes otherwise). It is
charged 0. A job the bridge lost (a restart) fails the row ``subscription_lost``; nothing reaches OpenRouter.

Every ``VideoFailure`` closes the row with its code, charges nothing and sends
``ai_video_failed``; a success sends ``ai_video_generated``. A row whose clip already landed in the
library (a worker killed, or a chat copy failed, between the confirm and the charge) is never closed
as failed: every closer settles it instead (:func:`settle_landed`, the charge rule of:
func:`_settle` ); the provider's cost goes out
as ``$ai_generation`` (``agent_name`` ``ai_video``). A worker that died is picked up by
the next read (:func:`revive`).
"""

from __future__ import annotations

import logging
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import and_, exists, func, or_, update
from sqlalchemy.orm import Session

from app.edition import CLOUD
from app.models.user import User
from app.models.video_generation import VIDEO_OPEN_STATUSES, VideoGeneration
from app.services.llm import key_reserve, local_ai
from app.services.plan_limits.generation_holds import VIDEO_STALE_AFTER
from app.services.videos import encode, generate, jobs, store, subscription
from app.services.videos.generate import VideoFailure
from app.services.videos.models import (
    CONTINUE_BY_FRAME, CONTINUE_BY_REFERENCE, EDIT_MODEL, FIRST_FRAME, LAST_FRAME, changer_of,
    continues_by, credits_for, known_model, reference_legend, upscaler_of,
)
from app.services.videos.inputs import (
    _post_text, _skills_for, _sum_costs, last_frame, load_frames, load_reference_photos, motion_prompt,
    prompt_now, skills_now,  # noqa: F401 — the chat checked-prompt caller keeps this facade
)

logger = logging.getLogger(__name__)

POLL_EVERY_S = 15
#: Completed results may retry storage up to this long after submit, independently
#: of recovery.poll_deadline's shorter bound for a provider still making the clip.
POLL_DEADLINE = timedelta(minutes=60)
#: A finalize claim this old is a dead worker's: another may take it over.
TAKEOVER_AFTER = timedelta(seconds=300)
#: Failures of a download or a store that may pass on the next try.
_RETRYABLE = ("provider_error", "timeout", "storage_unavailable")


class Superseded(Exception):
    """This worker's claim is gone (taken over, or the row closed): stop, write nothing."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _target(row: VideoGeneration) -> str:
    return row.target


def capture_failed(row_values: dict, code: str) -> None:
    from app.services.analytics import capture

    if row_values["model"] == EDIT_MODEL:  # an edit is no AI video: it joins no AI-video metric
        return

    capture(distinct_id=row_values["user_id"], event="ai_video_failed", properties={
        "model": row_values["model"], "resolution": row_values["resolution"],
        "duration_s": row_values["duration_s"], "aspect": row_values["aspect"], "error_code": code,
        "frames": row_values["frames"],
        "target": row_values["target"], "source": row_values["source"],
    })


def _values(row: VideoGeneration) -> dict:
    return {"user_id": row.user_id, "model": row.model, "resolution": row.resolution,
            "duration_s": row.duration_s, "aspect": row.aspect, "frames": jobs.frame_count(row),
            "target": row.target, "source": row.source}


def fail(db: Session, generation_id, code: str, values: Optional[dict] = None,
         video_cost: Optional[Decimal] = None) -> str:
    """Close the row as ``code`` (nothing charged) and send ``ai_video_failed`` once — unless
    its result already landed in the library (:func:`settle_landed`: charged and ``succeeded``,
    ``video_cost`` the provider's cost when the caller has it)."""
    if values is None:
        db.rollback()
        row = db.get(VideoGeneration, generation_id)
        values = _values(row) if row is not None else None
    if jobs.mark_failed(db, generation_id, code):
        if values is not None:
            capture_failed(values, code)
            if subscription.provider_of(values["model"]):
                forget_job(db, generation_id)
        return "failed"
    return "succeeded" if settle_landed(db, generation_id, video_cost=video_cost) else "failed"


# --------------------------------------------------------------------------- submit


def _claim_queued(db: Session, generation_id) -> Optional[VideoGeneration]:
    now = _now()
    claimed = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status == "queued",
               VideoGeneration.created_at > now - VIDEO_STALE_AFTER)
        .values(status="running", started_at=now)
        .returning(VideoGeneration.id)
    ).first()
    db.commit()
    if claimed is None:
        row = db.get(VideoGeneration, generation_id)
        if row is not None:
            jobs.close_stale(db, [row])
        return None
    return db.get(VideoGeneration, generation_id)


def run_submit(db: Session, generation_id, post_text: Optional[str] = None, auto_skills: bool = False) -> str:
    """Claim, write the prompt, submit (module docstring). ``auto_skills``: a chat's video, whose
    skills the router may add to (``videos.skills``). A row asked with ``prompt_as_is`` has its
    ``sent_prompt`` already: it goes as it is — no writer, no router, no skills' instructions."""
    row = _claim_queued(db, generation_id)
    if row is None:
        return "skipped"
    if row.model == EDIT_MODEL:  # the user's own clips edited: no provider, no prompt, one step (``videos.edit``)
        from app.services.videos import edit

        return edit.run(db, generation_id)
    tool = upscaler_of(row.model) or changer_of(row.model)
    on_openrouter = tool.provider == "openrouter" if tool else not subscription.provider_of(row.model)
    if on_openrouter and key_reserve.withheld(db, row.user_id):
        return fail(db, generation_id, generate.PROVIDER_UNAVAILABLE)
    if upscaler_of(row.model) is not None:  # a finished clip recreated in 1080p (``videos.upscale``): no prompt
        from app.services.videos import upscale

        return upscale.submit(db, generation_id)
    if changer_of(row.model) is not None:  # something changed inside a finished clip (``videos.change``)
        from app.services.videos import change

        return change.submit(db, generation_id)
    values = _values(row)
    stored_preferences, model_id = subscription.preferences(db, row.user_id), row.model
    db.rollback()
    try:
        # The row's model owns its helpers: a subscription video's writer and router on that subscription, an API
        # video's on the API (``subscription.scope``); a subscription refusal fails the row with its code.
        with subscription.scope(stored_preferences, model_id):
            return _submit(db, generation_id, values, stored_preferences, post_text, auto_skills)
    except (local_ai.SourceValidationError, local_ai.SubscriptionError) as exc:
        return fail(db, generation_id, subscription.failure_code(exc), values)


def _submit(db: Session, generation_id, values: dict, stored_preferences, post_text: Optional[str],
            auto_skills: bool) -> str:
    from app.services.videos import references as video_refs
    from app.services.videos import skills as video_skills

    row = db.get(VideoGeneration, generation_id)
    model = known_model(row.model)
    words, aspect, user_id = row.prompt or "", row.aspect, row.user_id
    seconds, resolution, sound = row.duration_s, row.resolution, row.sound
    refs = [(t, r) for t, r in ((FIRST_FRAME, row.start_ref), (LAST_FRAME, row.end_ref)) if r]
    clips, stored_skills = video_refs.stored(row.reference_videos), list(row.skills or [])
    stored_photos = list(row.reference_photos or [])
    audios = video_refs.stored(row.reference_audios)
    # The clip this one continues: reference video 1, extended (``reference``), or its last frame (``frame``).
    continued = video_refs.stored([row.continue_ref])[0] if row.continue_ref else None
    how = continues_by(model) if continued is not None and model is not None else None
    # Asked with ``prompt_as_is`` (``jobs.request_generation`` set it): sent as it is.
    as_is = row.sent_prompt
    text = _post_text(db, row, post_text) if as_is is None else None
    db.rollback()
    if model is None:
        return fail(db, generation_id, "provider_error", values)
    try:
        # A reference the provider cannot fetch fails here, before anything is written or paid.
        reference_urls = video_refs.urls(db, user_id, clips) if clips else []
        audio_urls = video_refs.urls(db, user_id, audios, "audio") if audios else []
        if as_is is not None:
            prompt = as_is
        else:
            written_words = video_skills.writer_words(db, user_id, words, [s.get("slug") for s in stored_skills])
            skills, router_cost = _skills_for(db, user_id, generation_id, stored_skills, written_words,
                                              auto_skills)
            element_map = _element_map(db, user_id, words, skills, stored_photos, clips, audios)
            db.rollback()
            frame_types = tuple(t for t, _ in refs)
            prompt, writer_cost = motion_prompt(written_words, ((FIRST_FRAME, *frame_types) if how == CONTINUE_BY_FRAME
                                                                else frame_types), text,
                                                skills=tuple(skills),
                                                # the extended clip is no style to follow: the lead line says it
                                                references=len(reference_urls) - (how == CONTINUE_BY_REFERENCE),
                                                photos=len(stored_photos), audios=len(audio_urls),
                                                element_map=tuple(element_map), continues=how is not None,
                                                prompt_max=model.prompt_max, seconds=seconds, aspect=aspect)
            db.execute(update(VideoGeneration).where(VideoGeneration.id == generation_id).values(
                sent_prompt=prompt, provider_cost_usd=_sum_costs(writer_cost, router_cost),
                skills=[video_skills.stored_entry(s) for s in skills] or None))
            db.commit()
        frames = load_frames(db, user_id, refs, aspect)
        if how == CONTINUE_BY_FRAME:
            frames = [(FIRST_FRAME, last_frame(db, user_id, continued, aspect)), *frames]
        if how == CONTINUE_BY_REFERENCE:
            # The model reads the task from the prompt: its card's lead says extend (``continue_lead``).
            prompt = model.continue_lead + prompt
        prompt = reference_legend(model, photos=len(stored_photos), videos=len(reference_urls),
                                  audios=len(audio_urls)) + prompt
        photo_urls = load_reference_photos(db, user_id, stored_photos)
        if model.subscription:  # the bridge's job on the user's subscription, never OpenRouter
            job_id = subscription.start(model.subscription, stored_preferences, prompt=prompt, aspect=aspect,
                                        seconds=seconds, frames=frames, photos=photo_urls, timeout=model.timeout_s)
        else:
            body = generate.request_body(model, prompt=prompt, aspect=aspect, seconds=seconds,
                                         resolution=resolution, sound=sound, frames=frames,
                                         references=reference_urls, photos=photo_urls, audios=audio_urls,
                                         extend=how == CONTINUE_BY_REFERENCE)
            job_id = generate.submit(body)
    except VideoFailure as failure:
        return fail(db, generation_id, failure.code, values)
    saved = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status == "running")
        .values(provider_job_id=job_id, submitted_at=_now())
    ).rowcount
    db.commit()
    if not saved:
        logger.error("AI video: generation %s closed while its job %s was submitted", generation_id, job_id,
                     extra={"failure_kind": "ai_video_stale"})
        return "failed"
    logger.info("AI video: generation %s submitted as %s (%s, %ss, %s)", generation_id, job_id, model.id,
                seconds, resolution)
    try:
        jobs.enqueue_poll(generation_id, POLL_EVERY_S)
    except Exception:  # noqa: BLE001 - a lost poll is picked up by the next read (revive)
        logger.error("AI video: first poll not queued for %s", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_video_queue"})
    return "running"


def _element_map(db: Session, user_id, words: str, skills: list, photos: list, clips: list,
                 audios: Sequence = ()) -> list:
    """Who is who among the row's reference photos, clips and audio (``videos.element_refs.label``: the elements its
    words and skills name, by their files — a voice by its sample) for the writer; ``[]`` on any
    failure (the writer names them by count)."""
    from app.services.images import references as image_refs
    from app.services.videos import element_refs

    if not photos and not clips and not audios:
        return []
    try:
        return element_refs.label(db, user_id, words, skills, image_refs.stored(photos), clips, audios)
    except Exception:  # noqa: BLE001 - the prompt is still written, only without the names
        logger.error("AI video: the element map was not read", exc_info=True,
                     extra={"failure_kind": "ai_video_prompt_writer"})
        db.rollback()
        return []


# --------------------------------------------------------------------------- poll


def run_poll(db: Session, generation_id) -> str:
    from app.services.videos.recovery import poll_lease

    with poll_lease(generation_id) as claimed:
        return _run_poll(db, generation_id) if claimed else "skipped"


def _run_poll(db: Session, generation_id) -> str:
    row = db.get(VideoGeneration, generation_id)
    if row is None or row.status not in ("running", "finalizing") or not row.provider_job_id:
        return "skipped"
    job_id = row.part_job_ids or row.provider_job_id
    submitted_at, values = row.submitted_at or row.created_at, _values(row)
    from app.services.videos.recovery import enqueue_poll, poll_deadline, timeout_running

    deadline = poll_deadline(row)
    finalizing = row.status == "finalizing"
    model_id, user_id = row.model, row.user_id
    db.rollback()
    try:
        job = job_status(db, model_id, user_id, job_id)
    except VideoFailure as failure:
        log = logger.info if failure.code in _RETRYABLE else logger.error
        log("AI video: status of %s unread (%s); read again", generation_id, failure.code,
            extra={"failure_kind": "ai_video_provider"})
        job = None
    if job is not None and job.failure:
        return fail(db, generation_id, job.failure, values)
    if job is not None and job.status == generate.COMPLETED:
        return finalize(db, generation_id, job)
    if finalizing:  # another worker holds it; its own poll chain goes on
        return "skipped"
    if _now() >= submitted_at + deadline:
        return "failed" if timeout_running(db, generation_id, values) else "skipped"
    enqueue_poll(generation_id, POLL_EVERY_S)
    return "pending"


def job_status(db: Session, model_id: Optional[str], user_id, job_id: str) -> generate.JobStatus:
    """The job's state where the row's model makes it: the bridge for a subscription model
    (``videos.subscription``, the user's stored opt-in bound), else OpenRouter. Nothing is left open."""
    from app.services.videos import upscale

    if upscaler_of(model_id) is not None:  # an upscale: on fal.ai or OpenRouter, a long one's parts together
        return upscale.job_status(model_id, job_id)
    from app.services.videos import change

    if change.on_fal(model_id):  # a Kling change on fal.ai
        return change.job_status(db, model_id, job_id)
    provider = subscription.provider_of(model_id)
    if provider is None:
        return generate.status(job_id)
    stored_preferences = subscription.preferences(db, user_id)
    db.rollback()
    return subscription.status(provider, job_id, stored_preferences)


def forget_job(db: Session, generation_id) -> None:
    """A subscription row that ended (stored, or closed): the bridge drops its job — a running one is cancelled,
    a finished clip let go. Nothing for an API row; never raises."""
    try:
        db.rollback()
        row = db.query(VideoGeneration.model, VideoGeneration.provider_job_id, VideoGeneration.user_id).filter(
            VideoGeneration.id == generation_id).first()
        provider = subscription.provider_of(row.model) if row is not None else None
        if provider is None or not row.provider_job_id:
            return
        stored_preferences = subscription.preferences(db, row.user_id)
        db.rollback()
        subscription.ack(provider, row.provider_job_id, stored_preferences)
    except Exception:  # noqa: BLE001 - an unacknowledged job expires on the bridge
        db.rollback()
        logger.warning("AI video: the bridge job of %s not let go", generation_id, exc_info=True)


def revive(db: Session, row: VideoGeneration) -> bool:
    """Recover a lost poll or close overdue work on any status read (``recovery.revive``)."""
    from app.services.videos.recovery import revive as recover

    return recover(db, row)


# --------------------------------------------------------------------------- finalize


def _claim_finalize(db: Session, generation_id) -> Optional[datetime]:
    """Take the finalisation: a running row inside the stale line, or a finalizing one
    whose claim is past :data:`TAKEOVER_AFTER` (and not stale). The claim's time, or None."""
    now = _now()
    stale = now - VIDEO_STALE_AFTER
    claimed = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, or_(
            and_(VideoGeneration.status == "running",
                 func.coalesce(VideoGeneration.submitted_at, VideoGeneration.started_at,
                               VideoGeneration.created_at) > stale),
            and_(VideoGeneration.status == "finalizing",
                 VideoGeneration.finalize_claimed_at <= now - TAKEOVER_AFTER,
                 VideoGeneration.finalize_claimed_at > stale,
                 func.coalesce(VideoGeneration.submitted_at, VideoGeneration.created_at) > stale),
        ))
        .values(status="finalizing", finalize_claimed_at=now)
        .returning(VideoGeneration.finalize_claimed_at)
        # No ORM session sync: its "fetch" strategy puts the primary key first in RETURNING,
        # and ``scalar()`` then read the id as the claim (the race test, 1 run in 3).
        .execution_options(synchronize_session=False)
    ).scalar()
    db.commit()
    return claimed


def _reserve(db: Session, generation_id) -> VideoGeneration:
    """The result's ids, fixed on the row in their own commit before any helper runs
    (kept when an earlier run already fixed them)."""
    row = db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).with_for_update().one()
    row.stored_asset_id = row.stored_asset_id or uuid.uuid4()
    row.stored_media_id = row.stored_media_id or uuid.uuid4()
    row.stored_attachment_id = row.stored_attachment_id or uuid.uuid4()
    db.commit()
    return db.get(VideoGeneration, generation_id)


def _fence(generation_id, claim: datetime):
    def check(db: Session) -> None:
        current = db.query(VideoGeneration.status, VideoGeneration.finalize_claimed_at).filter(
            VideoGeneration.id == generation_id).one()
        if current.status != "finalizing" or current.finalize_claimed_at != claim:
            raise Superseded(generation_id)
    return check


def _release(db: Session, generation_id, claim: datetime) -> bool:
    """Back to ``running`` for the next poll (the reserved ids stay)."""
    db.rollback()
    done = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status == "finalizing",
               VideoGeneration.finalize_claimed_at == claim)
        .values(status="running", finalize_claimed_at=None)
    ).rowcount
    db.commit()
    return bool(done)


def finalize(db: Session, generation_id, job: generate.JobStatus) -> str:
    from app.services.videos.recovery import enqueue_poll

    claim = _claim_finalize(db, generation_id)
    if claim is None:
        return "skipped"
    row = _reserve(db, generation_id)
    values, job_id, submitted_at = _values(row), row.provider_job_id, row.submitted_at or row.created_at
    provider = subscription.provider_of(row.model)
    stored_preferences = subscription.preferences(db, row.user_id) if provider else None
    _track_spend(row.user_id, row.model, job.cost, generation_id)
    fd, path = tempfile.mkstemp(prefix="ai-video-", suffix=".mp4")
    os.close(fd)
    try:
        if provider:  # the clip the bridge keeps until the ack below: a failed store reads it again next time
            size = subscription.download(provider, job_id, path, stored_preferences,
                                         sound=row.sound is not False)
        elif job.parts:  # a long video upscaled in parts: joined back into one (``videos.upscale_parts``)
            from app.services.videos import upscale

            size = upscale.download_parts(db, row, job, path)
        elif upscale_on_fal(row.model):  # the result on fal's CDN (``videos.fal``)
            from app.services.videos import fal

            size = fal.download(job.content_url or "", path)
        else:
            size = generate.download(job_id, path, url=job.content_url)
        size = encode.playable(path, size)
        fence = _fence(generation_id, claim)
        if row.target == "post":
            landed = store.on_post(db, row, path, size, fence)
        elif row.target == "chat":
            landed = store.in_chat(db, row, path, size, fence)
        else:
            landed = store.Landed(store.in_library(db, row, path, size, fence).id)
        settled = _settle(db, generation_id, claim, landed, job.cost)
        if provider:  # stored and settled for good: only now may the bridge forget the clip
            subscription.ack(provider, job_id, stored_preferences)
        return settled
    except Superseded:
        db.rollback()
        logger.info("AI video: generation %s taken over; this worker stops", generation_id)
        return "skipped"
    except VideoFailure as failure:
        if failure.code in _RETRYABLE and _now() < submitted_at + POLL_DEADLINE and _release(db, generation_id, claim):
            logger.error("AI video: %s for %s; tried again at the next poll", failure.code, generation_id,
                         extra={"failure_kind": "ai_video_storage"})
            enqueue_poll(generation_id, POLL_EVERY_S)
            return "pending"
        return fail(db, generation_id, failure.code, values, video_cost=job.cost)
    finally:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def _settle(db: Session, generation_id, claim: datetime, landed: store.Landed,
            video_cost: Optional[Decimal]) -> str:
    """The charge, the result and ``succeeded`` in one transaction under the credits lock."""
    from app.services.plan_limits.extra_credits import acquire_credits_lock

    db.rollback()
    user_id = db.query(VideoGeneration.user_id).filter(VideoGeneration.id == generation_id).scalar()
    acquire_credits_lock(db, user_id)
    row = db.query(VideoGeneration).filter(VideoGeneration.id == generation_id).with_for_update().one()
    now = _now()
    if row.status != "finalizing" or row.finalize_claimed_at != claim or claim <= now - VIDEO_STALE_AFTER:
        raise Superseded(generation_id)
    cost = _total_cost(row, video_cost)
    charged = _charge(db, row, cost)
    row.status, row.error_code, row.finished_at = "succeeded", None, now
    row.credits_charged, row.provider_cost_usd, row.asset_id = charged, cost, landed.asset_id
    if row.target == "post":
        row.media_id, row.placed, row.place_reason = landed.media_id, landed.placed, landed.reason
        # A post on a chat's board: its video is that chat's too (``store.link_post_chat``).
        row.chat_attachment_id = store.link_post_chat(db, row)
    elif row.target == "chat":
        row.chat_attachment_id = landed.attachment_id
    db.commit()
    logger.info("AI video: generation %s stored as %s (media %s), charged %s (cost %s)", generation_id,
                landed.asset_id, landed.media_id, charged, cost)
    _after_settle(db, generation_id, user_id, charged)
    return "succeeded"


def _total_cost(row: VideoGeneration, video_cost: Optional[Decimal]) -> Optional[Decimal]:
    """The clip's billed cost plus the prompt writer's (already on the row); None when the
    clip's own cost is unknown (``credits_for`` then charges the shown price)."""
    return None if video_cost is None else Decimal(video_cost) + (row.provider_cost_usd or Decimal("0"))


def _charge(db: Session, row: VideoGeneration, cost: Optional[Decimal]) -> Decimal:
    """The one ``video`` ledger row (``credits_for(shown, cost)``) for an enforced paid plan,
    idempotent on ``video_generation_id``; the caller holds the credits lock and the row. The
    credits charged."""
    from app.plans import get_plan
    from app.services.plan_limits import enforcement_active
    from app.services.plan_limits.generation_charges import charge_video

    if subscription.provider_of(row.model):  # made on the user's local subscription: no debit
        logger.info("[CREDITS] subscription=%s video generation=%s model=%s seconds=%s resolution=%s target=%s "
                    "credits=0", subscription.provider_of(row.model), row.id, row.model, row.duration_s,
                    row.resolution, row.target)
        return Decimal("0")
    user = db.get(User, row.user_id)
    if not CLOUD and row.price_credits > 0:
        # A copy whose AI went through Postory Cloud: the cloud charged it there; its receipt says so, no ledger here.
        return Decimal(credits_for(int(row.price_credits), cost))
    if user is None or not enforcement_active(user) or get_plan(user.plan).monthly_credits is None:
        return Decimal("0")
    credits = Decimal(credits_for(int(row.price_credits), cost))
    if credits <= 0:
        return Decimal("0")
    return charge_video(db, row, credits)


def _after_settle(db: Session, generation_id, user_id, charged: Decimal) -> None:
    """After the settle's commit: the post-charge warning and ``ai_video_generated``."""
    if charged > 0:
        from app.services.publish_credits import warn_after_publish_charge

        warn_after_publish_charge(db, db.get(User, user_id))
    capture_generated(db.get(VideoGeneration, generation_id))


def landed_clause():
    """SQL: the row's reserved result is already a file of its user's library (``uploaded``,
    not deleted) — ``stored_asset_id``, or a post target's library copy (``asset_id``)."""
    from app.models.media_asset import MediaAsset

    return exists().where(
        MediaAsset.user_id == VideoGeneration.user_id, MediaAsset.status == "uploaded",
        MediaAsset.deleted_at.is_(None),
        or_(MediaAsset.id == VideoGeneration.stored_asset_id, MediaAsset.id == VideoGeneration.asset_id),
    )


def settle_landed(db: Session, generation_id, *where, video_cost: Optional[Decimal] = None) -> bool:
    """An open row whose result already landed (:func:`landed_clause`) settled as :func:`_settle`
    does — the same charge, ``succeeded`` with its file, the same tracking — instead of being
    closed as failed (a worker killed between the library's confirm and the charge).
    ``where``: the closer's own conditions, re-checked with the row locked under the credits lock,
    so a live finalizer still wins. A chat attachment or a post placement already made is recorded;
    one never made stays empty. True when this call settled it."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia
    from app.services.plan_limits.extra_credits import acquire_credits_lock

    db.rollback()
    user_id = db.query(VideoGeneration.user_id).filter(VideoGeneration.id == generation_id).scalar()
    if user_id is None:
        return False
    acquire_credits_lock(db, user_id)
    row = db.query(VideoGeneration).filter(
        VideoGeneration.id == generation_id, VideoGeneration.status.in_(VIDEO_OPEN_STATUSES), landed_clause(),
        *where,
    ).with_for_update(of=VideoGeneration).first()
    if row is None:
        db.rollback()
        return False
    files = {a for (a,) in db.query(MediaAsset.id).filter(
        MediaAsset.id.in_([i for i in (row.asset_id, row.stored_asset_id) if i is not None]),
        MediaAsset.user_id == row.user_id, MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None),
    ).all()}
    asset_id = row.asset_id if row.asset_id in files else row.stored_asset_id
    cost = _total_cost(row, video_cost)
    charged = _charge(db, row, cost)
    row.status, row.error_code, row.finished_at = "succeeded", None, _now()
    row.credits_charged, row.asset_id = charged, asset_id
    if cost is not None:
        row.provider_cost_usd = cost
    if row.target == "chat" and row.chat_attachment_id is None and row.stored_attachment_id is not None \
            and db.query(ChatAttachment.id).filter(
                ChatAttachment.id == row.stored_attachment_id, ChatAttachment.user_id == row.user_id,
                ChatAttachment.session_id == row.session_id).first() is not None:
        row.chat_attachment_id = row.stored_attachment_id
    if row.target == "post" and row.placed and row.media_id is None and row.stored_media_id is not None \
            and db.query(PostMedia.id).filter(
                PostMedia.id == row.stored_media_id, PostMedia.user_id == row.user_id,
                PostMedia.status == "uploaded").first() is not None:
        row.media_id = row.stored_media_id
    db.commit()
    logger.error("AI video: generation %s landed as %s but was left unsettled; settled now, charged %s",
                 generation_id, asset_id, charged, extra={"failure_kind": "ai_video_late_settle"})
    _after_settle(db, generation_id, user_id, charged)
    forget_job(db, generation_id)  # a subscription's clip, stored and settled: the bridge may let it go
    return True


def capture_generated(row: VideoGeneration, **extra) -> None:
    """``ai_video_generated`` for a succeeded row (never its prompt); its uuid and time from
    the row, so a second send collapses into the first."""
    from app.services.analytics import capture, generation_output_properties, generation_surface

    if row.status != "succeeded" or row.model == EDIT_MODEL:
        return
    output = generation_output_properties(row)

    capture(
        distinct_id=row.user_id, event="ai_video_generated",
        properties={
            "generation_id": str(row.id),
            "model": row.model, "requested_model": row.model, "actual_model": row.model,
            "aspect": row.aspect, "resolution": row.resolution,
            "duration_s": row.duration_s, "sound": row.sound,
            "frames": jobs.frame_count(row), "credits": float(row.credits_charged or 0),
            "has_start_frame": row.start_ref is not None, "has_end_frame": row.end_ref is not None,
            "reference_photos": len(row.reference_photos or []),
            "reference_videos": len(row.reference_videos or []),
            "reference_video_duration_s": sum(r.get("seconds") or 0 for r in row.reference_videos or []),
            "reference_audios": len(row.reference_audios or []),
            "skills": len(row.skills or []), "is_regeneration": row.replace_media_id is not None,
            "target": row.target, "source": row.source,
            "surface": generation_surface(row.source, row.target),
            **output, **extra,
        },
        uuid=uuid.uuid5(row.id, "ai_video_generated"), timestamp=row.finished_at,
    )


def upscale_on_fal(model_id: Optional[str]) -> bool:
    """A row fal.ai makes: a ByteDance upscale or a Kling change."""
    from app.services.videos import change, upscale

    return upscale.on_fal(model_id) or change.on_fal(model_id)


def _track_spend(user_id, model_id: str, cost_usd: Optional[Decimal], generation_id) -> None:
    """``$ai_generation`` for the clip (the LLM-spend signal, backend.md), once per job."""
    from app.services.analytics import capture

    capture(
        distinct_id=user_id, event="$ai_generation",
        properties={
            "$ai_model": model_id,
            "$ai_provider": ("local_ai" if subscription.provider_of(model_id)
                             else "fal" if upscale_on_fal(model_id) else "openrouter"),
            **({"$ai_total_cost_usd": float(cost_usd)} if cost_usd is not None else {}),
            "$ai_is_error": False, "$ai_trace_id": str(generation_id), "agent_name": "ai_video",
        },
        uuid=uuid.uuid5(uuid.UUID(str(generation_id)), "$ai_generation"),
    )
