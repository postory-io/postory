"""The chat's video turn, server side (``intent="generate_video"``).

The composer's Generate video sends the user's words and photos with the video's settings
(``SendMessageRequest.video``). ``sessions.chat.dispatch_turn`` takes the chat's slot, then:

* :func:`request` — the one generation: ``videos.jobs.request_generation`` with the message's words as
  its prompt (``/slug`` and ``@slug`` as typed: the video's own writer reads them), the message's photos
  as its frames in order (:func:`frames`: start, then end) when the request names none, the chat as target (``session_id``) — or a board post of
  this chat by its session post id, the draft its media lives on (``attach.card_target``: its shadow made
  when it has none, its link written back with the turn). Idempotent per message: the request's key, else
  one derived from the message's ``client_turn_id`` (:func:`idempotency_key`). Every refusal is the send's
  HTTP error, before anything is written to the chat.
* :func:`card_entry` — the generation's ``video`` card, logged as a message of its own stamped just after
  the user's message (``action_cards``' ``outside`` entry), so it sits under it from the send on: running,
  then "Video N" (``video_offers`` reads it as it stands; ``images.chat_turn.late`` numbers the made clip and
  adds no second message for a logged one).

No agent turn runs for it: no queue, no model, no turn row; the slot is released at once.

A ``confirm_first`` model (Seedance 2.x —, "generation is really expensive"; it
reverses 12-02's "the ask is the confirmation" for those two alone) starts nothing at the send: :func:`offer`
checks the video as its start would and writes the prompt the model would get now, and :func:`offer_entry` logs
a ``video_offer`` card under the message (``video.confirm``, ``sent_prompt``, ``skill_ids``; the price): its
Generate is ``POST /api/videos/generate`` with the card's ``offer_id`` and ``prompt_as_is``. The agent's ``video``
action does the same for such a model (:func:`confirm_offer`).
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.video_generation import VideoGeneration
from app.services.coded_http_error import CodedHTTPException
from app.agents.graph.pipeline.video_offer_card import SUBSCRIPTION_OFF_LINE
from app.services.sessions.video_offers import OFFER_KEY
from app.services.videos.models import EDIT_MODEL, changer_of, upscaler_of

#: The generation's ``source``: asked by a chat's video turn.
SOURCE = "chat_turn"
#: Derived keys: one per (user, chat, client turn id).
_KEY_NAMESPACE = uuid.UUID("6f3c8a0e-6a51-4c0b-9a7e-3f1d5e2b7c41")


def idempotency_key(user_id: Any, session_id: str, video, client_turn_id: Optional[str]) -> uuid.UUID:
    """The request's key, else the message's own (``client_turn_id``); 422 ``idempotency_key_required``."""
    if video.idempotency_key is not None:
        return video.idempotency_key
    if not client_turn_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail={"code": "idempotency_key_required"})
    return uuid.uuid5(_KEY_NAMESPACE, f"{user_id}:{session_id}:{client_turn_id}")


def require_photos(db: Session, user_id: Any, session_id: str, ids) -> None:
    """The message's photos can be bound to this chat (``binding.bind``'s own check, read only), before
    the video is asked for: a gone photo refuses the send with nothing started."""
    wanted = list(dict.fromkeys(ids or ()))
    if not wanted:
        return
    rows = {row.id: row for row in db.query(ChatAttachment).filter(
        ChatAttachment.id.in_(wanted), ChatAttachment.user_id == user_id).all()}
    db.commit()
    for photo_id in wanted:
        row = rows.get(photo_id)
        if row is None or row.status != "uploaded" or row.session_id not in (None, session_id):
            raise CodedHTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A photo in this message is no longer available. Remove it and try again.",
                code="chat_photo_unavailable",
            )


def _frame(ref) -> Optional[dict]:
    return ref.model_dump(mode="json") if ref is not None else None


def frames(video, photos) -> tuple[Optional[dict], Optional[dict]]:
    """``(start_ref, end_ref)``: the request's ``start_frame`` / ``end_frame`` when it names either, else the
    message's photos in frame order — the first the start, the second the end (the composer
    shows and swaps them in that order). Every photo the message sends is a frame: one past the frames named,
    or a third, is 422 ``too_many_frames``; an end frame the model takes not is the service's
    ``frame_not_supported`` (never dropped)."""
    photos = [str(p) for p in photos or ()]
    named = [ref for ref in (video.start_frame, video.end_frame) if ref is not None]
    if named:
        ids = {str(ref.id) for ref in named if ref.kind == "chat_photo"}
        if any(p not in ids for p in photos):
            raise _too_many_frames()
        return _frame(video.start_frame), _frame(video.end_frame)
    if len(photos) > 2:
        raise _too_many_frames()
    refs = [{"kind": "chat_photo", "id": p} for p in photos]
    return (refs[0] if refs else None), (refs[1] if len(refs) > 1 else None)


def _too_many_frames() -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "too_many_frames"})


def post_target(db: Session, user, state: dict, video) -> tuple[Optional[uuid.UUID], Optional[dict]]:
    """``(the draft id, the board post with its new shadow link or None)`` of a post target; ``(None, None)``
    for the chat. A post not on this chat's board is 422 ``video_target_unavailable``."""
    from app.services.chat_attachments.attach import card_target
    from app.services.images.chat_turn import board_post

    if video.target.kind != "post":
        return None, None
    post = board_post(state, video.target.post_id)
    if post is None:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That post is no longer in this chat. Pick another post or the chat.",
            code="video_target_unavailable",
        )
    row, created = card_target(db, user, state, post)  # its refusals are coded (a draft gone, a post out)
    return row.id, ({**post, "db_post_id": str(row.id)} if created else None)


