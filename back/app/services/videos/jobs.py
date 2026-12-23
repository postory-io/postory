"""AI video generations: the request, the reads, the limits. The worker's half — submit, poll,
the durable finalisation and the charge — is :mod:`app.services.videos.pipeline`.

:func:`request_generation` (``POST /api/videos/generate``; the chat, MCP and REST in
later stages) validates before any provider call — the words (``prompt_required``
unless a start photo carries the clip, ``prompt_too_long`` past
the model's ``prompt_max``: Seedance 10,000, others 2,000), the
model's choice (``models.validate_choice``: ``model_unknown``, ``aspect_not_supported``,
``duration_not_supported``, ``resolution_not_supported``, ``sound_not_supported``,
``frame_not_supported``), the photos (``images.references``: ``reference_unavailable``,
``reference_not_image``) and the target (the library, or a post with its part and the
network media rules: :func:`request_generation`; or a chat of the user's, ``session_id``:
``session_required`` / 404 ``session_not_found``) — all 422 ``{"detail": {"code": …}}``. Then,
under the per-user credits lock: :data:`HOURLY_LIMIT` starts per rolling hour (429
``rate_limited`` + ``retry_after``), :data:`RUNNING_LIMIT` open at once (429
``too_many_running``), and the shown price against the spendable balance less every
open image and video hold (``publish_credits_available``; a shortfall is the standard
``credit_limit`` 429, ``reason="ai_video"``). A ``queued`` row is written and
``app.tasks.videos.submit_video`` enqueued after the commit. The same
``idempotency_key`` answers the same row and enqueues nothing; so does a chat offer's ``offer_id`` whose
generation is live or made (:func:`by_offer`: the card open in two tabs, pressed in both, makes one).

What the request leaves empty the model fills (its default shape, length, resolution; sound on).

A subscription video model (``catalog.registry.SUBSCRIPTION_MODELS``) is named explicitly or not at all:
its provider off for the user, the mode off or the adapter absent is the typed refusal
(``local_ai.validate_model``: 422 ``local_subscription_disabled``) before anything is written; on, it is priced 0,
with no credit check or hold — the hourly, running and library-room limits stay.

A row open past ``generation_holds.VIDEO_STALE_AFTER`` since its last step (``video_last_step``: the
request, the worker's claim, the submit, the finalize claim) is a dead worker's: it holds nothing, and
:func:`close_stale` (every read) closes it as ``timeout``, charging nothing — unless its clip already
landed in the library (a worker killed between the confirm and the charge): that one is charged and
``succeeded`` (``pipeline.settle_landed``).
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.user import User
from app.models.video_generation import VIDEO_OPEN_STATUSES, VIDEO_TARGETS, VideoGeneration
from app.services.coded_http_error import CodedHTTPException
from app.services.images import references as _references
from app.services.plan_limits.extra_credits import top_up_line
from app.services.plan_limits.generation_holds import VIDEO_STALE_AFTER, video_last_step
from app.services.plan_limits.shortfall import CreditShortfall
from app.services.videos.models import (
    EDIT_MODEL,
    REFERENCE_AUDIO_MIN_SECONDS,
    CONTINUE_BY_FRAME,
    CONTINUE_BY_REFERENCE,
    CONTINUE_TAIL_SECONDS,
    FIRST_FRAME,
    LAST_FRAME,
    continue_models,
    continues_by,
    longest_prompt,
    nearest_aspect,
    nearest_resolution,
    VideoChoiceError,
    VideoModel,
    get_model,
    known_model,
    price_credits,
    reference_billed_seconds,
    retired,
    photo_reference_models,
    audio_reference_models,
    validate_choice,
    validate_frames_and_references,
    validate_reference_audio,
    validate_reference_photos,
    validate_references,
)

logger = logging.getLogger(__name__)

#: Videos one user may start per rolling hour, by any path.
HOURLY_LIMIT = 10
#: Videos one user may have open (queued / running / finalizing) at once: room for one start of the most variants.
RUNNING_LIMIT = 4
#: Takes of one ask a start makes at most ("Variants" in the window, the chat, MCP, API): each its own
#: generation, priced and charged as one; they count in the limits as that many starts.
MAX_VARIANTS = 4
_HOUR = timedelta(hours=1)
#: How long a post's reads name a clip it could not take (it is in the library).
UNPLACED_SHOWN_FOR = timedelta(hours=24)
#: Targets stored (``store``): the library, a post, a chat.
STORED_TARGETS = ("library", "post", "chat")
#: A rough clip weight per second, for the library-room check before the provider is paid
#: (the store checks the real size again).
_BYTES_PER_SECOND = {"480p": 150_000, "720p": 400_000, "1080p": 900_000}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _refuse(code: str, status_code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code})


def _live_clause(now: datetime):
    """An open row whose last step is inside :data:`VIDEO_STALE_AFTER`."""
    return and_(VideoGeneration.status.in_(VIDEO_OPEN_STATUSES), video_last_step() > now - VIDEO_STALE_AFTER)


def _is_stale(row: VideoGeneration, now: datetime) -> bool:
    if row.status not in VIDEO_OPEN_STATUSES:
        return False
    last = row.finalize_claimed_at or row.submitted_at or row.started_at or row.created_at  # video_last_step
    return last <= now - VIDEO_STALE_AFTER


def hourly_wait(db: Session, user_id, starts: int = 1) -> Optional[int]:
    """Seconds until ``starts`` more fit in :data:`HOURLY_LIMIT` per rolling hour, or None
    when they fit now. A read only (MCP checks before a commitment); the start re-checks
    under the credits lock (:func:`_require_hourly_room`)."""
    now = _now()
    times = [t for (t,) in db.query(VideoGeneration.created_at).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.created_at > now - _HOUR,
        VideoGeneration.model != EDIT_MODEL,  # an edit is no AI video: its own limits (``videos.edit``)
    ).order_by(VideoGeneration.created_at).all()]
    over = len(times) + starts - HOURLY_LIMIT
    if over <= 0:
        return None
    oldest = times[min(over, len(times)) - 1] if times else now
    return max(1, math.ceil((oldest + _HOUR - now).total_seconds()))


def open_count(db: Session, user_id) -> int:
    """The user's live open generations (a stale one is no longer running)."""
    return db.query(func.count(VideoGeneration.id)).filter(
        VideoGeneration.user_id == user_id, _live_clause(_now()), VideoGeneration.model != EDIT_MODEL,
    ).scalar() or 0


