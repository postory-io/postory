"""What ``generate_video`` and ``get_video_generation`` DO — the DB half of
``mcp/tools_videos.py``.

The clips are the web dialog's (``services/videos``): the same models and
prices, the same request (``jobs.request_generation``: its checks, the hourly and
running limits and the credit check against the shown price less every open hold,
under the credits lock), the same worker and the same charge — at the price the server gives
(``services/ai_prices``), never more than the price shown, only for a clip that was stored. This module adds
the paid-start handshake ``image_ops`` takes (product decisions 3.6, 3.8):

* :func:`quote` checks what a start would check — the choice the model takes, the
  photos, the destination and its room, the limits, the balance — prices it and mints
  a single-use, chat-approved confirmation (``confirm_store``, kind ``video``) bound
  to the user, the grant and the whole resolved request;
* :func:`start` spends it after the user's yes. A retry of the same token from the
  same grant answers the generation it made (its ``idempotency_key`` is derived from
  the token and the grant) BEFORE the token is consumed; another grant or another
  request beside it is a mismatch; a token of another kind is refused unburnt;
* :func:`read` is one generation's answer: status, price, charge, the clip's library
  id and URL.

What the request leaves empty is resolved at the quote as ``request_generation``
resolves it (the model's defaults), and the
start passes every value explicitly, so the clip made is the one priced.

``start_image`` / ``end_image`` are an id the caller has: a library file's
``asset_id``, a draft's ``media_id`` or a Postory chat photo's id — told apart by the
row of the user's that has it (never by text), then checked by ``images.references``.
``reference_videos`` are such ids of videos a Seedance model follows
(``videos.references``; an ``@slug`` element's videos join them), priced at the quote;
``reference_images`` such ids of images a model with ``takes_reference_photos`` puts in the scene
(a logo, a product), each checked as a frame is, at the same price; ``reference_audio`` such ids of
MP3 / WAV audio a model with ``takes_reference_audio`` follows, beside a reference image or video (``_audios``), at
the same price;
``skill`` a general or video skill the clip follows (``videos.skills``), at the same price; with none, the clip
takes those its words fit from every skill that is on (the pick at the submit).

Where it goes: the media library (``folder`` optional), or a draft's part
(``post_id``, ``part``) once the store takes a post target
(``jobs.STORED_TARGETS``); until then a ``post_id`` is ``target_not_supported``.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException

from app.mcp import confirm_store, live_start, model_defaults
from app.mcp.errors import McpFailure, Unavailable
from app.mcp.gates import require_writer
from app.mcp.image_ops import _NO_FOLDER, _balance, _credits, _folder_of, _sent_folder
from app.services import model_choice
from app.services.plan_limits import plan_features, trial_caps
from app.services.videos.catalog import registry as _video_registry
from app.services.videos.models import expected_seconds
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: The namespace a token's generation key is derived in.
NAMESPACE_VIDEO = uuid5(NAMESPACE_URL, "https://postory.io/mcp/generate_video")
QUOTE_NOTE = (
    "Show the user the price and how long it takes (`takes`); call generate_video with only this "
    "confirmation_token after an explicit yes."
)
#: The tool's answer states, by the row's status.
STATES = {
    "queued": "pending", "running": "pending", "finalizing": "pending",
    "succeeded": "succeeded", "failed": "failed",
}

#: A refusal of the request itself (``request_generation``'s and ``validate_choice``'s
#: codes), in words for the caller; the code is what it branches on.
_MESSAGES = {
    "prompt_required": "Say what should happen in prompt, or give a start_image.",
    "prompt_too_long": "prompt is too long.",
    "model_unknown": "Unknown video model.",
    "model_retired": "{name} is no longer offered: quote again with the model in replacement (its price and options "
    "differ), or another in models.",
    "aspect_not_supported": "This model does not make that aspect_ratio: model_options lists what it takes.",
    "duration_not_supported": "This model does not make that duration: model_options lists what it takes.",
    "resolution_not_supported": "This model does not make that resolution: model_options lists what it takes.",
    "sound_not_supported": "This model always makes sound: leave sound out, or pick another model.",
    "frame_not_supported": "This model takes no end_image: model_options lists the frames it takes.",
    "reference_unavailable": "start_image, end_image or a reference_images id is no live image of this user's: "
    "give a library file's id or a draft's media id.",
    "reference_not_image": "start_image, end_image and reference_images must be images, not videos.",
    "target_not_supported": "A video cannot go on a draft yet: make it in the media library (no post_id), then "
    "attach it to the draft.",
    "reference_not_supported": "This model takes no reference video: use a model whose models entry has "
    "takes_reference_video, or leave reference_videos out.",
    "too_many_references": "Too many reference videos for this model: model_options lists max_reference_videos.",
    "reference_too_long": "The reference videos are longer together than this model takes: model_options lists "
    "max_reference_seconds.",
    "reference_not_video": "reference_videos must be videos: a library file's id, a draft's media id or a chat "
    "video's id.",
    "reference_photo_not_supported": "This model can't put a photo into the video (it only starts from one): "
    "use a model in models, or give the photo as start_image.",
    "too_many_reference_photos": "Too many reference_images for this model: model_options lists "
    "max_reference_photos.",
    "reference_audio_not_supported": "This model takes no reference audio: use a model in models, or leave "
    "reference_audio out.",
    "too_many_reference_audios": "Too many reference_audio files for this model: model_options lists "
    "max_reference_audios.",
    "reference_audio_length": "Each reference_audio file must be 2 seconds or longer, and all of them together at "
    "most max_reference_audio_seconds (model_options).",
    "reference_audio_format": "reference_audio must be MP3 or WAV: the model reads no M4A or OGG.",
    "reference_not_audio": "reference_audio must be audio files: a library file's id or a draft's media id.",
    "frame_with_references": "A clip takes a start_image/end_image or reference_videos/reference_images/"
    "reference_audio, not both: "
    "the model keeps the frame and drops the references. Leave the frame out to put the photo into the scene or "
    "follow the video, or leave the references out to start on the photo.",
}
#: The codes that name a choice the model does not take: the refusal lists its own.
_CHOICE_CODES = frozenset({
    "aspect_not_supported", "duration_not_supported", "resolution_not_supported", "sound_not_supported",
    "frame_not_supported", "reference_not_supported", "too_many_references", "reference_too_long",
    "reference_photo_not_supported", "too_many_reference_photos", "reference_audio_not_supported",
    "too_many_reference_audios", "reference_audio_length",
})
#: The refusals of the reference videos themselves (``videos.references``).
_REFERENCE_CODES = frozenset({
    "reference_not_supported", "too_many_references", "reference_too_long", "reference_not_video",
    "reference_not_audio", "reference_audio_format", "reference_audio_length",
})


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def key_for(token: str, grant_id=None) -> UUID:
    """The generation key one confirmation token maps to FOR ONE GRANT (``image_ops.key_for``)."""
    material = f"{hashlib.sha256(token.encode()).hexdigest()}:{grant_id or ''}"
    return uuid5(NAMESPACE_VIDEO, material)


def _options(model) -> dict:
    return {
        "aspects": list(model.aspects), "durations": list(model.durations),
        "resolutions": list(model.resolutions), "sound": model.sound, "frames": len(model.frames),
        "takes_reference_video": model.takes_reference_video,
        **({"max_reference_videos": model.max_reference_videos, "max_reference_seconds": model.max_reference_seconds}
           if model.takes_reference_video else {}),
        "takes_reference_photos": model.takes_reference_photos,
        **({"max_reference_photos": model.max_reference_photos} if model.takes_reference_photos else {}),
        "takes_reference_audio": model.takes_reference_audio,
        **({"max_reference_audios": model.max_reference_audios,
            "max_reference_audio_seconds": model.max_reference_audio_seconds} if model.takes_reference_audio else {}),
        "continues_by": model.continues_by, "prompt_max": model.prompt_max,
    }


def _refuse(code: str, model=None) -> McpFailure:
    fields = {"model": model.id, "model_options": _options(model)} if model is not None and code in _CHOICE_CODES else {}
    if code == "reference_photo_not_supported":
        from app.services.videos.models import photo_reference_models

        fields["models"] = photo_reference_models()
    if code == "reference_audio_not_supported":
        from app.services.videos.models import audio_reference_models

        fields["models"] = audio_reference_models()
    return McpFailure(_MESSAGES.get(code, "Postory refused this video request."), code=code, **fields)


def _coded(exc: HTTPException) -> Optional[str]:
    """A service refusal's code (``{"detail": {"code": …}}`` or a coded exception)."""
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code
    detail = exc.detail
    return detail.get("code") if isinstance(detail, dict) else None