def request(db: Session, user, session_id: str, state: dict, video, *, prompt: str, key: uuid.UUID,
            photos) -> tuple[VideoGeneration, bool, Optional[dict]]:
    """The turn's generation, ``(row, created, linked board post or None)``; raises the coded refusal. A key
    another chat already used is 409 ``video_key_reused``. ``photos``: the message's photo ids (:func:`frames`)."""
    from app.services.videos import jobs

    existing = jobs.by_key(db, user.id, key)
    db.commit()
    if existing is not None:
        if not _same_chat(db, existing, session_id):
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT, "This video was already asked for elsewhere.", code="video_key_reused",
            )
        return existing, False, None
    start, end = frames(video, photos)
    post_id, linked = post_target(db, user, state, video)
    seen: dict = {}
    row, created = jobs.request_generation(
        db, user,
        model=video.model, prompt=prompt, aspect=video.aspect,
        duration_s=video.duration_s, resolution=video.resolution, sound=video.sound,
        start_ref=start, end_ref=end,
        target="post" if post_id is not None else "chat", post_id=post_id,
        session_id=None if post_id is not None else session_id,
        replace_media_id=video.replace_media_id if post_id is not None else None,
        idempotency_key=key, source=SOURCE, auto_skills=True,  # no agent chose: the pick may add fitting skills
        on_resolved=lambda r: seen.update(resolved_refs(r)),
    )
    if created and seen:
        row.element_refs = seen  # not a column: its card says what was left out (:func:`card_entry`)
    return row, created, linked


def resolved_refs(r) -> dict:
    """What a card shows of a checked request's elements (``jobs.Resolved``): ``element_map`` and ``left_out``
    (with the model and frames that say it)."""
    return {"element_map": list(r.element_map), "left_out": list(r.left_out), "model": r.model.id,
            "frames": list(r.frames)}


def _same_chat(db: Session, row: VideoGeneration, session_id: str) -> bool:
    """A chat target's chat, or a post target's post on this chat's board (``post_chat.chat_of_post``)."""
    if row.target == "chat":
        return row.session_id == session_id
    if row.target != "post" or row.post_id is None:
        return False
    from app.services.images.post_chat import chat_of_post

    found = chat_of_post(db, row.user_id, row.post_id)
    db.commit()
    return found is not None and found[0] == session_id