def _require_hourly_room(db: Session, user_id, starts: int = 1) -> None:
    retry_after = hourly_wait(db, user_id, starts)
    if retry_after is None:
        return
    db.rollback()
    raise CodedHTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, {"code": "rate_limited"},
        code="rate_limited", fields={"retry_after": retry_after},
    )


def _require_running_room(db: Session, user_id, starts: int = 1) -> None:
    if open_count(db, user_id) + starts <= RUNNING_LIMIT:
        return
    db.rollback()
    raise CodedHTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, {"code": "too_many_running"},
        code="too_many_running", fields={"limit": RUNNING_LIMIT},
    )


def _require_credits(db: Session, user: User, price: Decimal) -> None:
    """The shown price against the spendable balance — already less every open image and
    video hold and the running turn's debt (``publish_credits_available``)."""
    from app.plans import get_plan
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    if not enforcement_active(user):
        return
    available = publish_credits_available(db, user)
    if math.isinf(available):
        return
    spendable = max(0.0, available)
    if spendable >= float(price):
        return
    db.rollback()
    raise CreditShortfall(
        balance=spendable,
        cost=price,
        current=int(math.ceil(float(price) - spendable)),
        limit=int(spendable),
        plan=get_plan(user.plan).slug,
        # The web words the wall from balance and cost by this field.
        reason="ai_video",
        upgrade_message=(
            f"This video costs up to {int(price)} credits and you have "
            f"{int(spendable)}. {top_up_line(user, 'to generate it')}"
        ),
    )


def require_library_room(db: Session, user: User, resolution: str, seconds: int) -> None:
    """A library clip needs room before the provider is paid: ``LimitExceeded``
    (``media_library_full``) on a rough size (:data:`_BYTES_PER_SECOND`)."""
    from app.services.plan_limits import check_library_room

    check_library_room(db, user, _BYTES_PER_SECOND.get(resolution, 400_000) * max(1, int(seconds)))


def _post_for(db: Session, user: User, post_id, segment_id, replace_media_id, unplaced: bool):
    """The post (404 / 422 ``post_not_editable``) and the part the video goes on: a replaced
    video's own part when none was named; a replaced media that is no video of this post (or
    of the part named) is 422 ``replace_not_found``; a part the post lacks 422
    ``part_out_of_range``. The third value: the video is for a part only the composer has
    (``unplaced``, or a replaced video that is) — never part 1."""
    from app.models.post import Post
    from app.models.post_media import PostMedia
    from app.services.posts import refuse_if_mid_publish
    from app.services.videos.store import EDITABLE, part_number

    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).first()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.status not in EDITABLE:
        raise _refuse("post_not_editable")
    if replace_media_id is not None:
        old = db.query(PostMedia).filter(
            PostMedia.id == replace_media_id, PostMedia.user_id == user.id, PostMedia.post_id == post.id,
            PostMedia.status == "uploaded",
        ).first()
        if old is None or old.media_type != "video" or (segment_id is not None and old.segment_id != segment_id):
            raise _refuse("replace_not_found")
        segment_id, unplaced = old.segment_id, old.unplaced
    if part_number(post, segment_id) is None:
        raise _refuse("part_out_of_range")
    refuse_if_mid_publish(db, [post.id], user.id)
    return post, segment_id, bool(unplaced) and segment_id is None


def _require_media_rules(db: Session, post, segment_id, unplaced: bool, replace_media_id, seconds) -> None:
    """422 ``media_rules`` (with the rule's ``issues`` and ``platform`` / ``accounts_refusing``)
    when the part's networks would not take one more video — before anything is spent."""
    from app.services.videos.store import media_rules_refusal

    refusal = media_rules_refusal(db, post, segment_id, unplaced, leave_out=replace_media_id, seconds=seconds)
    if refusal is None:
        return
    fields = {k: refusal.fields[k] for k in ("issues", "platform", "accounts_refusing") if k in refusal.fields}
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "media_rules", **fields})


def _require_chat(db: Session, user_id, session_id: Optional[str]) -> None:
    """A chat target's ``session_id`` is one of the user's chats (the ADK ``sessions`` table,
    as ``images.post_chat.chat_of_post`` reads it): 422 ``session_required``, 404
    ``session_not_found``."""
    from sqlalchemy import text

    from app.services.adk_session import APP_NAME

    if not session_id:
        raise _refuse("session_required")
    found = db.execute(text("SELECT to_regclass('public.sessions')")).scalar() and db.execute(
        text("SELECT 1 FROM sessions WHERE app_name = :app AND user_id = :uid AND id = :sid"),
        {"app": APP_NAME, "uid": str(user_id), "sid": session_id},
    ).first()
    if not found:
        raise _refuse("session_not_found", status.HTTP_404_NOT_FOUND)