# --------------------------------------------------------------------------- #
# the request, checked
# --------------------------------------------------------------------------- #
def _frame(db, user_id, raw: Optional[str]) -> Optional[dict]:
    """``start_image`` / ``end_image`` as a ``{kind, id}`` reference: the row of the
    user's that has this id says which kind; then the live-image check."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia
    from app.services.images import references

    if not raw:
        return None
    try:
        frame_id = UUID(str(raw).strip())
    except ValueError:
        raise _refuse("reference_unavailable") from None
    kind = None
    for model, name in ((MediaAsset, references.LIBRARY), (PostMedia, references.POST_MEDIA),
                        (ChatAttachment, references.CHAT_PHOTO)):
        if db.query(model.id).filter(model.id == frame_id, model.user_id == user_id).first() is not None:
            kind = name
            break
    if kind is None:
        raise _refuse("reference_unavailable")
    try:
        references.validate(db, user_id, references.parse([{"kind": kind, "id": str(frame_id)}]), 1)
    except HTTPException as exc:
        raise _refuse(_coded(exc) or "reference_unavailable") from exc
    return {"kind": kind, "id": str(frame_id)}


def _photos(db, user_id, request: dict) -> list[dict]:
    """``reference_images`` as ``{kind, id}`` references, each checked as a frame is (:func:`_frame`), once each."""
    out: list[dict] = []
    for raw in request.get("reference_images") or ():
        ref = _frame(db, user_id, raw)
        if ref is not None and ref not in out:
            out.append(ref)
    return out


def _audios(db, user_id, request: dict) -> list:
    """``reference_audio`` ids as ``videos.references.VideoRef`` with their seconds: each the user's live MP3 / WAV
    (a library file or a draft's media), once each; else the start's refusal (``reference_unavailable``,
    ``reference_not_audio``, ``reference_audio_format``)."""
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia
    from app.services.videos import references

    given: list[dict] = []
    for raw in request.get("reference_audio") or ():
        try:
            audio_id = UUID(str(raw).strip())
        except ValueError:
            raise _refuse("reference_unavailable") from None
        kind = next((name for model, name in ((MediaAsset, references.LIBRARY), (PostMedia, references.POST_MEDIA))
                     if db.query(model.id).filter(model.id == audio_id, model.user_id == user_id).first() is not None),
                    None)
        if kind is None:
            raise _refuse("reference_unavailable")
        given.append({"kind": kind, "id": str(audio_id)})
    try:
        return references.validate(db, user_id, references.parse(given, references.AUDIO_KINDS), "audio")
    except HTTPException as exc:
        raise _refuse(_coded(exc) or "reference_unavailable") from exc


def _clip_kind(db, user_id, clip_id: UUID) -> Optional[str]:
    """Which of the user's rows has this id: a library file, a draft's media, a chat's video."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia
    from app.services.videos import references

    for model, name in ((MediaAsset, references.LIBRARY), (PostMedia, references.POST_MEDIA),
                        (ChatAttachment, references.CHAT_VIDEO)):
        if db.query(model.id).filter(model.id == clip_id, model.user_id == user_id).first() is not None:
            return name
    return None


def _continuation(db, user_id, request: dict, preferred: Optional[str] = None) -> tuple[Optional[dict], Optional[str]]:
    """``continue_video``: ``(the clip {kind, id}, how its model continues it)``, the request filled in
    as ``jobs.resolve_request`` fills it — no model named: the clip's own, else ``preferred`` (the user's
    chosen one) when it continues videos; its shape; on Seedance the clip first among
    ``reference_videos`` (priced by its length). ``(None, None)`` when none is asked. Refusals as the request's."""
    from app.services.videos import jobs, references
    from app.services.videos.models import (
        DEFAULT_MODEL, continue_models, continues_by, get_model, nearest_aspect, nearest_resolution,
    )

    raw = request.get("continue_video")
    if not raw:
        return None, None
    try:
        clip_id = UUID(str(raw).strip())
    except ValueError:
        raise _refuse("reference_unavailable") from None
    kind = _clip_kind(db, user_id, clip_id)
    if kind is None:
        raise _refuse("reference_unavailable")
    ref = {"kind": kind, "id": str(clip_id)}
    try:
        clip = references.validate(db, user_id, references.parse([ref]))[0]
    except HTTPException as exc:
        raise _refuse(_coded(exc) or "reference_unavailable") from exc
    if preferred and continues_by(get_model(preferred)) is None:
        preferred = None
    request["model"] = request.get("model") or jobs._made_with(db, user_id, clip) or preferred or DEFAULT_MODEL
    model = get_model(request["model"])
    how = continues_by(model) if model is not None else None
    if model is not None and how is None:
        raise McpFailure("This model can't continue a video. Use one of: " + ", ".join(continue_models()) + ".",
                         code="continue_not_supported", models=continue_models())
    if how is not None and not (request.get("prompt") or "").strip():
        # The start would refuse it (``jobs.resolve_request``: no words and no start photo of the caller's), so the
        # quote does, before a token is minted.
        raise McpFailure("Say in prompt what happens next in the continuation.", code="prompt_required")
    if how == "frame" and request.get("start_image"):
        raise McpFailure("A continuation starts on the video's last frame: no start_image beside it.",
                         code="continue_with_start_frame")
    if model is not None:
        size = references.shape(db, user_id, clip)
        request["aspect_ratio"] = nearest_aspect(model, *size) or request.get("aspect_ratio")
        request["resolution"] = request.get("resolution") or nearest_resolution(model, *size)
    if how == "reference":
        request["reference_videos"] = list(dict.fromkeys([str(clip_id), *(request.get("reference_videos") or [])]))
    return ref, how


def _carried(db, user_id, model, how, continued, audios) -> list:
    """The audio as the start sends it: a Seedance continuation with no voice of its own keeps the one its clip was
    made with (``jobs.resolve_request``) — free, but shown in the quote's ``reference_audio`` and
    re-checked at the start as the rest of the set (minor)."""
    if how != "reference" or audios or not continued or model is None or not model.takes_reference_audio:
        return list(audios)
    from app.services.videos import jobs, references

    clip = references.parse([{"kind": continued["kind"], "id": continued["id"]}])[0]
    return references.validate(db, user_id, jobs._source_audios(db, user_id, clip, model), "audio")


def _clips(db, user_id, request: dict, model, *, tail: bool = False) -> tuple[list[dict], list]:
    """``(the request's own as sent, the same checked)``: ``reference_videos`` (ids told apart by the row of the
    user's that has them), each the user's live video with its seconds (``jobs._reference_clips``; ``tail``: the first
    is the clip a Seedance continuation extends, past 15 s its last 15 s, as the web's). The ``@slug``
    elements' join them in :func:`_elements`."""
    from app.services.videos import jobs, references

    given = []
    for raw in request.get("reference_videos") or ():
        try:
            clip_id = UUID(str(raw).strip())
        except ValueError:
            raise _refuse("reference_unavailable") from None
        kind = _clip_kind(db, user_id, clip_id)
        if kind is None:
            raise _refuse("reference_unavailable")
        given.append({"kind": kind, "id": str(clip_id)})
    try:
        return given, jobs._reference_clips(db, user_id, model, references.parse(given), tail=tail)
    except HTTPException as exc:
        raise _refuse(_coded(exc) or "reference_unavailable", model) from exc


def _elements(db, user, model, *, prompt: str, prompt_as_is: bool, frames: list[str], photos: list[dict],
              clips: list, skill_ids: list, audios: list = ()):
    """The whole reference set (``videos.element_refs.resolve``): the request's own ``photos`` (``{kind, id}``),
    ``clips`` and ``audios`` (checked, :func:`_audios`), then the files of the elements its words and its skills
    (``skill``, typed ``/slug``s) name — a voice's sample among its audio — within
    the model's limits, none beside a frame, the rest left out. A ``prompt_as_is`` prompt (a finished one, the
    Video Director's) brings its ``@slug`` elements' files too, as the chat's does (``sessions.video_turn``); its
    typed ``/slug``s pick no skill (``jobs.request_generation``)."""
    from app.services.images import references as image_refs
    from app.services.videos import element_refs
    from app.services.videos import skills as video_skills

    own = (image_refs.parse(photos), list(clips), list(audios))
    skills = video_skills.load(db, user.id, video_skills.requested(db, user.id, "" if prompt_as_is else prompt,
                                                                   skill_ids))
    return element_refs.resolve(db, user, model, prompt, skills, frames, own)


def _choice(request: dict, frames: tuple[bool, bool], clips: Optional[list] = None,
            audios: Optional[list] = None, photos: Optional[int] = None) -> dict:
    """The clip asked, with what the request left empty filled in as
    ``request_generation`` fills it, checked against the model, and its shown price.
    ``frames``: (a start photo, an end photo); ``clips``: its reference videos (:func:`_elements`); the
    ``reference_images`` counted against the model (they add nothing to the price); ``audios``: its reference audio
    with their seconds (:func:`_audios`; None: only counted, before they are read); ``photos``: every reference photo
    the audio goes beside, the elements' too (None: the ``reference_images``)."""
    from app.services.videos.models import (
        DEFAULT_MODEL, FIRST_FRAME, LAST_FRAME, VideoChoiceError, longest_prompt, get_model, price_credits, retired,
        reference_billed_seconds, validate_choice, validate_frames_and_references, validate_reference_audio,
        validate_reference_photos, validate_references,
    )

    words = (request.get("prompt") or "").strip()
    if len(words) > longest_prompt():
        raise _refuse("prompt_too_long")
    if not words and (request.get("prompt_as_is") or not frames[0]):
        raise _refuse("prompt_required")
    from app.services.llm.local_ai import validate_model

    validate_model(request.get("model"))  # a subscription video model this caller has off: the typed refusal
    if (gone := retired(request.get("model"))) is not None:  # taken off the list: never made unasked
        raise McpFailure(_MESSAGES["model_retired"].format(name=gone[0]), code="model_retired", replacement=gone[1])
    model = get_model(request.get("model") or DEFAULT_MODEL)
    if model is not None and len(words) > model.prompt_max:  # each card's own limit
        raise _refuse("prompt_too_long")
    if model is None:
        raise _refuse("model_unknown")
    duration = request.get("duration")
    if duration is None:
        duration = model.default_duration
    aspect = request.get("aspect_ratio") or model.default_aspect
    resolution = request.get("resolution") or model.default_resolution
    sound = True if request.get("sound") is None else bool(request["sound"])
    roles = [role for role, given in ((FIRST_FRAME, frames[0]), (LAST_FRAME, frames[1])) if given]
    seconds = [c.seconds for c in clips or ()]
    try:
        validate_choice(model, aspect=aspect, seconds=duration, resolution=resolution, sound=sound, frames=roles)
        if request.get("reference_videos") and not model.takes_reference_video:
            raise VideoChoiceError("reference_not_supported")
        validate_references(model, seconds)
        photo_count = len(set(request.get("reference_images") or ()))
        validate_reference_photos(model, photo_count)
        audio_count = len(set(request.get("reference_audio") or ()))
        if audio_count and not model.takes_reference_audio:
            raise VideoChoiceError("reference_audio_not_supported")
        if audio_count > model.max_reference_audios:
            raise VideoChoiceError("too_many_reference_audios")
        validate_frames_and_references(roles, videos=len(request.get("reference_videos") or ()),
                                       photos=photo_count, audios=audio_count)
        if audios is not None:
            validate_reference_audio(model, [a.seconds for a in audios])
    except VideoChoiceError as exc:
        raise _refuse(exc.code, model) from None
    return {
        "model": model, "prompt": words, "aspect_ratio": aspect, "duration": int(duration),
        "resolution": resolution, "sound": sound, "reference_seconds": reference_billed_seconds(seconds),
        "price": price_credits(model, resolution=resolution, aspect=aspect, seconds=int(duration), sound=sound,
                               photos=len(roles), reference_seconds=reference_billed_seconds(seconds)),
    }


def _makes(request: dict, frames: tuple[bool, bool], model: str) -> bool:
    """Whether ``model``, the user's chosen one nobody named now, makes the clip as asked: else the default does."""
    try:
        _choice({**request, "model": model}, frames)
    except McpFailure:
        return False
    return True


def _destination(db, user, request: dict, choice: dict) -> dict:
    """The library folder (its room for the clip too) or the draft part the clip goes
    to, checked as a start would check it; ``{post, segment_id, folder}``."""
    from app.mcp.media_library_ops import ROOT, resolve_folder
    from app.services.videos import jobs

    post_id = request.get("post_id")
    if post_id is None:
        if request.get("part") not in (None, 1):
            raise McpFailure("part applies with a post_id only.", code="invalid_argument")
        folder = resolve_folder(db, user.id, request.get("folder"))
        jobs.require_library_room(db, user, choice["resolution"], choice["duration"])
        return {"post": None, "segment_id": None, "folder": None if folder in (None, ROOT) else folder}
    if request.get("folder"):
        raise McpFailure(
            "folder applies to a video saved to the library, not one put on a draft.", code="invalid_argument",
        )
    if "post" not in jobs.STORED_TARGETS:
        raise _refuse("target_not_supported")
    from app.mcp.drafts_ops import require_editable
    from app.services import posts as posts_service
    from app.services.posts.media_from_url import _existing_part_media, _resolve_part
    from app.services.posts.media_url_rules import _Candidate, _check_x_rule, rule_targets

    post, _connection = posts_service.get_post(db, user, UUID(str(post_id)))
    require_editable(post)
    posts_service.refuse_if_mid_publish(db, [post.id], user.id)
    part = int(request.get("part") or 1)
    segment_id = _resolve_part(post, part)
    # The draft's networks' media rule with the clip on the part, before any spend.
    _check_x_rule(
        [*_existing_part_media(db, post, part), _Candidate("video", "video/mp4")],
        "" if part == 1 else f" (part {part})", part, rule_targets(db, post), post_id=post.id,
    )
    return {"post": post, "segment_id": segment_id, "folder": None}


def _short(price: int, balance: float, *, user=None) -> McpFailure:
    from app.mcp.links import buy_url, credits_way, purchase_links_allowed

    # What the link does for THIS account: a trial starts its plan, a pack is no way for it.
    way = f"It works once the user {credits_way(user)} at buy_url." if user is not None else "See plans and credits at buy_url."
    return McpFailure(
        "This video costs more credits than this Postory account has left. "
        + (way if purchase_links_allowed() else ""),
        code="credit_limit", credits_needed=price, credits_available=balance, buy_url=buy_url(),
    )


def rate_limited(retry_after: int) -> McpFailure:
    """The hourly video limit (``videos.jobs.HOURLY_LIMIT``), with when the next start fits."""
    from app.services.videos.jobs import HOURLY_LIMIT

    return McpFailure(
        f"You have reached Postory's limit of {HOURLY_LIMIT} AI videos per hour. The next one can start in "
        f"{retry_after} seconds; a confirmation stays valid until it expires.",
        code="rate_limited", retry_after=retry_after, limit=HOURLY_LIMIT,
    )


def _too_many(limit: Optional[int] = None) -> McpFailure:
    """``limit``: an edit's own (2); none: an AI video's."""
    from app.services.videos.jobs import RUNNING_LIMIT

    limit = limit or RUNNING_LIMIT
    return McpFailure(
        f"{limit} videos of this account are being made already. Start this one when one of them is "
        "done (get_video_generation).",
        code="too_many_running", limit=limit, message_id="video_too_many_running",
    )


def _require_video(db, user, choice: dict, variants: int) -> None:
    """The plan has this resolution, and the trial this many videos at this price."""
    plan_features.require_video_resolution(user, choice["resolution"])
    trial_caps.require_video(db, user, choice["price"], variants)


def _require_room(db, user_id, starts: int = 1) -> None:
    from app.services.videos import jobs

    wait = jobs.hourly_wait(db, user_id, starts)
    if wait is not None:
        raise rate_limited(wait)
    if jobs.open_count(db, user_id) + starts > jobs.RUNNING_LIMIT:
        raise _too_many()


def _models_offer(choice: dict, frames: list[str], clips: list = (), given: bool = False,
                  photos: int = 0, audios: list = ()) -> list[dict]:
    """Every model, its options and its price for this choice (None where it cannot make it;
    an always-sound model's price with its sound). ``clips``: the reference videos, priced on a
    model that takes them; ``given``: the request named some, so a model that takes none cannot;
    ``photos``: the reference photos, which a model that takes none cannot make; ``audios`` the reference audio, the
    same."""
    from app.services.videos.models import (
        VIDEO_MODELS, VideoChoiceError, price_credits, reference_billed_seconds, validate_choice,
        validate_reference_audio, validate_reference_photos, validate_references,
    )

    seconds = [c.seconds for c in clips]
    out = []
    for m in VIDEO_MODELS.values():
        try:
            validate_choice(m, aspect=choice["aspect_ratio"], seconds=choice["duration"],
                            resolution=choice["resolution"], sound=choice["sound"] or m.sound == "always",
                            frames=frames)
            if m.takes_reference_video or given:
                validate_references(m, seconds)
            validate_reference_photos(m, photos)
            validate_reference_audio(m, [a.seconds for a in audios])
            price = price_credits(m, resolution=choice["resolution"], aspect=choice["aspect_ratio"],
                                  seconds=choice["duration"], sound=choice["sound"], photos=len(frames),
                                  reference_seconds=reference_billed_seconds(seconds) if m.takes_reference_video
                                  else 0)
        except VideoChoiceError:
            price = None
        out.append({"id": m.id, "label": m.label, "summary": m.summary, **_options(m), "price_credits": price,
                    # Made on the caller's own local subscription at 0 credits.
                    **({"subscription": m.subscription} if m.subscription else {})})
    return out


def _destination_body(dest: dict, part: int) -> dict:
    from app.mcp.links import draft_url, media_library_url

    if dest["post"] is not None:
        return {"type": "draft", "post_id": str(dest["post"].id), "part": part, "url": draft_url(dest["post"].id)}
    folder = dest["folder"]
    return {"type": "library", "folder": {"id": str(folder.id), "name": folder.name} if folder else None,
            "url": media_library_url()}


# --------------------------------------------------------------------------- #
# quote
# --------------------------------------------------------------------------- #
def quote(caller, request: dict) -> dict:
    """Price one clip, check it can start, and mint the confirmation for it."""
    from app.mcp import skill_ops
    from app.services.skills import ensure_seeded
    from app.services.videos.skills import VIDEO_KINDS

    db = _session()
    try:
        user = require_writer(db, caller)
        if request.get("skill"):
            ensure_seeded(db, user.id)  # it commits: before the quote's rows are read
        keep_model = model_defaults.keeps(caller, request)
        preferred = model_choice.video(user.agent_preferences)
        continued, how = _continuation(db, user.id, request, preferred)
        # A model that continues by frame starts on the clip's last frame: priced and checked as a start frame.
        frames_given = (bool(request.get("start_image")) or how == "frame", bool(request.get("end_image")))
        if not request.get("model") and preferred and _makes(request, frames_given, preferred):
            request["model"] = preferred
        model = _choice(request, frames_given)["model"]
        given, own_clips = _clips(db, user.id, request, model, tail=how == "reference")
        own_audios = _audios(db, user.id, request)
        start = _frame(db, user.id, request.get("start_image"))
        end = _frame(db, user.id, request.get("end_image"))
        photos = _photos(db, user.id, request)
        # A skill guides the clip's prompt (``videos.skills``); the price is the same.
        skill = (skill_ops.find(db, user.id, request["skill"], VIDEO_KINDS)
                 if skill_ops.require_ref(request.get("skill")) is not None else None)
        skill_ids = [skill.id] if skill is not None else []
        frames = [role for role, ref in (("first_frame", start or (how == "frame" or None)), ("last_frame", end))
                  if ref is not None]
        # The set frozen now: the request's own, then its elements' files; the start compares.
        found = _elements(db, user, model, prompt=(request.get("prompt") or "").strip(),
                          prompt_as_is=bool(request.get("prompt_as_is")), frames=frames, photos=photos,
                          clips=own_clips, skill_ids=skill_ids, audios=own_audios)
        clips, audios = found.clips, _carried(db, user.id, model, how, continued, found.audios)
        choice = _choice(request, frames_given, clips, audios, photos=len(found.photos))
        dest = _destination(db, user, request, choice)
        variants = int(request.get("variants") or 1)
        _require_room(db, user.id, variants)
        price = choice["price"] * variants  # every take at the same price ("Variants")
        _require_video(db, user, choice, variants)
        balance = _balance(db, user)
        if balance is not None and balance < price:
            raise _short(price, balance, user=user)
        part = int(request.get("part") or 1)
        model = choice["model"]
        record = {
            "kind": confirm_store.KIND_VIDEO,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
            "prompt": choice["prompt"],
            "prompt_as_is": bool(request.get("prompt_as_is")),
            "model": model.id,
            # A model the user named is theirs from the start on (``services/model_choice``).
            "keep_model": keep_model,
            "aspect_ratio": choice["aspect_ratio"],
            "duration": choice["duration"],
            "resolution": choice["resolution"],
            "sound": choice["sound"],
            "start": start,
            "end": end,
            "post_id": str(dest["post"].id) if dest["post"] is not None else None,
            "part": part if dest["post"] is not None else None,
            "folder_id": str(dest["folder"].id) if dest["folder"] is not None else None,
            "price_credits": price,
            "variants": variants,
            "reference_videos": [c.as_json() for c in clips],
            # The request's own: the start resolves the @slug items' again and compares (``_checked``).
            "explicit_reference_videos": given,
            "reference_photos": [p.as_json() for p in found.photos],
            "explicit_reference_photos": photos,
            "element_map": list(found.mapping),
            "reference_audios": [a.as_json() for a in audios],
            # The request's own: the start resolves the voices' samples again and compares (``_checked``).
            "explicit_reference_audios": [a.as_json() for a in own_audios],
            "skill": request.get("skill"),
            "skill_ids": [str(i) for i in skill_ids],
            "continue_video": continued,
            "continue_by": how,
        }
        from app.services.videos import element_refs

        notes = element_refs.notes(found.left_out, model, frames)
        return {
            "status": "quote",
            "price_credits": price,
            **({"variants": variants, "price_each_credits": choice["price"]} if variants > 1 else {}),
            "balance_credits": balance,
            "model": {"id": model.id, "label": model.label},
            **({"prompt_as_is": True} if request.get("prompt_as_is") else {}),
            "aspect_ratio": choice["aspect_ratio"],
            "duration": choice["duration"],
            "resolution": choice["resolution"],
            "sound": choice["sound"],
            "destination": _destination_body(dest, part),
            **({"reference_videos": [c.as_json() for c in clips]} if clips else {}),
            **({"continue_video": continued["id"], "continues_by": how} if continued else {}),
            **({"reference_images": [str(p.id) for p in found.photos]} if found.photos else {}),
            **({"reference_audio": [str(a.id) for a in audios]} if audios else {}),
            # Who is who among them (the user's Elements), and the elements' files left out, said.
            **({"element_map": list(found.mapping)} if found.mapping else {}),
            **({"left_out": list(found.left_out), "left_out_notes": notes} if found.left_out else {}),
            **({"skill": {"id": str(skill.id), "slug": skill.slug, "name": skill.name}} if skill is not None else {}),
            "takes": live_start.usual(expected_seconds(model, choice["duration"], choice["resolution"])),
            "models": _models_offer(choice, frames, clips, bool(request.get("reference_videos")), len(photos), audios),
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "expires_in": confirm_store.CONFIRM_TTL_SECONDS,
            "approval_status": confirm_store.NEEDS_CHAT_YES,
            "note": QUOTE_NOTE,
            "hint_id": "video_quote",
        }
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# start
# --------------------------------------------------------------------------- #
def _expired() -> McpFailure:
    return McpFailure(
        "This confirmation is expired or already used. Call generate_video without a token for a new price, "
        "and show it to the user.",
        code="confirmation_expired", message_id="video_token_expired",
    )


def _mismatch() -> McpFailure:
    return McpFailure(
        "That confirmation was issued for a different request. Call generate_video without a token for this one.",
        code="confirmation_mismatch", message_id="video_token_mismatch",
    )


def _changed() -> McpFailure:
    return McpFailure(
        "The price of this video, a photo of it or its draft changed after the quote, so nothing was started "
        "or charged. Call generate_video without a token for a new price.",
        code="quote_changed", message_id="video_quote_changed",
    )


def _ref_id(ref: Optional[dict]) -> Optional[str]:
    return str(ref["id"]) if ref else None


def _row_request(db, row) -> dict:
    """What a generation was made for, in the record's words, for a replay whose record
    has expired: only what the row stored (``image_ops._row_request``)."""
    out = {
        "prompt": row.prompt, "model": row.model, "aspect_ratio": row.aspect,
        "duration": row.duration_s, "resolution": row.resolution, "sound": row.sound,
        "start": row.start_ref, "end": row.end_ref, "post_id": str(row.post_id) if row.post_id else None,
        "reference_videos": list(row.reference_videos or []),
        "reference_photos": list(row.reference_photos or []),
        "reference_audios": list(row.reference_audios or []),
        "continue_video": row.continue_ref,
    }
    if row.target == "library":
        out.update(part=None, folder_id=str(row.folder_id) if row.folder_id else None)
    elif row.post_id is not None:
        out.update(part=_part_of(db, row), folder_id=None)
    return out


def _same_request(payload: dict, request: dict, folder=...) -> bool:
    """Whatever the call sent beside the token must be what the token priced: each sent
    field against what was resolved (``payload``: the record, or the row once it
    expired); an unsent one is no check (``image_ops._same_request``)."""
    sent = {
        "prompt": (request.get("prompt") or "").strip() or None,
        "model": request.get("model"),
        "aspect_ratio": request.get("aspect_ratio"),
        "duration": request.get("duration"),
        "resolution": request.get("resolution"),
        "sound": request.get("sound"),
        "post_id": str(request["post_id"]) if request.get("post_id") else None,
    }
    if not all(value is None or (key in payload and payload[key] == value) for key, value in sent.items()):
        return False
    for field, ref in (("start_image", "start"), ("end_image", "end")):
        if request.get(field) and (ref not in payload or _ref_id(payload[ref]) != str(request[field]).lower()):
            return False
    for field, key in (("reference_videos", "reference_videos"), ("reference_images", "reference_photos"),
                       ("reference_audio", "reference_audios")):
        if request.get(field):
            priced = {str(r.get("id")).lower() for r in payload.get(key) or [] if isinstance(r, dict)}
            if not {str(i).strip().lower() for i in request[field]} <= priced:
                return False
    # The clip it continues, as priced: a token for clip A sent with continue_video=B would continue A; a continue_video beside a token for a fresh clip is refused too.
    if request.get("continue_video") and (
            "continue_video" not in payload
            or _ref_id(payload["continue_video"]) != str(request["continue_video"]).strip().lower()):
        return False
    # The skill as it was sent (``image_ops._same_request``); a row keeps none: a skill sent beside
    # an expired token is refused.
    if request.get("skill") is not None and payload.get("skill") != request["skill"]:
        return False
    if request.get("variants") and request["variants"] != (payload.get("variants") or 1):
        return False
    # Sent as it is, or written: the quote's, a row's (expired) as its own.
    if request.get("prompt_as_is") and not payload.get("prompt_as_is", True):
        return False
    part = request.get("part")
    if part is not None and ("part" not in payload or (payload["part"] or 1) != int(part)):
        return False
    if folder is not ...:
        if "folder_id" not in payload or payload.get("post_id") or folder is _NO_FOLDER:
            return False
        if payload["folder_id"] != folder:
            return False
    return True


@confirm_store.one_spend_at_a_time
def start(caller, token: str, request: dict) -> dict:
    """Spend a confirmation: write the generation and enqueue it. Commits.

    Every refusal comes BEFORE the token is consumed, read from the record by ``peek``
    (another user's or grant's token, another request, a moved price, a photo gone, the
    limits, a short balance), so a refused call never burns the token the user approved."""
    from app.services.videos import jobs

    db = _session()
    try:
        key = key_for(token, caller.grant_id)
        existing = jobs.by_key(db, caller.user_id, key)
        folder = _sent_folder(db, caller.user_id, request)
        if existing is not None:
            record = confirm_store.peek(token) or _row_request(db, existing)
            if not _same_request(record, request, folder):
                raise _mismatch()
            return {**_with_variants(db, caller.user_id, read_row(db, existing), key, record.get("variants")),
                    "replayed": True}
        user = require_writer(db, caller)
        peeked = confirm_store.peek(token)
        if peeked is None:
            raise _expired()
        expected = {
            "kind": confirm_store.KIND_VIDEO,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
        }
        if any(peeked.get(k) != v for k, v in expected.items()) or not _same_request(peeked, request, folder):
            raise _mismatch()
        if peeked.get("state") != "approved":
            raise _expired()
        dest = _checked(db, user, peeked)
        payload = confirm_store.consume(token)
        if payload is None:
            raise _expired()
        row = _request(db, user, caller, payload, dest, key)
        answer = _with_variants(db, user.id, read_row(db, row), key, payload.get("variants"))
    finally:
        db.close()
    if payload.get("keep_model"):
        answer.update(model_defaults.keep(caller.user_id, video=payload["model"]))
    return answer


def _with_variants(db, user_id, body: dict, key: UUID, variants) -> dict:
    """The first take's answer and, with more than one, ``variant_ids``: every take's generation, in order
    (``get_video_generation`` reads each). ``None``: a replay past the price's 10 minutes, its count gone with the record,
    so the keys say how many there are."""
    from app.services.videos import jobs

    count = jobs.MAX_VARIANTS if variants is None else int(variants)
    if count <= 1:
        return body
    ids = [str(r.id) for k in jobs.variant_keys(key, count) if (r := jobs.by_key(db, user_id, k)) is not None]
    return {**body, "variant_ids": ids} if len(ids) > 1 else body


def _checked(db, user, payload: dict) -> dict:
    """What a start would refuse, checked against the minted record: the destination."""
    priced = {
        "prompt": payload["prompt"], "model": payload["model"],
        "aspect_ratio": payload["aspect_ratio"], "duration": payload["duration"],
        "resolution": payload["resolution"], "sound": payload["sound"],
        "post_id": payload.get("post_id"), "part": payload.get("part"), "folder": payload.get("folder_id"),
        "reference_images": [r["id"] for r in payload.get("reference_photos") or []],
        "reference_audio": [r["id"] for r in payload.get("reference_audios") or []],
    }
    try:
        for ref in (payload.get("start"), payload.get("end"), *(payload.get("reference_photos") or ())):
            if ref:
                _frame(db, user.id, ref["id"])
    except McpFailure as exc:
        raise _changed() from exc
    from app.services.videos import references

    from app.services.videos import jobs
    from app.services.videos.models import get_model

    frames = (bool(payload.get("start")) or payload.get("continue_by") == "frame", bool(payload.get("end")))
    quoted = references.stored(payload.get("reference_videos"))
    try:
        # The whole set again as the quote resolved it — the request's own, then the @slug items' photos and
        # videos as the items are now (``_elements``): each still live, the same files, the clips of the same
        # length. An item given a file (or losing one) since the quote is another set: quote_changed.
        explicit = payload.get("explicit_reference_videos")
        if explicit is not None:
            model = get_model(payload["model"])
            found = _elements(
                db, user, model, prompt=payload.get("prompt") or "", prompt_as_is=bool(payload.get("prompt_as_is")),
                frames=[role for role, on in (("first_frame", frames[0]), ("last_frame", frames[1])) if on],
                photos=list(payload.get("explicit_reference_photos", payload.get("reference_photos")) or []),
                clips=jobs._reference_clips(db, user.id, model, references.parse(explicit),
                                            tail=payload.get("continue_by") == "reference"),
                skill_ids=list(payload.get("skill_ids") or []),
                audios=references.stored(payload.get("explicit_reference_audios", payload.get("reference_audios"))))
            sent = [{"kind": r.get("kind"), "id": str(r.get("id"))} for r in payload.get("reference_photos") or []]
            if [{"kind": p.kind, "id": str(p.id)} for p in found.photos] != sent:
                raise _changed()
            # A voice given (or losing) its sample since the quote is another set too.
            heard = [{"kind": r.get("kind"), "id": str(r.get("id"))} for r in payload.get("reference_audios") or []]
            carried = _carried(db, user.id, model, payload.get("continue_by"), payload.get("continue_video"),
                               found.audios)
            if [{"kind": a.kind, "id": str(a.id)} for a in carried] != heard:
                raise _changed()
            clips = found.clips
        else:
            clips = references.validate(db, user.id, quoted)
        if [c.as_json() for c in clips] != [c.as_json() for c in quoted]:
            raise _changed()
        # The audio again: each still the user's live MP3 / WAV of the length quoted.
        audios = references.validate(db, user.id, references.stored(payload.get("reference_audios")), "audio")
        same = (lambda refs: [(r.get("kind"), r.get("id"), r.get("seconds")) for r in refs])
        if same([a.as_json() for a in audios]) != same(list(payload.get("reference_audios") or [])):
            raise _changed()
        choice = _choice(priced, frames, clips, audios)
    except HTTPException as exc:
        raise _changed() from exc
    except McpFailure as exc:
        if exc.code in _REFERENCE_CODES:
            raise _changed() from exc
        raise
    variants = int(payload.get("variants") or 1)
    if choice["price"] * variants != payload.get("price_credits"):
        raise _changed()
    if payload.get("skill_ids"):
        from app.services.skills import resolve_skills
        from app.services.videos.skills import VIDEO_KINDS

        found = [s for s in resolve_skills(db, user.id, payload["skill_ids"]) if s.kind in VIDEO_KINDS]
        if len(found) < len(payload["skill_ids"]):
            raise McpFailure(
                "The skill this quote was for was deleted, turned off or changed since, so nothing was started "
                "or charged. Ask for a new quote.",
                code="quote_changed",
            )
    dest = _destination(db, user, priced, choice)
    _require_room(db, user.id, variants)
    _require_video(db, user, choice, variants)
    balance = _balance(db, user)
    if balance is not None and balance < choice["price"] * variants:
        raise _short(choice["price"] * variants, balance, user=user)
    return dest


def _request(db, user, caller, payload: dict, dest: dict, key: UUID):
    from app.services.plan_limits.shortfall import CreditShortfall
    from app.services.sessions.turn_skills import typed_slugs
    from app.services.videos import element_refs, jobs

    prompt = payload["prompt"]
    if payload.get("prompt_as_is"):
        # Sent as it is, each @element named by the reference files the frozen set gives it ("Maya (reference
        # photos 1–2)"), as the chat's finished prompt is.
        prompt = element_refs.name_in_prompt(db, user.id, prompt, payload.get("element_map") or [])
    try:
        started = jobs.request_variants(
            db, user, int(payload.get("variants") or 1),
            model=payload["model"], prompt=prompt,
            aspect=payload["aspect_ratio"], duration_s=payload["duration"], resolution=payload["resolution"],
            sound=payload["sound"], start_ref=payload.get("start"), end_ref=payload.get("end"),
            target="post" if dest["post"] is not None else "library",
            post_id=dest["post"].id if dest["post"] is not None else None,
            segment_id=dest["segment_id"],
            folder_id=dest["folder"].id if dest["folder"] is not None else None,
            idempotency_key=key, source=caller.created_via,
            # The set the quote priced and ``_checked`` re-resolved, as it is: no @slug item adds to it.
            reference_videos=[{"kind": r["kind"], "id": r["id"]} for r in payload.get("reference_videos") or []],
            reference_photos=[{"kind": r["kind"], "id": r["id"]} for r in payload.get("reference_photos") or []],
            reference_audios=[{"kind": r["kind"], "id": r["id"]} for r in payload.get("reference_audios") or []],
            element_references=False,
            skill_ids=payload.get("skill_ids") or (),
            prompt_as_is=bool(payload.get("prompt_as_is")),
            continue_video=payload.get("continue_video"),
            # No skill named: the clip's skills are picked from every one that is on by its "when to use", as the
            # composer's Video mode picks them; one named is the caller's choice alone.
            auto_skills=not payload.get("skill_ids") and not typed_slugs(payload["prompt"] or ""),
        )
    except CreditShortfall as exc:
        raise _short(int(exc.cost or 0), float(exc.balance or 0), user=user) from exc
    except HTTPException as exc:
        # The limits re-checked under the credits lock (a start raced this one), a photo
        # deleted between the check and the start, the queue down: nothing was charged.
        code = _coded(exc)
        if code == "rate_limited":
            raise rate_limited(int((getattr(exc, "fields", None) or {}).get("retry_after") or 1)) from exc
        if code == "too_many_running":
            raise _too_many() from exc
        # A photo deleted, or the draft changed (no longer editable, its part gone, its media
        # full) between the start's own re-check and the request: a new quote names which.
        if code in ("reference_unavailable", "reference_not_image", "post_not_editable", "part_out_of_range",
                    "media_rules", *_REFERENCE_CODES):
            raise _changed() from exc
        if code == "queue_unavailable":
            raise Unavailable("Postory could not start the video right now.") from exc
        if code and exc.status_code == 422:
            # Any other refusal of the request (a draft's media rule, a part gone since the quote):
            # its code and fields, never the reconnect sentence a bare dict detail falls back to.
            fields = ({k: v for k, v in exc.detail.items() if k not in ("code", "message")}
                      if isinstance(exc.detail, dict) else {})
            raise McpFailure(_MESSAGES.get(code, "Postory refused this video request."), code=code,
                             **fields) from exc
        raise
    return started[0][0]


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #
#: A real-person refusal's way out: Seedance takes a face only when Seedream drew it from
#: words alone — an edit of an uploaded photo, AI-made too, is refused; a cartoon, an animal or a product passes.
REAL_PERSON_NOTE = (
    "This model takes a realistic person only as a character created from words, never from a photo. Tell the user so, "
    "and offer both ways. Draw the person with "
    "generate_image on Seedream 5.5 from a description in words, with no reference images, and use that "
    "image untouched: an edit of it (new clothes, glasses) is refused too, so send the original with a picture of the "
    f"clothes alone; or keep the real person: {_video_registry.model_for('avatar').label} takes the photo as a "
    f"reference, {_video_registry.model_for('people').label} as the start frame.")

OUTPUT_FLAGGED_NOTE = (
    "The video model made the clip and its own check then held it back, which happens to harmless videos too. The "
    "same request may pass on another try; if it is held back again, change the spoken words or the model.")
#: What a failed row's code means for the next step.
_FAILURE_NOTES = {"real_person_refused": REAL_PERSON_NOTE, "output_flagged": OUTPUT_FLAGGED_NOTE}


_EDIT_MESSAGES = {
    "edit_nothing": "parts needs two or more videos, or one video with start or end, or an audio (one whole video "
                    "alone changes nothing).",
    "edit_audio_range": "audio.at must be inside the new video and audio.start inside the audio.",
    "edit_audio_mode": "audio.mode is replace, under or over.",
    "reference_not_audio": "audio.audio_id must be an audio file.",
    "edit_too_many": "An edit takes at most 10 parts.",
    "edit_range_invalid": "A part's start and end must be inside that video, end after start, at least 0.5 s apart; audio.end "
                          "after audio.start as well.",
    "reference_unavailable": "A parts entry is no live video of this user's, or its length is unknown.",
    "reference_not_video": "Every parts entry must be a video.",
}


def edit(caller, parts: list[dict], folder: Optional[str], audio: Optional[dict] = None) -> dict:
    """Join, trim, cut or replace part of the user's videos (library `asset_id`s or draft `media_id`s): the new
    video is ``parts`` in order, each a whole video or its seconds ``start``-``end``, as a library file
    (``videos.edit``); ``audio`` (``{audio_id, at, start, end, mode, loop, fade_out}``)
    laid over it. Free, no confirmation: it starts at
    once and answers as a generation does."""
    from uuid import uuid4

    from app.mcp.common import parse_uuid
    from app.mcp.media_library_ops import ROOT, resolve_folder
    from app.services.videos import edit as edits

    db = _session()
    try:
        user = require_writer(db, caller)
        items = []
        for part in parts:
            clip_id = parse_uuid(part.get("video_id"), "parts.video_id")
            kind = _clip_kind(db, user.id, clip_id)
            if kind is None:
                raise McpFailure(_EDIT_MESSAGES["reference_unavailable"], code="reference_unavailable")
            items.append({"kind": kind, "id": str(clip_id), "start": part.get("start"), "end": part.get("end")})
        track = None
        if audio:
            audio_id = parse_uuid(audio.get("audio_id"), "audio.audio_id")
            kind = _clip_kind(db, user.id, audio_id)
            if kind not in ("library", "post_media"):
                raise McpFailure("audio.audio_id is no live audio file of this user's.", code="reference_unavailable")
            track = {"kind": kind, "id": str(audio_id), "at": audio.get("at"), "start": audio.get("start"),
                     "mode": audio.get("mode"), "end": audio.get("end"), "loop": audio.get("loop"),
                     "fade_out": audio.get("fade_out")}
        found = resolve_folder(db, user.id, folder)
        try:
            row, _created = edits.request_edit(
                db, user, items, folder_id=None if found in (None, ROOT) else found.id,
                idempotency_key=uuid4(), source=caller.created_via, audio=track)
        except HTTPException as exc:
            code = _coded(exc)
            if code == "rate_limited":
                wait = int((getattr(exc, "fields", None) or {}).get("retry_after") or 1)
                raise McpFailure(
                    f"You have reached Postory's limit of {edits.HOURLY_LIMIT} video edits per hour. The next one can "
                    f"start in {wait} seconds.", code="rate_limited", retry_after=wait, limit=edits.HOURLY_LIMIT) from exc
            if code == "too_many_running":
                raise _too_many(edits.RUNNING_LIMIT) from exc
            if code == "queue_unavailable":
                raise Unavailable("Postory could not start the edit right now.") from exc
            if code and exc.status_code == 422:
                fields = ({k: v for k, v in exc.detail.items() if k not in ("code", "message")}
                          if isinstance(exc.detail, dict) else {})
                raise McpFailure(_EDIT_MESSAGES.get(code, "Postory refused this edit."), code=code, **fields) from exc
            raise
        return read_row(db, row)
    finally:
        db.close()


def read(caller, generation_id: UUID) -> dict:
    """One generation of this user's (``jobs.get_generation`` closes a stale one)."""
    from app.services.videos import jobs

    db = _session()
    try:
        try:
            # The card of a price knows the key its start would carry, not the row's id.
            keyed = jobs.by_key(db, caller.user_id, generation_id)
            row = jobs.get_generation(db, caller.user_id, keyed.id if keyed is not None else generation_id)
        except HTTPException as exc:
            raise McpFailure("No video generation of this user has that id.", code="not_found") from exc
        return read_row(db, row)
    finally:
        db.close()


def _edit_failure(row) -> Optional[str]:
    from app.services.videos.edit import FAILURES, is_edit

    return FAILURES.get(row.error_code) if is_edit(row.model) else None


def read_row(db, row) -> dict:
    """The answer for one generation (``tools_videos`` docstring names the fields)."""
    from app.mcp.links import draft_url, media_library_url
    from app.services.videos.edit import is_edit

    state = STATES.get(row.status, "pending")
    body = {
        "generation_id": str(row.id),
        "status": state,
        "model": row.model,
        "aspect_ratio": row.aspect,
        "duration": row.duration_s,
        "resolution": row.resolution,
        # An edit's row says whether a track was put over the clips; with none they keep their own sound.
        "sound": None if is_edit(row.model) and not row.sound else row.sound,
        "price_credits": _credits(row.price_credits),
        "credits_charged": _credits(row.credits_charged or 0),
        **({"reference_videos": list(row.reference_videos)} if row.reference_videos else {}),
        **({"reference_images": [str(r.get("id")) for r in row.reference_photos if isinstance(r, dict)]}
           if row.reference_photos else {}),
        **({"reference_audio": [str(r.get("id")) for r in row.reference_audios if isinstance(r, dict)]}
           if row.reference_audios else {}),
        **({"skills": [{"id": s["id"], "slug": s.get("slug"), "name": s.get("name"), "auto": bool(s.get("auto"))}
                       for s in row.skills]} if row.skills else {}),
    }
    if row.target == "library":
        body["destination"] = {"type": "library", "folder": _folder_of(db, row), "url": media_library_url()}
    elif row.target == "post" and row.post_id is not None:
        body["destination"] = {"type": "draft", "post_id": str(row.post_id), "part": _part_of(db, row),
                               "url": draft_url(row.post_id)}
    else:
        body["destination"] = {"type": row.target}
    if state == "failed":
        from app.services.llm.local_ai import media_failure_line

        body["error_code"] = row.error_code
        # A local subscription that could not make it says why and what to do.
        line = media_failure_line(row.error_code, row.model) or (
            _FAILURE_NOTES.get(row.error_code) or _edit_failure(row))
        body["note"] = f"{line}{sold('')}" if line else sold("Nothing was charged.")
        return body
    if state == "pending":
        body["next"] = "get_video_generation"
        return body
    video = _video_of(db, row)
    if video is not None:
        body["video"] = video
    body["next"] = "attach_media_from_library" if row.target == "library" else "schedule_draft"
    return body


def _part_of(db, row) -> int:
    from app.models.post_segment import PostSegment

    if row.segment_id is None:
        return 1
    ids = [s.id for s in db.query(PostSegment.id).filter(PostSegment.post_id == row.post_id)
           .order_by(PostSegment.position).all()]
    return ids.index(row.segment_id) + 2 if row.segment_id in ids else 1


def _video_of(db, row) -> Optional[dict]:
    """The stored clip: its ids, URL, size and length — never its bytes."""
    from app.models.post_media import PostMedia
    from app.services.videos import jobs

    asset = jobs.asset_of(db, row)
    media = db.get(PostMedia, row.media_id) if row.media_id is not None else None
    if asset is None and media is None:
        return None
    source = asset if asset is not None else media
    video = {"url": source.public_url, "width": source.width, "height": source.height,
             "duration_seconds": source.duration_seconds, "file_size": source.file_size}
    if asset is not None:
        video["asset_id"] = str(asset.id)
    if media is not None:
        video["media_id"] = str(media.id)
    return video