def logged(state: dict, row: VideoGeneration) -> bool:
    """The generation's card is in this chat's cards log already (its turn was written)."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.videos import chat as video_chat

    return str(row.id) in video_chat.logged_ids((state or {}).get(ACTION_CARDS_LOG_KEY))


def card_entry(db: Session, row: VideoGeneration, state: dict, ts: float) -> dict:
    """The cards-log entry of the turn's ``video`` card: a message of its own at ``ts`` (just after the
    user's message), its board post named for a post target."""
    from app.services.videos import chat as video_chat

    card = video_chat.card(db, row, state)
    refs = getattr(row, "element_refs", None)  # the turn's request just made: what its elements left out
    if refs:
        card["video"].update(element_map=refs["element_map"], left_out=refs["left_out"])
    if row.target == "post" and row.post_id is not None:
        from app.services.sessions.image_offers import board_posts

        _number, session_post_id, _post = board_posts(state).get(row.post_id) or (None, None, None)
        card["video"]["session_post_id"] = session_post_id
    db.commit()
    return {"ts": ts, "cards": [card], "outside": True, "id": f"{video_chat.MESSAGE_PREFIX}{row.id}"}


# --------------------------------------------------------------------------- #
# The agent's video: asked for in words, started in the turn
# --------------------------------------------------------------------------- #
#: The generation's ``source``: started by the agent's ``video`` action on the user's ask.
AGENT_SOURCE = "chat_agent"

#: What the reply says for a refusal the start meets; any other code: :data:`NOT_STARTED_LINE`.
REFUSAL_LINES = {
    # A model taken off the list is never made on its stand-in unasked.
    "model_retired": "That video model is no longer offered, so nothing was started: pick another model and try "
                     "again.",
    "frame_not_supported": "This model can't end on a photo: send one photo, or pick a model that takes an end frame.",
    "too_many_frames": "A video takes at most two photos: the first starts it, the second ends it.",
    "rate_limited": "You've edited a lot of videos just now. Try again in a few minutes.",
    "too_many_running": "A few videos are still being made. Try again when one is ready.",
    "video_target_unavailable": "That post is no longer in this chat, so no video was started.",
    # Seedance drops references beside a frame, so the two never go together.
    "frame_with_references": "A video can't start or end on a photo and also use reference photos, a reference "
                             "video or audio: pick one, or send the photo to put into the scene without a start "
                             "photo.",
    # Reference audio: MP3 / WAV, 2-15 s.
    "reference_audio_length": "The audio has to be 2 to 15 seconds long (all of it together): pick a shorter clip.",
    "reference_audio_format": "Seedance reads MP3 or WAV audio only: pick an MP3 or a WAV file.",
    "reference_not_audio": "That reference isn't an audio file: pick an MP3 or a WAV from Media.",
    "too_many_reference_audios": "A video can follow at most 3 audio files.",
    "reference_audio_not_supported": "This model can't follow audio: pick a Seedance model.",
    # A post video's Edit whose video has left the post since.
    "replace_not_found": "The video this was to replace is no longer on that post, so no video was started.",
    # Editing the chat's videos (``videos.edit``): nothing started.
    "edit_nothing": "Tell me which videos to join, or which seconds of a video to keep, cut or replace.",
    "edit_too_many": "A new video can be made of up to 10 parts.",
    "edit_audio_range": "The sound has to start inside the video, and from a second the audio has.",
    "edit_range_invalid": "That range isn't inside the video: pick seconds the video has, at least half a second.",
    "reference_unavailable": "A file this needed can't be used any more. Pick another and try again.",
    "reference_not_video": "One of those files isn't a video, so I can't use it here.",
    # Reference videos and a continuation: nothing started.
    "reference_too_long": "The videos this follows are longer together than this model takes: cut a shorter "
                          "part of them first, or pick another model.",
    "too_many_references": "That is more reference videos than this model takes: send fewer.",
    "reference_not_supported": "This model can't follow a reference video: pick HappyWan or a Seedance model.",
    "continue_not_supported": "This model can't continue a video: pick another model.",
    "media_rules": "This post can't take this video with what is already on it. I can put it in place of the video "
                   "there, or make it in the chat.",
    # Recreate in 1080p: nothing started.
    "upscale_not_needed": "That video is 1080p already.",
    "upscale_too_long": "That video is too long for this upscaler, even split into parts: ask for another one, or have me cut "
                        "it into shorter videos, recreate each in 1080p and join them.",
    "upscale_size_unknown": "That video can't be recreated in 1080p.",
    # A change inside a video: nothing started.
    "change_too_long": "That video is too long for this model: cut it shorter first, or ask for the other model.",
    "change_too_short": "That video is too short for Kling: ask for FLUX, words only.",
    "change_photos_not_supported": "FLUX changes a video from words only: ask for Kling to use a photo.",
    "change_prompt_required": "Tell me what to change in the video.",
    "change_size_unknown": "That video can't be changed.",
    "changer_unknown": "Pick FLUX (words only) or Kling (words and photos).",
    # A subscription video model whose provider is off for this account: nothing started.
    "local_subscription_disabled": SUBSCRIPTION_OFF_LINE,
}
NOT_STARTED_LINE = "The video couldn't be started."