def _frame_ref(db: Session, user_id, item) -> Optional[_references.Reference]:
    """One frame photo, checked as the caller's live image (422 ``reference_*``)."""
    if item is None:
        return None
    refs = _references.parse([item])
    _references.validate(db, user_id, refs, 1)
    return _references.Reference(refs[0].kind, refs[0].id)


@dataclass(frozen=True)
class Resolved:
    """A request checked and filled in (:func:`resolve_request`): what the row is written with."""

    model: object
    words: str
    aspect: str
    duration_s: int
    resolution: str
    sound: bool
    frames: tuple
    start: Optional[_references.Reference]
    end: Optional[_references.Reference]
    clips: list
    #: The reference photos (``images.references.Reference``): things the clip shows, never frames.
    photos: list
    #: The reference audio (``videos.references.VideoRef`` with its seconds): the sound the clip follows.
    audios: list
    skills: list
    post: object
    segment_id: Optional[uuid.UUID]
    target_unplaced: bool
    price: Decimal
    #: Who is who among ``photos`` and ``clips`` (``videos.element_refs``: ``[{slug, name, category, photos,
    #: videos}]``), and the elements' files left out (beside a frame, on a model that takes none, past its limit).
    element_map: list = field(default_factory=list)
    left_out: list = field(default_factory=list)
    #: The elements the words and skills name (``element_used``).
    items: list = field(default_factory=list)
    #: The clip this one continues (``videos.references.VideoRef`` with its seconds) and how
    #: (``models.continues_by``): a ``reference`` model has it as ``clips[0]``; a ``frame`` one starts on its last frame.
    continues: Optional[object] = None
    continues_by: Optional[str] = None


def resolve_request(
    db: Session,
    user: User,
    *,
    model: Optional[str] = None,
    prompt: str = "",
    aspect: Optional[str] = None,
    duration_s: Optional[int] = None,
    resolution: Optional[str] = None,
    sound: Optional[bool] = None,
    start_ref=None,
    end_ref=None,
    target: str = "library",
    post_id: Optional[uuid.UUID] = None,
    segment_id: Optional[uuid.UUID] = None,
    target_unplaced: bool = False,
    session_id: Optional[str] = None,
    folder_id: Optional[uuid.UUID] = None,
    replace_media_id: Optional[uuid.UUID] = None,
    skill_ids: Sequence = (),
    reference_videos: Sequence = (),
    reference_photos: Sequence = (),
    reference_audios: Sequence = (),
    element_references: bool = True,
    prompt_as_is: bool = False,
    element_skills: Sequence[dict] = (),
    continue_video=None,
) -> Resolved:
    """Every check :func:`request_generation` makes before the credits lock, and the choice filled in and
    priced — nothing written, nothing charged (a chat's offer card is checked so before it is shown,
    ``sessions.video_turn``). Raises the same coded refusals. ``element_skills``: skills applied beside the
    requested ones (the router's picks, with their instructions), whose ``@slug`` elements join the set too.
    ``continue_video``: ``{kind: library|post_media|chat_video, id}`` of the clip this one continues:
    with no model named, the clip's own model (parts join only on one model); the clip's shape; on Seedance it goes
    first among the reference videos (its seconds within the model's), on a ``frame`` model its last frame is the start
    frame (then no start frame of the caller's: ``continue_with_start_frame``); a model that does neither:
    ``continue_not_supported`` with the ``models`` that do."""
    from app.services.videos import references as _videos_refs
    from app.services.videos import skills as _video_skills

    words = (prompt or "").strip()
    if len(words) > longest_prompt():
        raise _refuse("prompt_too_long")
    if not words and (prompt_as_is or start_ref is None):
        raise _refuse("prompt_required")
    from app.services.llm.local_ai import validate_model

    # A known subscription video model whose provider is off for this user (or the mode is): the typed refusal
    # (``local_subscription_disabled``), never an unknown model or a paid default.
    validate_model(model)
    continued = None
    if continue_video is not None:
        continued = _videos_refs.validate(db, user.id, _videos_refs.parse([continue_video]))[0]
        model = model or _made_with(db, user.id, continued)
    if (gone := retired(model)) is not None:
        # A model taken off the list: never made on its stand-in unasked, at a price nobody was shown.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "model_retired", "replacement": gone[1]})
    row_model = get_model(model or _default_model())
    if row_model is not None and len(words) > row_model.prompt_max:  # each card's own limit
        raise _refuse("prompt_too_long")
    if row_model is None:
        raise _refuse("model_unknown")
    if duration_s is None:
        duration_s = row_model.default_duration
    how = None
    if continued is not None:
        how = continues_by(row_model)
        if how is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail={"code": "continue_not_supported", "models": continue_models()})
        if how == CONTINUE_BY_FRAME and start_ref is not None:
            raise _refuse("continue_with_start_frame")
        # The parts join by copy: the continuation keeps its source's shape (Seedance's output follows it anyway).
        size = _videos_refs.shape(db, user.id, continued)
        aspect = nearest_aspect(row_model, *size) or aspect
        resolution = resolution or nearest_resolution(row_model, *size)
    aspect = aspect or row_model.default_aspect
    resolution = resolution or row_model.default_resolution
    sound = True if sound is None else bool(sound)
    frames = tuple(f for f, ref in ((FIRST_FRAME, start_ref), (LAST_FRAME, end_ref)) if ref is not None)
    if how == CONTINUE_BY_FRAME:  # its last frame starts the clip (read at the submit): checked and priced as one
        frames = (FIRST_FRAME, *frames)
    try:
        validate_choice(row_model, aspect=aspect, seconds=duration_s, resolution=resolution, sound=sound,
                        frames=frames)
    except VideoChoiceError as exc:
        raise _refuse(exc.code) from None
    explicit = _videos_refs.parse(reference_videos)
    if how == CONTINUE_BY_REFERENCE:  # reference video 1: the clip the model extends
        explicit = _videos_refs.once([_videos_refs.VideoRef(continued.kind, continued.id), *explicit])
    try:
        validate_references(row_model, [0.0] * len(explicit))  # the model and the count, before any read
    except VideoChoiceError as exc:
        if exc.code != "reference_too_long":
            raise _refuse(exc.code) from None
    photo_refs = _references.parse(reference_photos)
    try:
        validate_reference_photos(row_model, len(photo_refs))
    except VideoChoiceError as exc:
        if exc.code == "reference_photo_not_supported":
            # Never silently dropped: the models that take one are named.
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail={"code": exc.code, "models": photo_reference_models()}) from None
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": exc.code, "max": row_model.max_reference_photos}) from None
    audio_refs = _videos_refs.parse(reference_audios, _videos_refs.AUDIO_KINDS)
    if audio_refs and not row_model.takes_reference_audio:
        # Never silently dropped: the models that take it are named.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "reference_audio_not_supported", "models": audio_reference_models()})
    if len(audio_refs) > row_model.max_reference_audios:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "too_many_reference_audios", "max": row_model.max_reference_audios})
    try:
        # A frame with references the caller gave: Seedance would drop the references unsaid.
        validate_frames_and_references(frames, videos=len(explicit), photos=len(photo_refs), audios=len(audio_refs))
    except VideoChoiceError as exc:
        raise _refuse(exc.code) from None

    if target not in VIDEO_TARGETS:
        raise _refuse("unknown_target")
    if target not in STORED_TARGETS:
        raise _refuse("target_not_supported")
    post = None
    if target == "post":
        if session_id or folder_id is not None:
            raise _refuse("post_takes_no_folder")
        if post_id is None:
            raise _refuse("post_required")
        post, segment_id, target_unplaced = _post_for(db, user, post_id, segment_id, replace_media_id,
                                                       target_unplaced)
        _require_media_rules(db, post, segment_id, target_unplaced, replace_media_id, duration_s)
    elif target == "chat":
        if (post_id is not None or segment_id is not None or replace_media_id is not None or folder_id is not None
                or target_unplaced):
            raise _refuse("chat_takes_no_post")
        _require_chat(db, user.id, session_id)
    else:
        if (post_id is not None or segment_id is not None or replace_media_id is not None or session_id
                or target_unplaced):
            raise _refuse("library_takes_no_post")
        from app.services.media_library_folders import require_folder

        require_folder(db, user.id, folder_id)
    start = _frame_ref(db, user.id, start_ref)
    end = _frame_ref(db, user.id, end_ref)
    photos = _reference_photos(db, user.id, photo_refs)
    audios = _videos_refs.validate(db, user.id, audio_refs, "audio")
    clips = _reference_clips(db, user.id, row_model, explicit, tail=how == CONTINUE_BY_REFERENCE)
    skills = _video_skills.requested(db, user.id, "" if prompt_as_is else words, skill_ids)
    found = None
    if element_references and not prompt_as_is:
        # The elements the words and the skills name bring their files (``videos.element_refs``): after the
        # user's own, within the model's limits, none beside a frame — the left out said. Words sent
        # as they are name none: a quoted start sends its set as it is (``element_references=False``).
        from app.services.videos import element_refs

        found = element_refs.resolve(db, user, row_model, words,
                                     [*_video_skills.load(db, user.id, skills), *element_skills],
                                     frames, (photos, clips, audios))
        # A voice element's sample joins the audio, within the model's limits, the rest left out.
        photos, clips, audios = found.photos, found.clips, found.audios
    if how == CONTINUE_BY_REFERENCE and not audios and row_model.takes_reference_audio:
        # No voice given or named for this part: the one its clip was made with goes on (a voice drifts otherwise).
        audios = _videos_refs.validate(db, user.id, _source_audios(db, user.id, continued, row_model), "audio")
    try:
        validate_reference_audio(row_model, [a.seconds for a in audios])
    except VideoChoiceError as exc:
        detail = {"code": exc.code}
        if exc.code == "reference_audio_length":
            detail.update(min=REFERENCE_AUDIO_MIN_SECONDS, max=row_model.max_reference_audio_seconds)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail) from None
    if post is None:
        require_library_room(db, user, resolution, duration_s)
    price = Decimal(price_credits(row_model, resolution=resolution, aspect=aspect, seconds=duration_s,
                                  sound=sound, photos=len(frames),
                                  reference_seconds=reference_billed_seconds([c.seconds for c in clips])))
    return Resolved(model=row_model, words=words, aspect=aspect, duration_s=duration_s,
                    resolution=resolution, sound=sound, frames=frames, start=start, end=end, clips=clips,
                    photos=photos, audios=audios, skills=skills, post=post, segment_id=segment_id if post is not None else None,
                    target_unplaced=bool(target_unplaced) and post is not None, price=price,
                    element_map=found.mapping if found else [], left_out=found.left_out if found else [],
                    items=found.items if found else [], continues=continued, continues_by=how)