def agent_key(user_id: Any, session_id: str, turn: str, scope: str) -> uuid.UUID:
    """The generation's key (and its card's ``offer_id``) for one ``video`` action of one turn: a re-run of
    the turn starts no second video."""
    return uuid.uuid5(_KEY_NAMESPACE, f"agent:{user_id}:{session_id}:{turn}:{scope}")


def refusal_code(exc: BaseException) -> str:
    """The code of a refusal ``request_generation`` (or a post's draft) raised."""
    from app.services.plan_limits import LimitExceeded

    if isinstance(exc, LimitExceeded):
        return exc.code if exc.code in ("trial_limit", "plan_limit") else "credit_limit"
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code
    detail = getattr(exc, "detail", None)
    return str(detail.get("code") or "failed") if isinstance(detail, dict) else "failed"


def retry_at(exc: BaseException) -> Optional[str]:
    """When a video edit's hourly limit (``videos.edit``; ``retry_after`` seconds) lets the next one start, as ISO."""
    wait = (getattr(exc, "fields", None) or {}).get("retry_after")
    if not isinstance(wait, (int, float)) or wait <= 0:
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=wait)).isoformat()


def refusal_line(code: str, card: dict) -> str:
    free = (card["video"].get("generation") or {}).get("retry_at") if code == "rate_limited" else None
    if free:
        minutes = max(1, math.ceil((datetime.fromisoformat(free) - datetime.now(timezone.utc)).total_seconds() / 60))
        return ("You've reached the hourly limit on video edits. The next one can start in about "
                f"{minutes} minute{'' if minutes == 1 else 's'}.")
    if code == "credit_limit":
        return f"You don't have enough credits for this video: it costs up to {card['video']['price_credits']} credits."
    if code == "trial_limit":
        from app.plans import TRIAL_MAX_VIDEOS, TRIAL_VIDEO_MAX_CREDITS
        from app.services.turn_credits import plan_link

        return (f"Your trial includes {TRIAL_MAX_VIDEOS} AI video of up to {TRIAL_VIDEO_MAX_CREDITS} credits. "
                f"{plan_link()}")
    if code == "plan_limit":
        from app.plans import PlanTier
        from app.services.turn_credits import bigger_plan_link

        growth = getattr(PlanTier, "GROWTH", None)  # the cloud's plan; the open edition has none, a linked copy meets it there
        if growth is None:
            return "1080p AI videos, and changing or upscaling a video, need a bigger plan on your Postory Cloud account."
        return ("1080p AI videos, and changing or upscaling a video, start with the Growth plan. "
                f"{bigger_plan_link(growth.value)}")
    return REFUSAL_LINES.get(code, NOT_STARTED_LINE)


def generation(row: VideoGeneration) -> dict:
    """The card's ``video.generation`` as the row stands (``video_offers``' own read after)."""
    from app.services.videos.models import expected_seconds

    return {"id": str(row.id), "status": row.status, "error_code": row.error_code,
            "price_credits": float(row.price_credits or 0), "credits_charged": float(row.credits_charged or 0),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "expected_seconds": expected_seconds(row.model, row.duration_s, row.resolution)}


def failed(code: str, card: dict, retry: Optional[str] = None) -> dict:
    """The card's ``video.generation`` for a start refused before any row: failed with its code, nothing charged;
    ``retry``: when the edits' hourly limit lets the next one start (:func:`retry_at`)."""
    return {"id": "", "status": "failed", "error_code": code,
            "price_credits": float(card["video"]["price_credits"]), "credits_charged": 0.0,
            **({"retry_at": retry} if retry else {})}