def request_generation(
    db: Session,
    user: User,
    *,
    model: Optional[str] = None,
    prompt: str = "",
    aspect: Optional[str] = None,
    duration_s: Optional[int] = None,
    resolution: Optional[str] = None,
    sound: Optional[bool] = None,
    start_ref=None,
    end_ref=None,
    target: str = "library",
    post_id: Optional[uuid.UUID] = None,
    segment_id: Optional[uuid.UUID] = None,
    target_unplaced: bool = False,
    session_id: Optional[str] = None,
    folder_id: Optional[uuid.UUID] = None,
    replace_media_id: Optional[uuid.UUID] = None,
    idempotency_key: uuid.UUID,
    source: Optional[str] = None,
    offer_id: Optional[uuid.UUID] = None,
    post_text: Optional[str] = None,
    skill_ids: Sequence = (),
    auto_skills: bool = False,
    reference_videos: Sequence = (),
    reference_photos: Sequence = (),
    reference_audios: Sequence = (),
    element_references: bool = True,
    prompt_as_is: bool = False,
    continue_video=None,
    on_resolved: Optional[Callable[[Resolved], None]] = None,
    batch: int = 1,
) -> tuple[VideoGeneration, bool]:
    """Write a queued generation and enqueue its submit, or answer the one this key made:
    ``(row, created)``. ``start_ref`` / ``end_ref``: ``{kind, id}`` of a chat photo, a
    post's media or a library file (an image). The checks are :func:`resolve_request`'s.

    ``target="post"`` needs ``post_id`` (the user's, editable, not mid-publish) and
    takes ``segment_id`` (a saved thread part; part 1 when none), ``target_unplaced`` (a part
    only the composer has) and ``replace_media_id`` (a video of that post a regenerate
    replaces — its part when none was named; anything else 422 ``replace_not_found``); the
    part's networks must take one more video, that one left out (422 ``media_rules`` with
    the rule's ``issues``), before anything is spent. ``post_text``: the composer's unsaved
    text of the part, for the prompt writer (else the stored text).

    ``target="chat"`` (S3) needs ``session_id``, one of the user's chats, and nothing of a
    post or a folder (422 ``chat_takes_no_post``): the clip becomes a video of that chat
    ("Video N") and a library file (``store.in_chat``). ``offer_id``: the chat offer card
    it came from (``sessions/video_offers`` reads its generation by it); its live or made generation
    (:func:`by_offer`) is answered whatever the key and settings sent — nothing enqueued, held or charged.

    Skills (``videos.skills``): ``skill_ids`` (the composer's chips, MCP's
    ``skill``) and the ``/slug``s the words type, of the user's general or video skills, are
    kept on the row; ``auto_skills`` (a chat's video) lets the submit add the router's picks.
    ``reference_videos``: ``[{kind: library|post_media|chat_video, id}]`` the model follows —
    only a model with ``takes_reference_video`` (422 ``reference_not_supported``), at most its
    count (``too_many_references``) and seconds (``reference_too_long``), each the user's live
    video (``reference_unavailable``, ``reference_not_video``). The ``@slug`` elements the words and skills
    name bring their photos and videos after the request's own (``videos.element_refs``: within the model's
    limits, none beside a frame, the rest left out) — unless ``element_references`` is False: a quoted start
    (the chat card, MCP / API, the Generate video window) sends the whole set its quote froze, so an item edited
    since adds nothing unagreed (``video_ops._checked`` compares). Their seconds join the price
    (``models.price_credits(reference_seconds=…)``).
    ``reference_photos``: ``[{kind: chat_photo|post_media|library, id}]`` the clip shows (a logo, a product, a
    character) — only a model with ``takes_reference_photos`` (422 ``reference_photo_not_supported``
    with the ``models`` that take one: never dropped), at most its ``max_reference_photos``
    (``too_many_reference_photos`` with ``max``), each the user's live image (``reference_unavailable``,
    ``reference_not_image``). They add nothing to the price.
    ``reference_audios``: ``[{kind: library|post_media, id}]`` the clip's sound follows (a beat, a voice, a song)
    only a model with ``takes_reference_audio`` (422 ``reference_audio_not_supported`` with the
    ``models`` that take it), at most its ``max_reference_audios`` (``too_many_reference_audios`` with ``max``), each
    the user's live audio (``reference_unavailable``, ``reference_not_audio``) in MP3 or WAV
    (``reference_audio_format``), each 2 s or longer and all at most ``max_reference_audio_seconds`` together
    (``reference_audio_length`` with ``min`` / ``max``). They add nothing to the price.
    A start or end frame with reference videos, photos or audio given is 422 ``frame_with_references`` (Seedance drops
    the references beside a frame); an ``@slug`` item's files are left out beside one.

    ``prompt_as_is`` (a chat offer card's checked prompt; web, MCP, API): the words are the
    prompt the model gets, kept as ``sent_prompt`` here — the submit sends it unchanged: no writer, no router,
    no skills' instructions, no ``@slug`` videos (empty words: ``prompt_required``). ``skill_ids`` are kept.

    ``continue_video``: the clip this one continues (:func:`resolve_request`), kept as ``continue_ref``.

    ``on_resolved``: called with the checked request (:class:`Resolved`) before anything is written — a caller
    reads its ``element_map`` and ``left_out`` there.

    ``batch``: this start is the first of that many variants (:func:`request_variants`): the limits and the
    credits are checked for all of them at once."""
    from app.services.plan_limits import plan_features, trial_caps
    from app.services.plan_limits.extra_credits import acquire_credits_lock

    existing = by_key(db, user.id, idempotency_key) or by_offer(db, user.id, offer_id)
    if existing is not None:
        return existing, False

    r = resolve_request(
        db, user, model=model, prompt=prompt, aspect=aspect, duration_s=duration_s,
        resolution=resolution, sound=sound, start_ref=start_ref, end_ref=end_ref, target=target, post_id=post_id,
        segment_id=segment_id, target_unplaced=target_unplaced, session_id=session_id, folder_id=folder_id,
        replace_media_id=replace_media_id, skill_ids=skill_ids, reference_videos=reference_videos,
        reference_photos=reference_photos, reference_audios=reference_audios, element_references=element_references,
        prompt_as_is=prompt_as_is, continue_video=continue_video,
    )
    if on_resolved is not None:  # a chat card says what the set left out (``sessions.video_turn``)
        on_resolved(r)
    post = r.post

    acquire_credits_lock(db, user.id)
    # The same key, or the same offer under another key (two tabs), pressed twice at once: the second waited on
    # the lock for the first's commit.
    existing = by_key(db, user.id, idempotency_key) or by_offer(db, user.id, offer_id)
    if existing is not None:
        db.commit()
        return existing, False
    _require_hourly_room(db, user.id, batch)
    _require_running_room(db, user.id, batch)
    if not r.model.subscription:  # made on the user's local subscription: 0 credits, nothing held
        plan_features.require_video_resolution(user, r.resolution)
        trial_caps.require_video(db, user, r.price, batch)
        _require_credits(db, user, r.price * batch)
    created = db.execute(
        pg_insert(VideoGeneration.__table__)
        .values(
            id=uuid.uuid4(), user_id=user.id, status="queued", model=r.model.id,
            prompt=r.words, aspect=r.aspect,
            duration_s=r.duration_s, resolution=r.resolution, sound=r.sound,
            start_ref=r.start.as_json() if r.start else None, end_ref=r.end.as_json() if r.end else None,
            skills=r.skills or None, reference_videos=[c.as_json() for c in r.clips] or None,
            reference_photos=[p.as_json() for p in r.photos] or None,
            reference_audios=[a.as_json() for a in r.audios] or None,
            continue_ref=r.continues.as_json() if r.continues is not None else None,
            # Sent as it is: the submit reads a set sent_prompt as the prompt (``pipeline.run_submit``).
            sent_prompt=r.words if prompt_as_is else None,
            target=target, folder_id=folder_id if post is None else None,
            post_id=post.id if post is not None else None,
            segment_id=r.segment_id, target_segment_id=r.segment_id,
            target_unplaced=r.target_unplaced,
            replace_media_id=replace_media_id if post is not None else None,
            session_id=session_id if target == "chat" else None,
            price_credits=r.price, credits_charged=Decimal("0"), idempotency_key=idempotency_key,
            source=(source or None) and source[:16], offer_id=offer_id,
        )
        .on_conflict_do_nothing(constraint="uq_video_generations_user_key")
        .returning(VideoGeneration.__table__.c.id)
    ).first() is not None
    db.commit()
    row = by_key(db, user.id, idempotency_key)
    if created:
        try:
            # The composer's unsaved text of the part, for the prompt writer (a task argument, as
            # an AI image's ``post_text``: never stored); a chat's video lets the router pick skills.
            enqueue_submit(row.id, **({"post_text": post_text} if post is not None and post_text is not None else {}),
                           **({"auto_skills": True} if auto_skills and not prompt_as_is else {}))
        except Exception:
            logger.error("AI video: submit not queued for %s", row.id, exc_info=True,
                         extra={"failure_kind": "ai_video_queue"})
            mark_failed(db, row.id, "internal_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"code": "queue_unavailable"}
            ) from None
        if not prompt_as_is:  # verbatim words put no element in (a chat card's: counted when it was made)
            _capture_elements_used(db, user.id, r, source, row.id)
    return row, created


def variant_keys(key: uuid.UUID, variants: int) -> list[uuid.UUID]:
    """The idempotency keys of a start's variants: its own, then one derived per further take (a replay finds them)."""
    return [key, *(uuid.uuid5(key, f"variant-{i}") for i in range(1, variants))]


def request_variants(
    db: Session, user: User, variants: int = 1, *, idempotency_key: uuid.UUID, **request,
) -> list[tuple[VideoGeneration, bool]]:
    """``variants`` takes of one ask (1 to :data:`MAX_VARIANTS`, else 422 ``variants_out_of_range``), each its own
    generation by :func:`request_generation`: ``[(row, created)]`` in order. The first checks the limits and the
    credits for all of them; on a post only the first takes ``replace_media_id``, the others are added beside it.

    The first take runs and is charged by then, so a later one refused is no refusal of the ask: answered as one,
    the user would start the whole ask again and pay for the first twice. It is left out, or stands as failed."""
    if not 1 <= int(variants or 1) <= MAX_VARIANTS:
        raise _refuse("variants_out_of_range")
    keys = variant_keys(idempotency_key, int(variants or 1))
    out = [request_generation(db, user, idempotency_key=keys[0], batch=len(keys), **request)]
    others = {**request, "replace_media_id": None, "offer_id": None, "on_resolved": None}
    for key in keys[1:]:
        try:
            out.append(request_generation(db, user, idempotency_key=key, **others))
        except HTTPException as exc:
            logger.warning("AI video: a further take of %s not started: %s", keys[0], exc.detail)
            db.rollback()
            failed = by_key(db, user.id, key)
            if failed is not None:
                out.append((failed, True))
    return out