def _price_references(db: Session, user, video: dict) -> None:
    """The card's price with its reference clips' seconds, each clip with its length (as ``request_generation``
    prices them), before the start: a refusal before the start (credits, a frame) says the real price. A
    reference that can't be read leaves the card as it is: the start refuses it with its code."""
    if not video.get("reference_videos"):
        return
    from app.services.videos import references
    from app.services.videos.models import get_model, price_credits, reference_billed_seconds

    try:
        clips = references.validate(db, user.id, references.parse(video["reference_videos"]))
    except HTTPException:
        db.rollback()
        return
    db.commit()
    video["reference_videos"] = [clip.as_json() for clip in clips]
    photos = (video.get("start_frame") is not None) + (video.get("end_frame") is not None)
    video["price_credits"] = int(price_credits(
        get_model(video["model"]), resolution=video["resolution"], aspect=video["aspect"],
        seconds=video["duration_s"], sound=video["sound"], photos=photos,
        reference_seconds=reference_billed_seconds([clip.seconds for clip in clips])))


def start_offer(user_id: Any, session_id: str, state: dict, card: dict,
                key: uuid.UUID) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """``(the card's generation or None, refusal code or None, the board post's new shadow id or None)``: the
    agent's video started with the card's inputs, its ``offer_id`` the key (blocking: its own DB session, through
    ``run_off_loop``). A key already used answers its row; a post target's draft is its saved one, else its
    shadow (made here, ``attach.card_target``)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments.attach import card_target
    from app.services.images.chat_turn import board_post
    from app.services.llm.local_ai import SourceValidationError
    from app.services.plan_limits import LimitExceeded
    from app.services.videos import jobs

    video = card["video"]
    shadow = None
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return None, "failed", None
        existing = jobs.by_key(db, user.id, key)
        if existing is not None:
            return generation(existing), None, None
        post_id = None
        if video["target"] == "post":
            post = board_post(state, card.get("session_post_id"))
            if post is None:
                return None, "video_target_unavailable", None
            draft, created = card_target(db, user, state, post)
            post_id, shadow = draft.id, (str(draft.id) if created else None)
        if video["model"] == EDIT_MODEL:  # the user's own clips edited (``videos.edit``): no model, no price
            from app.services.videos import edit

            row, _created = edit.request_edit(
                db, user, video["reference_videos"], session_id=session_id, idempotency_key=key,
                source=AGENT_SOURCE, offer_id=key, audio=(video.get("reference_audios") or [None])[0])
            return generation(row), None, None
        upscaler = upscaler_of(video["model"])
        if upscaler is not None:  # the chat's video recreated in 1080p (``videos.upscale``)
            from app.services.videos import upscale

            ref = (video.get("reference_videos") or [{}])[0]
            row, _created = upscale.request_upscale(
                db, user, {"kind": ref.get("kind"), "id": ref.get("id")}, upscaler.key, session_id=session_id,
                idempotency_key=key, source=AGENT_SOURCE, offer_id=key)
            return generation(row), None, None
        changer = changer_of(video["model"])
        if changer is not None:  # something inside the chat's video changed (``videos.change``)
            from app.services.videos import change

            ref = (video.get("reference_videos") or [{}])[0]
            row, _created = change.request_change(
                db, user, {"kind": ref.get("kind"), "id": ref.get("id")}, video.get("prompt") or "", changer.key,
                photos=[{"kind": p.get("kind"), "id": p.get("id")} for p in video.get("reference_photos") or []],
                session_id=session_id, idempotency_key=key, source=AGENT_SOURCE, offer_id=key)
            return generation(row), None, None
        frame = (lambda ref: {"kind": ref["kind"], "id": ref["id"]} if ref else None)
        _price_references(db, user, video)
        as_is = bool(video.get("prompt_as_is"))
        from app.services.videos import element_refs

        row, _created = jobs.request_generation(
            db, user,
            model=video["model"], aspect=video["aspect"],
            # The agent's finished prompt (the Video Director skill) is sent as it is, its @elements named.
            prompt=element_refs.name_in_prompt(db, user.id, video["prompt"], []) if as_is else video["prompt"],
            prompt_as_is=as_is,
            duration_s=video["duration_s"], resolution=video["resolution"], sound=video["sound"],
            start_ref=frame(video["start_frame"]), end_ref=frame(video["end_frame"]),
            target="post" if post_id is not None else "chat", post_id=post_id,
            session_id=None if post_id is not None else session_id,
            replace_media_id=(uuid.UUID(video["replace_media_id"])
                              if post_id is not None and video.get("replace_media_id") else None),
            idempotency_key=key, source=AGENT_SOURCE, offer_id=key,
            # The agent chose this clip's skills itself (``use_skill``, passed as named ones): no second pick.
            auto_skills=False,
            reference_videos=list(video.get("reference_videos") or ()),
            reference_photos=[frame(r) for r in video.get("reference_photos") or ()],
            reference_audios=[frame(r) for r in video.get("reference_audios") or ()],
            continue_video=frame(video.get("continue_video")),
            # The set frozen at this start: what its elements brought and left out goes on the card.
            on_resolved=lambda r: video.update(element_map=list(r.element_map), left_out=list(r.left_out)),
        )
        return generation(row), None, shadow
    except (HTTPException, LimitExceeded, SourceValidationError) as exc:
        db.rollback()
        cost = getattr(exc, "cost", None)  # a credit refusal's price, a reference's seconds counted
        if cost is not None:
            video["price_credits"] = int(cost)
        code = refusal_code(exc)
        video["generation"] = failed(code, card, retry_at(exc))
        return None, code, shadow
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# A confirm-first model (Seedance 2.x): the ask starts nothing
# --------------------------------------------------------------------------- #
#: A ``video_offer`` card's message id in the cards log (a composer video turn's offer, its own message).
OFFER_PREFIX = OFFER_KEY


def _prompt_max(model: Optional[str]) -> int:
    """The longest prompt the card's model takes (its card); 0 for an unknown one (the shortest then)."""
    from app.services.videos.models import get_model

    found = get_model(model)
    return found.prompt_max if found is not None else 0


def confirms(model: Optional[str]) -> bool:
    """The model a video asked with this would be made with (the one named, else the default — as
    ``jobs.resolve_request``) is ``confirm_first``: the chat offers it, never starts it."""
    from app.services.videos.models import DEFAULT_MODEL, get_model

    row = get_model(model or DEFAULT_MODEL)
    return row is not None and row.confirm_first


def _board_text(post: Optional[dict]) -> Optional[str]:
    """A board post's text (its first part), for the prompt writer, as a post's video reads its part."""
    text = str((post or {}).get("post") or "").strip()
    return text or None


def turn_elements(state: Optional[dict]) -> list[str]:
    """The ids of the elements this chat turn's message and ``/skills`` named (``TURN_ELEMENT_KEY``,
    ``TURN_SKILLS_KEY``): the chat puts their photos in as the message's own and the agent sees their words, not the
    ``@slugs`` — so its card's map (who is who) is read from these."""
    from app.agents.shared.turn_skills import TURN_SKILLS_KEY
    from app.services.sessions.messages import TURN_ELEMENT_KEY

    state = state or {}
    used = state.get(TURN_ELEMENT_KEY) or {}
    ids = [ref.get("id") for ref in (used.get("message") or []) if isinstance(ref, dict)]
    ids += [i for s in state.get(TURN_SKILLS_KEY) or [] if isinstance(s, dict) for i in s.get("elements") or []]
    return [str(i) for i in dict.fromkeys(ids) if i]