def _capture_elements_used(db: Session, user_id, r: Resolved, source: Optional[str], key) -> None:
    """``element_used`` for each element the clip's words and skills name, once per generation:
    the surface ``mcp`` / ``api`` for an AI app's, else ``video``."""
    from app.services.videos import element_refs
    from app.services.videos import skills as video_skills

    try:
        # A quoted set sent as it is (``element_references=False``) carries no items: named again from the words
        # and the skills' instructions, as the quote named them.
        items = r.items or element_refs.named(db, user_id, r.words, video_skills.load(db, user_id, r.skills))
    except Exception:  # noqa: BLE001 - analytics never fails a started video
        logger.debug("element_used: elements unread", exc_info=True)
        db.rollback()
        return
    element_refs.capture_used(user_id, items, source if source in ("mcp", "api") else "video", key)


def _reference_photos(db: Session, user_id, refs: list) -> list:
    """The reference photos, each checked as the caller's live image (422 ``reference_unavailable``,
    ``reference_not_image``); the count was checked against the model before."""
    if not refs:
        return []
    _references.validate(db, user_id, refs, len(refs))
    return [_references.Reference(r.kind, r.id) for r in refs]


def _reference_clips(db: Session, user_id, model, explicit: list, *, tail: bool = False) -> list:
    """The clips the request names, each checked, with its seconds. Past the model's count or seconds: 422
    ``too_many_references`` / ``reference_too_long``. (The elements' join after them: ``videos.element_refs``.)
    ``tail``: the first is the clip continued — longer than the model follows, its last seconds go (priced so)."""
    from app.services.videos import references as refs

    clips = refs.validate(db, user_id, explicit)
    if tail and clips:
        clips[0] = refs.tail_of(clips[0], min(model.max_reference_seconds, CONTINUE_TAIL_SECONDS))
    try:
        validate_references(model, [c.seconds for c in clips])
    except VideoChoiceError as exc:
        raise _refuse(exc.code) from None
    return clips


def _made_with(db: Session, user_id, clip) -> Optional[str]:
    """The model the user's clip was made with (its newest generation that stored it; a retired one's stand-in), or
    None (their own upload)."""
    made = _made_by(db, user_id, clip)
    found = known_model(made.model) if made is not None else None
    row = get_model(found.id) if found is not None else None  # a subscription model whose provider is off: None
    return row.id if row is not None and continues_by(row) is not None else None


def _source_audios(db: Session, user_id, clip, model: VideoModel) -> list:
    """The reference audios (a voice Element's sample, the user's own) the clip was made with, still the user's live
    files, at most as many as ``model`` takes: a Seedance continuation keeps part 1's voice unasked (
    "…"). None for a model
    that extends by its own task (``continue_task``): it takes the clip alone and keeps its voice; a sample beside it
    makes a plain reference request, which starts the scene over (HappyWan, two real clips of two)."""
    from app.services.videos import references as _videos_refs

    if model.continue_task:
        return []
    made = _made_by(db, user_id, clip)
    maker = known_model(made.model) if made is not None else None
    if maker is None or not maker.takes_reference_audio:
        return []  # an upload, an edit (its audios are a laid-over track, music too) or a model with no voice
    kept = []
    for ref in _videos_refs.parse([a for a in made.reference_audios or []
                                   if isinstance(a, dict)], _videos_refs.AUDIO_KINDS)[:model.max_reference_audios]:
        try:
            _videos_refs.validate(db, user_id, [ref], "audio")
        except HTTPException:
            continue  # deleted since: the new part goes without it
        kept.append(ref)
    return kept


def _made_by(db: Session, user_id, clip) -> Optional[VideoGeneration]:
    """The user's newest succeeded generation that made ``clip`` (a library clip put into the chat: its library
    file's), or None (their own upload)."""
    column = {"chat_video": VideoGeneration.chat_attachment_id, "post_media": VideoGeneration.media_id}.get(
        clip.kind, VideoGeneration.asset_id)
    found = db.query(VideoGeneration).filter(
        VideoGeneration.user_id == user_id, column == clip.id, VideoGeneration.status == "succeeded",
    ).order_by(VideoGeneration.created_at.desc()).first()
    library_id = clip.id if clip.kind == "library" else None
    if found is None and clip.kind == "chat_video":
        # A library clip put into the chat: its library file's generation.
        from app.models.chat_attachment import ChatAttachment

        library_id = db.query(ChatAttachment.source_asset_id).filter(
            ChatAttachment.id == clip.id, ChatAttachment.user_id == user_id).scalar()
    if found is None and clip.kind == "post_media":
        # A library clip put on a draft (attached or copied, a new media id): its library file's.
        from app.models.post_media import PostMedia

        library_id = db.query(PostMedia.asset_id).filter(
            PostMedia.id == clip.id, PostMedia.user_id == user_id).scalar()
    if found is None and library_id is not None:
        found = db.query(VideoGeneration).filter(
            VideoGeneration.user_id == user_id,
            (VideoGeneration.stored_asset_id == library_id) | (VideoGeneration.asset_id == library_id),
            VideoGeneration.status == "succeeded").order_by(VideoGeneration.created_at.desc()).first()
    return found


def _default_model() -> str:
    from app.services.videos.models import DEFAULT_MODEL

    return DEFAULT_MODEL


def enqueue_submit(generation_id, **kwargs) -> None:
    from app.tasks.videos import submit_video

    submit_video.delay(str(generation_id), **kwargs)


def enqueue_poll(generation_id, countdown: int) -> None:
    from app.tasks.videos import poll_video

    poll_video.apply_async(args=[str(generation_id)], countdown=countdown)


def by_key(db: Session, user_id, key: uuid.UUID) -> Optional[VideoGeneration]:
    return db.query(VideoGeneration).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.idempotency_key == key,
    ).first()