def confirm_card(db: Session, user, card: dict, *, session_id: str, words: str, post_id=None,
                 skill_ids=(), post_text: Optional[str] = None, element_ids=(), auto: bool = True) -> list[str]:
    """A confirm-first offer card made ready to check, in place: checked as its start would be
    (``jobs.resolve_request``, raising its coded refusals), its settings filled in, its reference videos with
    their seconds (an ``@slug`` item's joined), its reference photos, its reference audio with each
    file's seconds and name and its price; and the prompt the
    model would get written now
    (``pipeline.prompt_now``: the skills named and the router's picks, the writer) — ``confirm``,
    ``sent_prompt``, ``skill_ids``. Its Generate sends that prompt as it is (``prompt_as_is``).

    The reference set is frozen here (``videos.element_refs``): the card's own photos and clips, then
    the files of the elements the words and the skills name — those picked and the router's — within the model's
    limits; ``reference_photos``, ``reference_videos``, ``element_map`` (who is who, which the prompt names) and
    ``left_out`` are written on the card, and its Generate sends exactly that set. The lines to say: the elements'
    files left out (beside a frame; on a model that takes none; past its limit). ``element_ids``: the
    chat turn's elements (:func:`turn_elements`), named beside the words; their ``element_used`` is the chat turn's.
    ``auto``: no agent chose the clip's skills (the composer's Video mode), so the pick may add fitting ones; the
    agent's card carries those it loaded as named ones.
    """
    from app.services.videos import element_refs, jobs, pipeline

    video = card["video"]
    ref = (lambda f: {"kind": f["kind"], "id": f["id"]} if f else None)
    turn = [{"elements": list(element_ids)}] if element_ids else []

    def resolve(element_skills=()):
        return jobs.resolve_request(
            db, user, model=video.get("model"), prompt=words,
            aspect=video.get("aspect"), duration_s=video.get("duration_s"), resolution=video.get("resolution"),
            sound=video.get("sound"), start_ref=ref(video.get("start_frame")), end_ref=ref(video.get("end_frame")),
            target="post" if post_id is not None else "chat", post_id=post_id,
            session_id=None if post_id is not None else session_id, skill_ids=skill_ids,
            # The post's video it takes the place of: without it the post had no room for a second one.
            replace_media_id=(uuid.UUID(str(video["replace_media_id"]))
                              if post_id is not None and video.get("replace_media_id") else None),
            reference_videos=list(video.get("reference_videos") or ()),
            reference_photos=[ref(f) for f in video.get("reference_photos") or ()],
            reference_audios=[ref(a) for a in video.get("reference_audios") or ()],
            element_skills=[*turn, *element_skills], continue_video=ref(video.get("continue_video")),
        )

    r = resolve()
    if video.get("prompt_as_is"):
        # The agent's finished prompt (the Video Director skill): no writer, no router; its @elements named by the
        # reference files the set gives them.
        prompt, skills = element_refs.name_in_prompt(db, user.id, r.words, r.element_map), list(r.skills)
    else:
        applied = pipeline.skills_now(db, user.id, words=r.words, skills=r.skills, auto=auto)
        picked = [s for s in applied[1] if s.get("auto") and s.get("elements")]
        if picked:  # a skill the router picked names elements: their files join the set before it is frozen
            r = resolve(picked)
        prompt, skills = pipeline.prompt_now(db, user.id, words=r.words, frames=r.frames,
                                             skills=r.skills, auto=auto, post_text=post_text,
                                             # a continued clip is extended, not a style to follow
                                             references=len(r.clips) - (r.continues_by == "reference"),
                                             photos=len(r.photos), audios=len(r.audios),
                                             applied=applied, element_map=tuple(r.element_map),
                                             continues=r.continues_by is not None,
                                             prompt_max=_prompt_max(video.get("model")))
    photos = _card_photos(db, user.id, video.get("reference_photos") or [], r.photos)
    db.commit()
    video.update(
        model=r.model.id, aspect=r.aspect,
        duration_s=r.duration_s, resolution=r.resolution, sound=r.sound,
        reference_videos=[c.as_json() for c in r.clips], reference_audios=[a.as_json() for a in r.audios],
        reference_photos=photos, element_map=list(r.element_map), left_out=list(r.left_out),
        price_credits=int(r.price),
        confirm=True, sent_prompt=prompt or r.words, skill_ids=[str(s["id"]) for s in skills],
    )
    counted = set(element_ids)
    element_refs.capture_used(user.id, [i for i in r.items if str(i.id) not in counted], "video",
                              card.get("offer_id") or id(card))
    return element_refs.notes(r.left_out, r.model, r.frames)


def _card_photos(db: Session, user_id, given: list, photos: list) -> list[dict]:
    """The card's reference photos as they are frozen: those it had (their chat numbers and URLs kept), then each
    element's library file with its URL (the card shows it)."""
    from app.models.media_asset import MediaAsset

    shown = {(str(f.get("kind")), str(f.get("id"))): f for f in given if isinstance(f, dict)}
    library = [p.id for p in photos if (p.kind, str(p.id)) not in shown and p.kind == "library"]
    urls = dict(db.query(MediaAsset.id, MediaAsset.public_url).filter(
        MediaAsset.user_id == user_id, MediaAsset.id.in_(library)).all()) if library else {}
    return [shown.get((p.kind, str(p.id))) or {"kind": p.kind, "id": str(p.id), "n": None,
                                                 "url": urls.get(p.id)} for p in photos]


def confirm_offer(user_id: Any, session_id: str, state: dict, card: dict
                  ) -> tuple[Optional[str], Optional[str], list[str]]:
    """``(refusal code or None, the board post's new shadow id or None, its lines)``: the agent's ``video`` card of a
    confirm-first model made ready to check (:func:`confirm_card`; blocking: its own DB session, through
    ``run_off_loop``) — nothing started, nothing charged. A post target's draft is its saved one, else its
    shadow (made here, as :func:`start_offer` makes it)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments.attach import card_target
    from app.services.images.chat_turn import board_post
    from app.services.llm.local_ai import SourceValidationError
    from app.services.plan_limits import LimitExceeded

    video = card["video"]
    shadow = None
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return "failed", None, []
        post_id, post = None, None
        if video["target"] == "post":
            post = board_post(state, card.get("session_post_id"))
            if post is None:
                return "video_target_unavailable", None, []
            draft, created = card_target(db, user, state, post)
            post_id, shadow = draft.id, (str(draft.id) if created else None)
            video["post_id"] = str(draft.id)
        lines = confirm_card(db, user, card, session_id=session_id, words=video["prompt"], post_id=post_id,
                             post_text=_board_text(post), element_ids=turn_elements(state), auto=False)
        return None, shadow, lines
    except (HTTPException, LimitExceeded, SourceValidationError) as exc:
        db.rollback()
        return refusal_code(exc), shadow, []
    finally:
        db.close()


def offer(db: Session, user, session_id: str, state: dict, video, *, prompt: str, key: uuid.UUID, photos,
          skill_ids=()) -> tuple[dict, Optional[dict]]:
    """A composer video turn of a confirm-first model: ``(its video_offer card, the linked board post or
    None)`` — checked and written now (:func:`confirm_card`), nothing started; raises the coded refusal as
    :func:`request` does. ``key`` is the card's ``offer_id``."""
    from app.services.images.chat_turn import board_post

    start, end = frames(video, photos)
    post_id, linked = post_target(db, user, state, video)
    post = board_post(state, video.target.post_id) if post_id is not None else None
    words = (prompt or "").strip()  # past PROMPT_MAX: resolve_request's prompt_too_long
    session_post_id = str(post["id"]) if post is not None else None
    card = {
        "kind": "video_offer", "offer_id": str(key), "session_post_id": session_post_id,
        "video": {
            "prompt": words, "model": video.model, "aspect": video.aspect,
            "duration_s": video.duration_s, "resolution": video.resolution, "sound": video.sound,
            "start_frame": start, "end_frame": end,
            "target": "post" if post_id is not None else "chat",
            "post_id": str(post_id) if post_id is not None else None, "session_post_id": session_post_id,
            **({"replace_media_id": str(video.replace_media_id)}
               if post_id is not None and video.replace_media_id else {}),
        },
    }
    confirm_card(db, user, card, session_id=session_id, words=words, post_id=post_id, skill_ids=skill_ids,
                 post_text=_board_text(post))
    return card, linked


def offer_logged(state: dict, key: uuid.UUID) -> bool:
    """The composer turn's offer card (its ``offer_id`` the key) is in this chat's cards log already."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.videos import chat as video_chat

    return str(key) in video_chat.offered_ids((state or {}).get(ACTION_CARDS_LOG_KEY))


def offer_entry(card: dict, state: dict, ts: float) -> dict:
    """The cards-log entry of a composer turn's offer card: a message of its own at ``ts`` (just after the
    user's message), its frames numbered as this chat's photos now."""
    from app.services.videos import chat as video_chat

    video = card["video"]
    for side in ("start_frame", "end_frame"):
        video[side] = video_chat.frame(state, video.get(side))
    return {"ts": ts, "cards": [card], "outside": True, "id": f"{OFFER_PREFIX}{card['offer_id']}"}


def with_entry(log: Optional[list], entry: dict) -> list:
    """The cards log with the turn's entry, newest last, at most ``ACTION_CARDS_LOG_MAX``."""
    from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_MAX

    return [*(log or []), entry][-ACTION_CARDS_LOG_MAX:]


__all__ = ["OFFER_PREFIX", "SOURCE", "card_entry", "confirm_card", "confirm_offer", "confirms", "frames",
           "idempotency_key", "logged", "offer", "offer_entry", "offer_logged", "post_target", "request",
           "require_photos", "with_entry"]