def by_offer(db: Session, user_id, offer_id: Optional[uuid.UUID]) -> Optional[VideoGeneration]:
    """The chat offer's generation a new start would pay for again: the newest of ``offer_id`` that is
    made or open and live. A failed one, or one open past :data:`VIDEO_STALE_AFTER` (a dead worker's), is none:
    the offer's Try again makes a new one. None without an ``offer_id``."""
    if offer_id is None:
        return None
    return db.query(VideoGeneration).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.offer_id == offer_id,
        or_(VideoGeneration.status == "succeeded", _live_clause(_now())),
    ).order_by(VideoGeneration.created_at.desc()).first()


def get_generation(db: Session, user_id, generation_id: uuid.UUID) -> VideoGeneration:
    """The owner's generation (404 otherwise). One left open past the stale line is closed
    here (:func:`close_stale`); one whose worker died is picked up again
    (``pipeline.revive``)."""
    from app.services.videos import pipeline

    row = db.query(VideoGeneration).filter(
        VideoGeneration.id == generation_id, VideoGeneration.user_id == user_id,
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generation not found")
    close_stale(db, [row])
    pipeline.revive(db, row)
    return row


def of_posts(db: Session, user_id, post_id=None) -> list[VideoGeneration]:
    """The user's post videos nobody may see on the post yet, newest first: those still being made, and those of the
    last :data:`UNPLACED_SHOWN_FOR` their post could not take, while the library holds them and the post still does
    not. A window or an app opened anew follows these instead of paying for the same clip again. ``post_id``: that
    post's alone."""
    from app.models.post_media import PostMedia
    from app.services.videos import pipeline

    close_stale(db, user_id=user_id)
    now = _now()
    put_since = db.query(PostMedia.id).filter(
        PostMedia.post_id == VideoGeneration.post_id, PostMedia.asset_id == VideoGeneration.asset_id).exists()
    in_library = db.query(MediaAsset.id).filter(
        MediaAsset.id == VideoGeneration.asset_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    ).exists()
    rows = db.query(VideoGeneration).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.target == "post",
        VideoGeneration.post_id == post_id if post_id is not None else VideoGeneration.post_id.isnot(None),
        or_(VideoGeneration.status.in_(VIDEO_OPEN_STATUSES),
            and_(VideoGeneration.status == "succeeded", VideoGeneration.placed.is_(False),
                 VideoGeneration.created_at > now - UNPLACED_SHOWN_FOR, in_library, ~put_since)),
    ).order_by(VideoGeneration.created_at.desc()).all()
    for row in rows:
        pipeline.revive(db, row)
    return [row for row in rows if row.status != "failed"]


def close_stale(db: Session, rows: Optional[Sequence[VideoGeneration]] = None, *, user_id=None) -> list:
    """Close open generations whose last step (request, submit, finalize claim) is past
    ``VIDEO_STALE_AFTER`` as ``timeout``, charging nothing: ``rows`` (they read their new
    state), else every such row of ``user_id``, else every such row. One whose result already
    landed in the library is settled instead (``pipeline.settle_landed``: charged, ``succeeded``).
    The ids closed."""
    from app.services.videos import pipeline, subscription

    now = _now()
    where = [VideoGeneration.status.in_(VIDEO_OPEN_STATUSES), ~_live_clause(now)]
    if rows is not None:
        stale = [row for row in rows if _is_stale(row, now)]
        if not stale:
            return []
        where.append(VideoGeneration.id.in_([row.id for row in stale]))
    elif user_id is not None:
        where.append(VideoGeneration.user_id == user_id)
    closed_rows = db.execute(
        update(VideoGeneration).where(*where, ~pipeline.landed_clause())
        .values(status="failed", error_code="timeout", finished_at=now)
        .returning(VideoGeneration.id, VideoGeneration.model)
    ).all()
    db.commit()
    closed = [generation_id for generation_id, _ in closed_rows]
    for generation_id, model in closed_rows:
        if subscription.provider_of(model):  # the bridge drops its job, freeing the subscription
            pipeline.forget_job(db, generation_id)
    landed = db.query(VideoGeneration.id).filter(*where, pipeline.landed_clause()).all()
    for (generation_id,) in landed:
        pipeline.settle_landed(db, generation_id, *where)
    for row in rows or ():
        db.refresh(row)
    for generation_id in closed:
        logger.error("AI video generation %s never finished", generation_id,
                     extra={"failure_kind": "ai_video_stale"})
    return list(closed)


def mark_failed(db: Session, generation_id, code: str) -> bool:
    """Close an open generation as ``code`` (nothing charged); False when it was not open, or its
    result already landed in the library (``pipeline.fail`` settles that one)."""
    from app.services.videos import pipeline

    db.rollback()
    done = db.execute(
        update(VideoGeneration)
        .where(VideoGeneration.id == generation_id, VideoGeneration.status.in_(VIDEO_OPEN_STATUSES),
               ~pipeline.landed_clause())
        .values(status="failed", error_code=code, finished_at=_now())
    ).rowcount
    db.commit()
    return bool(done)


def asset_of(db: Session, row: VideoGeneration) -> Optional[MediaAsset]:
    """A library result's file while it is in the library (deleted there: None)."""
    if row.asset_id is None:
        return None
    return db.query(MediaAsset).filter(
        MediaAsset.id == row.asset_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    ).first()


def media_of(db: Session, row: VideoGeneration):
    """A post result's media while it is on its post (removed there: None)."""
    from app.models.post_media import PostMedia

    if row.media_id is None:
        return None
    return db.query(PostMedia).filter(PostMedia.id == row.media_id).first()


def frame_count(row: VideoGeneration) -> int:
    return int(row.start_ref is not None) + int(row.end_ref is not None)
