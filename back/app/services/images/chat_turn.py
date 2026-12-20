"""The chat's image turn, server side.

The chat composer's Generate image is a turn of its own (``intent="generate_image"``):

* :func:`request` — ``dispatch_turn``, past the turn slot: the target checked (a post
  target must be a board post of this chat), an image on a post named as a base made a
  chat photo of this chat (it outlives a replace of that image), then
  ``jobs.request_generation`` with the chat as destination. Every refusal (credits, the hourly limit, the photos, the model)
  is its HTTP error before anything is written to the chat; the same idempotency key
  answers the same row, and then no second turn runs. :func:`turn_state` is what the
  turn keeps (``TURN_IMAGE_KEY``); :func:`abandon` closes a generation whose turn never
  ran or was stopped before it began drawing (``cancelled``, nothing charged).
  An image the agent draws in a turn (``graph/pipeline/image_draw.py``) is
  asked for the same way from the graph, its refusals that image's card.
* :func:`run` — the graph's image node (``agents/graph/pipeline/image_run.py``), on a
  worker thread: ``jobs.run_generation`` on its own DB session. A Stop cancels the
  node, not the thread, so a generation already drawing finishes and is charged.
* :func:`finish` — the result: a registry entry for the chat photo the image became
  (the next ``n``, ``generated`` + its ``prompt``: the agent's note of it, never a
  vision read), its copy onto the target post through ``chat_attachments.attach``
  (``replace_media_id``: in the old image's place, ``store.take_place``; when the old
  one was a copy of a chat photo, ``placed.replaced_photo_key`` names that photo for its
  card), and the ``image`` card. A placement refused leaves the image in the chat with a
  ``reason_code`` read from the refusal's code, never its words.
* :func:`rescue` — a stopped or failed turn (``agent_run_rescue``): the card its node
  never logged, with the image when it was already made.
* :func:`late` — a generation that finished after its turn was stopped gets its chat number,
  and an image drawn on a board post outside a turn (``post_chat``) its number and its message:
  written with the next turn (``dispatch_turn``) or edit of a photo, shown before then
  (:func:`shown`, the session's reads).
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union

from fastapi import status
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.services.chat_attachments import registry
from app.services.coded_http_error import CodedHTTPException
from app.services.images import jobs
from app.services.videos.model_facts import seedance_takes

logger = logging.getLogger(__name__)

#: A placement refused, by its structured cause (``ActionCard.reason_code``).
NO_TARGET = "no_target"
POST_FULL = "post_full"
MEDIA_MIX = "media_mix"
POST_UNAVAILABLE = "post_unavailable"
POST_GONE = "post_gone"
STOPPED = "stopped"
#: A generation whose turn never began drawing it.
CANCELLED = "cancelled"


def _str(value) -> Optional[str]:
    return str(value) if value is not None else None


def thread_part(post: Optional[dict], segment_position: Optional[int]) -> Optional[int]:
    """The 1-based part of a thread an image is on (``ImageCardPlacement.part``): part 1
    when it has no segment, else its segment's ``position`` + 1; None on a single post
    (the board post's parts, ``post_core.current_parts``)."""
    from app.agents.tools.post_core import current_parts

    part = 1 + (segment_position or 0)
    return part if part > 1 or (isinstance(post, dict) and len(current_parts(post)) > 1) else None


def board_post(state: Any, post_id: Optional[str]) -> Optional[dict]:
    """The chat's board post with this session post id, else None."""
    if not post_id:
        return None
    posts = (state or {}).get("posts") or []
    return next((p for p in posts if isinstance(p, dict) and str(p.get("id")) == str(post_id)), None)


# ─── the request (dispatch_turn) ────────────────────────────────────────────────
def _field(item, name: str):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _as_chat_photos(db: Session, user, state: Any, references) -> tuple[list[dict], list[tuple[ChatAttachment, str]]]:
    """The references with each image on a post named by a chat photo of this chat:
    a replace deletes the post's image, the photo stays, so every Regenerate or edit of the
    result keeps its base. A copy of a chat photo (its file name, ``attach.file_photo_key``)
    is that photo when it is named or live in the registry; a photo this chat already made
    of that media (registry ``source_media_id``), or of its library file (an image drawn on the
    post outside a turn), is reused; else ``library.from_post_media``
    copies it (unsent: bound only once the generation is written). ``(references, made)``,
    ``made`` the new photos with their media id. A media that cannot be copied (not an
    image, storage down) stays as it was named: ``references.validate`` judges it."""
    from app.services.chat_attachments import library
    from app.services.chat_attachments.attach import file_photo_key, photo_key
    from app.services.images import versions

    removed = registry.removed_ids(state)
    live = [e for e in registry.registry(state) if str(e["id"]) not in removed and not registry.expired(e)]
    named = [str(_field(r, "id")) for r in references or () if _field(r, "kind") == "chat_photo"]
    by_key: dict[str, str] = {}
    for photo_id in [*(str(e["id"]) for e in live), *named]:
        try:
            by_key[photo_key(uuid.UUID(photo_id))] = photo_id
        except ValueError:
            continue
    copied: dict[str, str] = {}  # the media this call copied: one named twice is one photo
    by_asset = {asset: photo_id for photo_id, asset in versions.photo_assets(db, user.id, live).items()}
    out: list[dict] = []
    made: list[tuple[ChatAttachment, str]] = []
    for ref in references or ():
        kind, ref_id = _field(ref, "kind"), str(_field(ref, "id"))
        # An example to follow stays one: its role rides with it, whatever names it.
        role = {"role": "example"} if _field(ref, "role") == "example" else {}
        out.append({"kind": kind, "id": ref_id, **role})
        if kind != "post_media":
            continue
        try:
            media = db.query(PostMedia).filter(
                PostMedia.id == uuid.UUID(ref_id), PostMedia.user_id == user.id,
            ).first()
        except ValueError:
            continue
        if media is None or media.status != "uploaded" or media.media_type != "image":
            continue
        made_of = next((str(e["id"]) for e in reversed(live) if registry.same_media(e, media.id, media.asset_id)), None)
        photo_id = by_key.get(file_photo_key(media.file_name) or "") or copied.get(ref_id) or made_of \
            or by_asset.get(str(media.asset_id))
        if photo_id is None:
            try:
                photo = library.from_post_media(db, user, media)
            except Exception:  # noqa: BLE001 - the draw still runs from the post's image
                logger.warning("image turn: post media %s not copied to a chat photo", ref_id, exc_info=True)
                db.rollback()
                continue
            made.append((photo, ref_id))
            photo_id = copied[ref_id] = str(photo.id)
        out[-1] = {"kind": "chat_photo", "id": photo_id, **role}
    return out, made


def known_version(db: Session, user, session_id: str, photo_id) -> Optional[str]:
    """``photo_id`` when it is a photo of this chat (the image is a version of it), else None: a client's word
    for it is never taken as it is."""
    if photo_id is None:
        return None
    found = db.query(ChatAttachment.id).filter(
        ChatAttachment.id == photo_id, ChatAttachment.user_id == user.id, ChatAttachment.session_id == session_id,
    ).first()
    db.commit()
    return str(photo_id) if found is not None else None


def photo_of_media(db: Session, user, state: Any, media_id: Any) -> Optional[str]:
    """The chat photo a post media is (the copy's, or the one :func:`request` made of it), else None."""
    from app.services.images import versions

    try:
        media = db.query(PostMedia.post_id).filter(
            PostMedia.id == uuid.UUID(str(media_id)), PostMedia.user_id == user.id).first()
    except ValueError:
        return None
    if media is None:
        return None
    entries = registry.registry(state)
    held = versions.copies(db, user.id, [media.post_id], entries, versions.photo_assets(db, user.id, entries))
    db.commit()
    item = next((m for m in held.get(media.post_id) or [] if m["id"] == str(media_id)), None)
    return item["chat_ids"][0] if item and item["chat_ids"] else None


def request(db: Session, user, session_id: str, state: dict, image, part: int = 1, *,
            elements: bool = False) -> tuple[ImageGeneration, bool, list[tuple[ChatAttachment, Union[str, dict]]]]:
    """The turn's generation, ``(row, created, base photos)``; raises the coded refusal.

    ``image`` is the request's ``ImageTurnRequest``. A post target that is not on
    this chat's board is 422 ``image_target_unavailable``; a key another chat
    already used is 409 ``image_key_reused``. An image on a post named as a base is
    sent as a chat photo of this chat (:func:`_as_chat_photos`); the photos made for it
    come back bound to the chat with their media id, for ``binding.turn_photos_delta``
    to number (``bases``). A refused request leaves them unsent (the cleanup sweeps them). ``elements``:
    the prompt is the user's own words, its ``@slug`` elements put in and their images
    references of it, made chat photos likewise (``element_photos.for_image``; theirs come with
    their mark). ``part``: the
    thread part a post target's image goes on (a chat action's), its room checked."""
    from app.services.chat_attachments import element_photos
    from app.services.chat_attachments.binding import bind
    from app.services.images.models import MAX_REFERENCES, get_model

    _check_target(state, image.target)
    prompt, match = image.prompt, None
    made: list[tuple[ChatAttachment, Union[str, dict]]] = []
    if jobs.by_key(db, user.id, image.idempotency_key) is not None:
        references = image.references  # the same press: its row is answered as it is
    else:
        _check_room(db, user, state, image, part)
        references, made = _as_chat_photos(db, user, state, image.references)
        if elements:
            model = get_model(image.model)
            kit = element_photos.for_image(db, user, session_id, state, prompt, references,
                                         model.max_references if model else MAX_REFERENCES)
            prompt, references, match, made = kit.prompt, kit.references, kit.match, [*made, *kit.made]
    row, created = jobs.request_generation(
        db, user,
        prompt=prompt, model_id=image.model, aspect=image.aspect, resolution=image.resolution,
        idempotency_key=image.idempotency_key, references=references, match=match,
        target="chat", session_id=session_id,
    )
    if row.session_id != session_id:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "This image was already asked for elsewhere.", code="image_key_reused",
        )
    if created and elements:
        from app.services.videos.element_refs import capture_named

        capture_named(db, user.id, image.prompt, "image", row.id)  # element_used
    if not created or not made:
        return row, created, []
    why = {photo.id: media_id for photo, media_id in made}
    bound = bind(db, user.id, session_id, [photo.id for photo, _ in made])
    return row, created, [(photo, why[photo.id]) for photo in bound]


def _check_target(state: Any, target) -> None:
    if target is not None and target.kind == "post" and board_post(state, target.post_id) is None:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That post is no longer in this chat. Pick another post or the chat.",
            code="image_target_unavailable",
        )


#: An image refused before it is drawn: its post can take no more (``attach.room_refusal``).
POST_NO_ROOM = "image_post_full"


def _went_out(state: Any, post: dict, user) -> bool:
    from app.services.chat_attachments.new_draft import closed_why

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state or {})
    return closed_why(snapshot, post.get("id"), user.id) is not None


def _check_room(db: Session, user, state: Any, image, part: int = 1) -> None:
    """A post target with no room for one more image (its network's limit or media rule,
    the copy's own check, ``attach.room_refusal``) is refused before anything is drawn or
    charged; the planners say it first, this holds every path. A new row only."""
    from app.agents.tools.post_limits import turn_destination
    from app.models.post import Post
    from app.services.chat_attachments.attach import photo_platform, post_media_limit, room_refusal, went_out as attach_went_out
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_url_rules import _Candidate
    from app.services.sessions.posts import card_post_id

    target = image.target
    post = board_post(state, target.post_id) if target is not None and target.kind == "post" else None
    if post is None:
        return
    try:
        row = db.query(Post).filter(Post.id == uuid.UUID(str(card_post_id(db, user, post))), Post.user_id == user.id).first()
    except (TypeError, ValueError):
        return  # no card post yet: an empty post
    if row is None:
        return
    replacing = str(image.replace_media_id or "")
    part = media_part(db, user, image.replace_media_id) or part  # a replace needs room on its own part
    held = [m for m in _existing_part_media(db, row, part) if str(m.id) != replacing]
    # The image drawn is a JPEG (``generate.to_jpeg``), never the PNG ``room_refusal`` assumes.
    platform = photo_platform(state, post, turn_destination(state))
    refused = room_refusal(platform, held, _Candidate("image", "image/jpeg"), max_items=post_media_limit(db, row, platform))
    db.commit()
    if refused is not None and (attach_went_out(db, user.id, row) or _went_out(state, post, user)):
        return  # a post that went out: a new draft copying it takes the image, room made (``new_draft``)
    if refused is not None:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{refused.message.rstrip('.')}. Pick another post or the chat.",
            code=POST_NO_ROOM,
        )


def media_part(db: Session, user, media_id: Any) -> Optional[int]:
    """The 1-based thread part a post media is on; None when it is gone."""
    if not media_id:
        return None
    row = db.query(PostMedia.segment_id).filter(
        PostMedia.id == uuid.UUID(str(media_id)), PostMedia.user_id == user.id).first()
    if row is None:
        return None
    position = db.query(PostSegment.position).filter(PostSegment.id == row.segment_id).scalar() if row.segment_id else 0
    return None if position is None else position + 1


def places_with_room(db: Session, user, state: Any, image, places: list[dict]) -> tuple[list[dict], list[str]]:
    """``(the places that can take the image, the post ids that can not)`` of an image for several
    (``{post_id, replace_media_id, part}``); raises the first refusal when none can."""
    kept, full, first = [], [], None
    for place in places:
        probe = image.model_copy(update={
            "target": image.target.model_copy(update={"kind": "post", "post_id": place["post_id"]}),
            "replace_media_id": uuid.UUID(place["replace_media_id"]) if place.get("replace_media_id") else None,
        })
        try:
            _check_room(db, user, state, probe, int(place.get("part") or 1))
            kept.append(place)
        except CodedHTTPException as exc:
            first = first or exc
            full.append(place["post_id"])
    if not kept and first is not None:
        raise first
    return kept, full


def turn_state(row: ImageGeneration, image, part: int = 1, *, version_of: Optional[str] = None,
               also: Optional[list[dict]] = None, no_room: Optional[list[str]] = None) -> dict:
    """What the turn keeps for its image node (``TURN_IMAGE_KEY``); ``part``: a post target's thread part;
    ``version_of``: the chat photo it redraws or changes; ``also``: the further places one draw goes to, ``no_room``
    the posts named that could not take it."""
    return {
        "generation_id": str(row.id),
        "target": {"kind": image.target.kind, "post_id": image.target.post_id,
                   **({"part": part} if part > 1 and image.target.kind == "post" else {}),
                   **({"also": also} if also else {}), **({"no_room": no_room} if no_room else {})},
        "version_of": version_of,
        "replace_media_id": _str(image.replace_media_id),
        # A failed carousel slide's Try again: the new image goes right before this one.
        "before_media_id": _str(getattr(image, "before_media_id", None)),
        "offer_id": image.offer_id,
        # Its shape, for the drawing chip's placeholder (``image_draw.drawing_chip``).
        "aspect": image.aspect,
        # Where it was asked from (its event's ``source``): an offer press without one is the card's Generate.
        "source": image.source or ("offer_card" if image.offer_id else None),
    }


def abandon(db: Session, generation_id) -> bool:
    """Close a generation no run has claimed yet as ``cancelled`` (nothing charged).
    One already drawing is left to finish. True when it was closed."""
    db.rollback()
    closed = db.execute(
        update(ImageGeneration)
        .where(ImageGeneration.id == uuid.UUID(str(generation_id)), ImageGeneration.status == "queued")
        .values(status="failed", error_code=CANCELLED, finished_at=jobs._now())
    ).rowcount
    db.commit()
    return bool(closed)


# ─── the run (graph/pipeline/image_run.py, on a worker thread) ─────────────────
def stop_asked(state: Any) -> Optional[Callable[[], bool]]:
    """Whether the user stopped this turn, read now (its task's cancel flag, which the
    graph reads only every half second); None when the state names no task."""
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.services.task_redis import is_task_cancelled
    record = (state or {}).get(TURN_RECORD_KEY) if hasattr(state, "get") else None
    task_id = record.get("task_id") if isinstance(record, dict) else None
    return (lambda: is_task_cancelled(str(task_id))) if task_id else None


def run(generation_id: str, source: Optional[str] = None, gone: Optional[threading.Event] = None,
        guidance: str = "", delivered: Optional[threading.Event] = None,
        stopped: Optional[Callable[[], bool]] = None, *, tracking: Optional[dict] = None) -> str:
    """``jobs.run_generation`` on its own session; its final status. A crash closes
    the row as ``internal_error`` (no charge), as the image task does. ``guidance``: the
    turn's skills for the image (``turn_skills.image_guidance``), sent to the image model
    after the prompt, never stored with it; ``delivered`` is set as the image model is
    called with it (the turn then logs those skills as applied). A turn already
    ``stopped`` (:func:`stop_asked`) never draws: the row closes ``cancelled``.

    Its ``ai_image_generated`` is :func:`finish`'s, which knows where the image went;
    when the node is ``gone`` (stopped while drawing: no finish of its own will come)
    it is sent here, the image left in the chat (``reason_code`` ``stopped``)."""
    from app.database import SessionLocal

    db = SessionLocal()
    tracking = tracking if tracking is not None else {}
    try:
        if stopped is not None and stopped() and abandon(db, generation_id):
            return "cancelled"
        if guidance:
            logger.info("AI image: chat generation %s with skill guidance chars=%d", generation_id, len(guidance))
        outcome = jobs.run_generation(
            db, uuid.UUID(str(generation_id)), source=source, announce=False, guidance=guidance,
            on_call=delivered.set if delivered is not None and guidance else None,
            tracking=tracking,
        )
        if outcome == "succeeded" and gone is not None and gone.is_set():
            row = db.get(ImageGeneration, uuid.UUID(str(generation_id)))
            jobs.capture_generated(row, source=source, placed="chat", reason_code=STOPPED, **tracking)
        return outcome
    except Exception:
        logger.error("AI image: chat generation %s crashed", generation_id, exc_info=True,
                     extra={"failure_kind": "ai_image_chat_turn"})
        try:
            jobs.mark_failed(db, uuid.UUID(str(generation_id)), "internal_error")
        except Exception:  # noqa: BLE001 - logged above
            logger.error("AI image: could not close generation %s", generation_id, exc_info=True)
        return "failed"
    finally:
        db.close()


# ─── the result ─────────────────────────────────────────────────────────────────
@dataclass
class Finished:
    """What the turn writes: the registry entry (None when there is no photo, or it
    is numbered already), the board posts changed by the placement, and the card."""

    card: dict
    entry: Optional[dict] = None
    posts: list[dict] = field(default_factory=list)

    @property
    def post(self) -> Optional[dict]:
        return self.posts[0] if self.posts else None


def _entry(state: Any, photo: ChatAttachment, row: ImageGeneration,
           version_of: Optional[str] = None) -> tuple[dict, bool]:
    """The photo's registry entry, ``(entry, new)``; a new one takes the next ``n`` (and the photo it is a
    version of)."""
    entries = registry.registry(state)
    known = next((e for e in entries if str(e.get("id")) == str(photo.id)), None)
    if known is not None:
        return known, False
    n = max((int(e.get("n") or 0) for e in entries), default=0) + 1
    return {
        "n": n, "id": str(photo.id), "url": photo.public_url, "w": photo.width, "h": photo.height,
        "mime": photo.mime_type, "r2_key": photo.r2_key,
        "expires_at": photo.expires_at.isoformat() if photo.expires_at else None,
        "generated": True, "prompt": row.prompt, "generation_id": str(row.id),
        **({"version_of": version_of} if version_of else {}),
    }, True


def _generation(row: ImageGeneration, photo: Optional[ChatAttachment]) -> dict:
    return {
        "id": str(row.id), "status": row.status, "error_code": row.error_code,
        "credits_charged": float(row.credits_charged or 0),
        "image_url": photo.public_url if photo is not None and row.status == "succeeded" else None,
    }


def _references(db: Session, row: ImageGeneration, state: Any) -> list[dict]:
    known = registry.by_id(state)
    out = []
    for ref in row.references or []:
        kind, ref_id = ref.get("kind"), str(ref.get("id"))
        if kind not in ("chat_photo", "post_media"):
            continue  # a library file (an AI app's Elements image) is none of the card's kinds
        # ``role`` "example": a photo followed as an example, not changed; None a base.
        item: dict = {"kind": kind, "id": ref_id, "n": None, "url": None,
                      "role": "example" if ref.get("role") == "example" else None}
        if kind == "chat_photo":
            entry = known.get(ref_id)
            if entry is not None:
                item["n"], item["url"] = entry.get("n"), entry.get("url")
            else:
                photo = db.get(ChatAttachment, uuid.UUID(ref_id))
                item["url"] = photo.public_url if photo is not None else None
        else:
            # Its library copy when it has one: a replaced image's own object goes with it.
            media = db.get(PostMedia, uuid.UUID(ref_id))
            asset = db.get(MediaAsset, media.asset_id) if media is not None and media.asset_id else None
            item["url"] = asset.public_url if asset is not None else (media.public_url if media is not None else None)
        out.append(item)
    return out


def card(db: Session, row: ImageGeneration, state: Any, turn: dict, photo: Optional[ChatAttachment] = None,
         n: Optional[int] = None) -> dict:
    """The ``image`` card for this generation as it stands (``ActionCard`` fields)."""
    return {
        "kind": "image",
        "generation": _generation(row, photo),
        "chat_photo_id": str(photo.id) if photo is not None else None,
        "photo_n": n,
        "prompt": row.prompt,
        # What the image model got beyond the fixed template: the prompt with the skills and post
        # words sent after it, else the prompt alone; ``verbatim``: the user's own prompt.
        "sent_prompt": row.sent_prompt or row.prompt,
        "verbatim": bool(turn.get("verbatim")),
        "model": row.model,
        "aspect": row.aspect,
        "resolution": row.resolution,
        "references": _references(db, row, state),
        "price_credits": int(row.price_credits or 0),
        "offer_id": turn.get("offer_id"),
        "placed": None,
        "reason_code": None,
        # The chat photo it redraws or changes; the key is there on every card (``versions``).
        "version_of": turn.get("version_of"),
        # A character sheet (the Create character skill drew it): the card offers to save it as an element.
        **({"save_as": turn["save_as"]} if turn.get("save_as") else {}),
        # A character Seedance refuses if it is a realistic person: the reply's line names the model that takes it.
        **({"not_for_seedance": True} if turn.get("save_as") == "character"
           and not seedance_takes(row.model, row.references) else {}),
        # A carousel slide (``carousel_draw``): its deck, place and post, kept
        # through a refused, made or rescued card so the chat shows the deck as one strip.
        **{key: turn[key] for key in CAROUSEL_FIELDS if turn.get(key) is not None},
    }


#: The fields a carousel slide's turn carries onto its card (``ActionCard``).
CAROUSEL_FIELDS = ("carousel_id", "slide", "carousel_post_id")


def _place_on_copy(db: Session, user, state: Any, post: dict, photo: ChatAttachment, n: int,
                   replacing: Optional[uuid.UUID], why: str) -> tuple[Optional[dict], Optional[dict], Optional[str]]:
    """The image onto a new draft copying ``post``, which went out (``new_draft``): the
    copy of the image it redraws gives its place. ``placed`` names the post it was made
    from and why (``copied_from``, ``closed``, ``network``: the reply's line only)."""
    from app.services.chat_attachments import attach, new_draft
    from app.services.chat_attachments.post_replace import put_in_place

    platform = attach.photo_platform(state, post)
    board = None
    try:
        board, target, swap = new_draft.copy_with_room(db, user, state, post, platform=platform, replacing=replacing)
        view = {**(state or {}), "posts": [*((state or {}).get("posts") or []), board]}
        if swap is not None:
            media, _replaced = put_in_place(db, user, target.id, photo, number=n, platform=platform, old_id=swap,
                                            part=media_part(db, user, swap) or 1, state=view)
        else:
            media = attach.attach_chat_photo(db, user, target.id, photo, number=n, platform=platform, state=view)
    except Exception:  # noqa: BLE001 - the image stays in the chat; logged
        if board is not None:
            new_draft.discard(db, user, board)
        db.rollback()
        logger.error("AI image: could not put chat image %s on a copy of post %s", photo.id, post.get("id"),
                     exc_info=True, extra={"failure_kind": "ai_image_chat_turn"})
        return None, None, POST_UNAVAILABLE
    numbers = [str(p.get("id")) for p in view["posts"] if isinstance(p, dict)]
    placed = {
        "session_post_id": board["id"], "number": numbers.index(board["id"]) + 1,
        "media_id": str(media.id) if media is not None else None, "replaced_media_id": None, "part": None,
        "copied_from": numbers.index(str(post.get("id"))) + 1 if str(post.get("id")) in numbers else None,
        "closed": why, "network": attach.platform_label(platform),
    }
    return placed, board, None


def put_before(db: Session, user, media: PostMedia, before_id: Any) -> bool:
    """Move the new ``media`` right before ``before_id`` on its post (a failed carousel slide's
    Try again back at its place); False, the image left last, when that one is gone."""
    from app.services.media import get_post_media, reorder_media

    try:
        before = uuid.UUID(str(before_id))
    except ValueError:
        return False
    current = [m.id for m in get_post_media(db, media.post_id) if m.id != media.id]
    if before not in current:
        return False
    at = current.index(before)
    reorder_media(db, user.id, media.post_id, [*current[:at], media.id, *current[at:]])
    return True


def places(turn: dict) -> list[dict]:
    """Where the turn puts its image: ``{post_id, replace_media_id, part, before_media_id}`` each; [] the chat."""
    target = turn.get("target") or {}
    if target.get("kind") != "post":
        return []
    return [{"post_id": target.get("post_id"), "replace_media_id": turn.get("replace_media_id"),
             "part": target.get("part"), "before_media_id": turn.get("before_media_id")}, *(target.get("also") or [])]


def _place(db: Session, user, state: Any, turn: dict, photo: ChatAttachment,
           n: int) -> tuple[list[dict], list[dict], list[dict]]:
    """``(placed, the board posts changed, {post_id, number, reason} per place that took none)``: one image on
    every place of the turn, each on its own."""
    state = dict(state or {})
    ids = [str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, dict)]
    placed: list[dict] = []
    changed: dict[str, dict] = {}
    missed: list[dict] = []
    copied: set[str] = set()
    for place in places(turn):
        post_id = str(place.get("post_id"))
        if post_id in copied:
            continue  # its new draft has it: one copy of a post that went out
        done, post, reason = _place_one(db, user, state, place, photo, n)
        if done is None:
            missed.append({"post_id": post_id, "number": ids.index(post_id) + 1 if post_id in ids else None,
                           "reason": reason})
            continue
        placed.append(done)
        if done.get("closed"):
            copied.add(post_id)
        if post is not None:
            changed[str(post.get("id"))] = post
            posts = [p for p in state.get("posts") or [] if isinstance(p, dict)]
            state["posts"] = ([post if str(p.get("id")) == str(post.get("id")) else p for p in posts]
                              if any(str(p.get("id")) == str(post.get("id")) for p in posts) else [*posts, post])
    return placed, list(changed.values()), missed


def _photo_key_of(db: Session, user, state: Any, media_id: uuid.UUID) -> Optional[str]:
    """The key of the chat photo a post's image is (``attach.photo_key``): the one its file name names, else
    the registry's photo of that media or library file; None when it is none."""
    from app.services.chat_attachments.attach import file_photo_key, photo_key

    name = db.query(PostMedia.file_name).filter(PostMedia.id == media_id, PostMedia.user_id == user.id).scalar()
    if key := file_photo_key(name):
        return key
    photo_id = photo_of_media(db, user, state, media_id)
    return photo_key(uuid.UUID(photo_id)) if photo_id else None


def _place_one(db: Session, user, state: Any, place: dict, photo: ChatAttachment,
               n: int) -> tuple[Optional[dict], Optional[dict], Optional[str]]:
    """``(placed, the board post changed, reason_code)``: one of the first two, or the code."""
    from fastapi import HTTPException

    from app.mcp.errors import McpFailure
    from app.services.chat_attachments import attach
    from app.services.chat_attachments.post_replace import put_in_place
    from app.services.coded_http_error import SAVED_DRAFT_GONE

    post = board_post(state, place.get("post_id"))
    if post is None:
        return None, None, POST_GONE
    replace_id = place.get("replace_media_id")
    replacing = uuid.UUID(replace_id) if replace_id else None
    # The chat photo the image to replace is, read before it comes off: that photo's
    # card reads "replaced on post N" (``sessions/image_offers``).
    old_key = _photo_key_of(db, user, state, replacing) if replacing is not None else None
    try:
        target_post, created = attach.card_target(db, user, state, post)
        target_id = target_post.id
        platform, part, replaced = attach.photo_platform(state, post), int(place.get("part") or 1), False
        if replacing is not None:
            media, replaced = put_in_place(
                db, user, target_id, photo, number=n, platform=platform, old_id=replacing,
                part=media_part(db, user, replacing) or part, state=state,
            )
        else:
            media = attach.attach_chat_photo(db, user, target_id, photo, number=n, platform=platform, state=state,
                                             part=part)
    except attach.AttachRefused as refused:
        db.rollback()
        if refused.code == SAVED_DRAFT_GONE:
            # A post that went out: a new draft copying it takes the image.
            from app.services.chat_attachments import new_draft

            why = new_draft.refused_why(state, post.get("id"), user.id, refused)
            if why is not None:
                return _place_on_copy(db, user, state, post, photo, n, replacing, why)
        reason = {attach.POST_FULL: POST_FULL, attach.NOT_ALLOWED: MEDIA_MIX, SAVED_DRAFT_GONE: POST_GONE}
        return None, None, reason.get(refused.code, POST_UNAVAILABLE)
    except (HTTPException, McpFailure):  # mid-publish, the quota, storage
        db.rollback()
        return None, None, POST_UNAVAILABLE
    except Exception:  # noqa: BLE001 - the image stays in the chat; logged
        db.rollback()
        logger.error("AI image: could not put chat image %s on post %s", photo.id, post.get("id"),
                     exc_info=True, extra={"failure_kind": "ai_image_chat_turn"})
        return None, None, POST_UNAVAILABLE
    if media is not None and replacing is None and place.get("before_media_id"):
        put_before(db, user, media, place["before_media_id"])
    segment = db.get(PostSegment, media.segment_id) if media is not None and media.segment_id else None
    changed = dict(post)
    if created:
        changed["db_post_id"] = str(target_id)
    if media is not None:
        changed["media_rev"] = int(post.get("media_rev") or 0) + 1
    numbers = [str(p.get("id")) for p in (state or {}).get("posts") or [] if isinstance(p, dict)]
    placed = {
        "session_post_id": str(post.get("id")),
        "number": numbers.index(str(post.get("id"))) + 1 if str(post.get("id")) in numbers else None,
        "media_id": str(media.id) if media is not None else None,
        "replaced_media_id": replace_id if replaced else None,
        "part": thread_part(post, segment.position if segment is not None else None),
    }
    if replaced and old_key:
        placed["replaced_photo_key"] = old_key  # kept in the log only (not an ``ImageCardPlacement`` field)
    return placed, changed, None


def finish(user_id: str, state: dict, turn: dict, *, place: bool = True) -> Finished:
    """The turn's result from its generation row (blocking; its own DB session)."""
    from app.database import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    try:
        row = db.get(ImageGeneration, uuid.UUID(str(turn["generation_id"])))
        if row is None or str(row.user_id) != str(user_id):
            raise LookupError(f"generation {turn.get('generation_id')} is not this user's")
        photo = jobs.chat_photo_of(db, row) if row.status == "succeeded" else None
        if photo is None:
            return Finished(card=card(db, row, state, turn))
        entry, new = _entry(state, photo, row, turn.get("version_of"))
        after = {**state, registry.REGISTRY_KEY: [*registry.registry(state), entry] if new else registry.registry(state)}
        result = card(db, row, after, turn, photo, entry["n"])
        if place:
            user = db.get(User, row.user_id)
            placed, posts, missed = _place(db, user, after, turn, photo, int(entry["n"]))
            missed += [{"post_id": i, "number": _number(after, i), "reason": POST_FULL}
                       for i in (turn.get("target") or {}).get("no_room") or []]
            result["placed"] = placed[0] if placed else None
            result["reason_code"] = None if placed else (missed[0]["reason"] if missed else NO_TARGET)
            if len(placed) > 1:
                result["placed_on"] = placed
            if placed and missed:
                result["missed_on"] = missed  # the log's and the reply line's only
            if not placed and result["version_of"]:
                # The board posts that keep the version there is until it is replaced (the reply line's).
                result["version_on"] = _stands_on(db, user, after, str(photo.id))
            _announce(row, turn, result["placed"], result["reason_code"])
        else:
            # A stopped turn (rescue): kept in the chat — STOPPED when a post was asked for.
            posts = []
            result["reason_code"] = STOPPED if (turn.get("target") or {}).get("kind") == "post" else NO_TARGET
            _announce(row, turn, None, result["reason_code"])
        return Finished(card=result, entry=entry if new else None, posts=posts)
    finally:
        db.close()


def _number(state: Any, post_id: Any) -> Optional[int]:
    ids = [str(p.get("id")) for p in (state or {}).get("posts") or [] if isinstance(p, dict)]
    return ids.index(str(post_id)) + 1 if str(post_id) in ids else None


def _stands_on(db: Session, user, state: Any, photo_id: str) -> list[int]:
    """The board numbers of the posts another version of the photo stands on."""
    from app.services.images import versions
    from app.services.sessions.image_offers import board_posts

    entries = registry.registry(state)
    assets = versions.photo_assets(db, user.id, entries)
    of = versions.family(versions.families(state, entries=entries, assets=assets), photo_id)
    board = board_posts(state)
    held = versions.copies(db, user.id, list(board), entries, assets)
    db.commit()
    return sorted(board[i][0] for i, items in held.items()
                  if versions.to_replace(items, of, versions.numbers(entries), photo_id=photo_id))


def _announce(row: ImageGeneration, turn: dict, placed: Optional[dict], reason: Optional[str]) -> None:
    """The turn's ``ai_image_generated``: ``placed`` post or chat, and why not on its post
    (``reason_code``) when a post was asked for; never the prompt."""
    jobs.capture_generated(
        row, source=turn.get("source"), placed="post" if placed else "chat",
        **(turn.get("tracking") or {}),
        **({"reason_code": reason} if not placed and reason != NO_TARGET else {}),
    )


# ─── a stopped or failed turn (agent_run_rescue) ───────────────────────────────
def logged_generation_ids(cards_log: Any) -> set[str]:
    """The generations whose ``image`` card is in the chat already (``cards_log``: the
    chat's ``ACTION_CARDS_LOG_KEY``)."""
    ids: set[str] = set()
    for entry in cards_log or []:
        for item in (entry.get("cards") or []) if isinstance(entry, dict) else []:
            gen = item.get("generation") if isinstance(item, dict) and item.get("kind") == "image" else None
            if isinstance(gen, dict) and gen.get("id"):
                ids.add(str(gen["id"]))
    return ids


def rescue(user_id: str, state: dict, turn: dict) -> Optional[Finished]:
    """The card a stopped or failed image turn owes (its node never logged one).

    Never drawn yet: closed as ``cancelled``. Drawing: left to finish, and charged — the
    card reads its state on every GET and the next turn numbers its photo (:func:`adopt`).
    Made already: numbered, kept in the chat only — a stopped turn never changes its post.
    None when the row is not there."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        abandon(db, turn["generation_id"])
        exists = db.get(ImageGeneration, uuid.UUID(str(turn["generation_id"]))) is not None
    finally:
        db.close()
    if not exists:
        return None
    result = finish(user_id, state, turn, place=False)
    if result.card["generation"]["status"] in ("queued", "running"):
        result.card["reason_code"] = STOPPED
    return result


# ─── a late result, and one drawn outside a turn ───────────────────────────────
@dataclass
class Late:
    """What the chat's state does not hold yet: its photos' entries, and the cards log
    with the images drawn outside a turn (None: as it is)."""

    entries: list[dict] = field(default_factory=list)
    log: Optional[list] = None

    def delta(self, state: Any) -> dict:
        """The state write; ``{}`` for nothing. Entries and log go together, always."""
        if not self.entries:
            return {}
        return {registry.REGISTRY_KEY: [*registry.registry(state), *self.entries],
                **({ACTION_CARDS_LOG_KEY: self.log} if self.log is not None else {})}

    def over(self, state: dict) -> dict:
        """``state`` as it reads with them (a copy; ``state`` itself when there are none)."""
        delta = self.delta(state)
        return {**state, **delta} if delta else state


def late(db: Session, user_id, session_id: str, state: dict) -> Late:
    """This chat's generated photos not numbered yet: made after their turn was stopped, or
    drawn on a board post outside a turn (``post_chat``; with its message for the cards
    log). Written by the next send (``sessions/chat``, before its own photos are numbered)
    and by an edit of an unnumbered photo (``chat_attachments``); the session's reads show
    the same before then (:func:`shown`): one call, so the two never differ. A photo
    deleted before it was numbered is left out.

    A finished AI video of this chat (``videos.chat``) is adopted the same way, in the
    same numbering and time order ("Video N"), each with its message (a ``video`` card)."""
    from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_MAX
    from app.services.images import post_chat, versions
    from app.services.videos import chat as video_chat

    state = state or {}
    log = list(state.get(ACTION_CARDS_LOG_KEY) or [])
    known = {str(e.get("id")) for e in registry.registry(state)} | registry.removed_ids(state)
    rows = (
        db.query(ImageGeneration, ChatAttachment)
        .join(ChatAttachment, ChatAttachment.id == ImageGeneration.chat_attachment_id)
        .filter(
            ImageGeneration.user_id == user_id, ChatAttachment.session_id == session_id,
            ImageGeneration.status == "succeeded", ChatAttachment.status == "uploaded",
        )
        .order_by(ImageGeneration.finished_at)
        .all()
    )
    logged = logged_generation_ids(log)
    videos = video_chat.finished(db, user_id, session_id)
    offered = video_chat.offered_ids(log)
    videos_logged = video_chat.logged_ids(log) | {
        str(row.id) for row, _ in videos if row.offer_id and str(row.offer_id) in offered}  # its offer card shows it
    made = [(row, photo, False) for row, photo in rows] + [(row, photo, True) for row, photo in videos]
    made.sort(key=lambda item: item[0].finished_at or item[0].created_at)
    out = Late()
    for row, photo, is_video in made:
        if str(photo.id) in known:
            continue
        now = {**state, registry.REGISTRY_KEY: [*registry.registry(state), *out.entries]}
        if is_video:
            entry = video_chat.entry(now, photo, row)
            out.entries.append(entry)
            if str(row.id) not in videos_logged:
                log = _with_outside(log, video_chat.outside_entry(db, row, photo, now, entry))
                out.log = log = log[-ACTION_CARDS_LOG_MAX:]
            continue
        outside = post_chat.is_outside(row) and str(row.id) not in logged
        version_of = versions.logged_version(log, row.id)
        if outside and row.replaced_photo_key:
            version_of = next((str(e["id"]) for e in registry.registry(now)
                               if str(e["id"]).replace("-", "").startswith(row.replaced_photo_key)), None)
        entry, _new = _entry(now, photo, row, version_of)
        out.entries.append(entry)
        if outside:
            log = _with_outside(log, _outside_entry(db, row, photo, now, entry))
            out.log = log = log[-ACTION_CARDS_LOG_MAX:]
    db.commit()
    return out


def _with_outside(log: list, entry: dict) -> list:
    """The cards log with ``entry`` in time order."""
    at = next((i for i, e in enumerate(log) if isinstance(e, dict) and (e.get("ts") or 0) > entry["ts"]), len(log))
    return [*log[:at], entry, *log[at:]]


def _outside_entry(db: Session, row: ImageGeneration, photo: ChatAttachment, state: dict, entry: dict) -> dict:
    """The cards-log entry of an image drawn on a board post outside a turn: a message of its
    own (``outside``, ``id``; ``sessions/action_cards``), never a reply's receipt."""
    from app.services.sessions.image_offers import board_posts

    after = {**state, registry.REGISTRY_KEY: [*registry.registry(state), entry]}
    result = card(db, row, after, {"version_of": entry.get("version_of")}, photo, entry["n"])
    if entry.get("version_of"):
        # The base it took the place of is gone with its post media; the chat photo it was stays.
        base = registry.by_id(after)[entry["version_of"]]
        result["references"] = [
            {**ref, "kind": "chat_photo", "id": str(base["id"]), "n": base.get("n"), "url": base.get("url")}
            if ref["kind"] == "post_media" and ref["id"] == str(row.replace_media_id) else ref
            for ref in result["references"]
        ]
    number, session_post_id, post = board_posts(state).get(row.post_id) or (None, None, None)
    if post is not None:
        media = db.get(PostMedia, row.media_id) if row.media_id is not None else None
        segment = db.get(PostSegment, media.segment_id) if media is not None and media.segment_id else None
        replaced = row.replace_media_id is not None and db.get(PostMedia, row.replace_media_id) is None
        result["placed"] = {
            "session_post_id": session_post_id, "number": number, "media_id": _str(row.media_id),
            "replaced_media_id": str(row.replace_media_id) if replaced else None,
            "part": thread_part(post, segment.position if segment is not None else None) if media is not None else None,
            **({"replaced_photo_key": row.replaced_photo_key} if replaced and row.replaced_photo_key else {}),
        }
    return {"ts": (row.finished_at or row.created_at).timestamp(), "cards": [result], "outside": True,
            "id": f"image:{row.id}"}


def shown(session_id: str, state: dict) -> dict:
    """The chat's state as a read shows it: with :func:`late`'s photos and messages, never written
    (blocking, on its own DB session). As it is while a turn runs or its rescue is still writing:
    the turn's own image takes the next number, so nothing is numbered around it. A failure shows
    the chat without them."""
    from app.database import SessionLocal
    from app.services.adk_session import is_session_busy
    from app.services.task_redis import get_session_task, is_rescue_pending

    user_id = (state or {}).get("_user_id")
    if not user_id:
        return state
    try:
        if get_session_task(session_id) or is_rescue_pending(session_id) or is_session_busy(session_id):
            return state
        db = SessionLocal()
        try:
            return late(db, uuid.UUID(str(user_id)), session_id, state).over(state)
        finally:
            db.close()
    except Exception:
        logger.error("AI image: late images not shown session=%s", session_id, exc_info=True,
                     extra={"failure_kind": "ai_image_late"})
        return state


__all__ = [
    "CANCELLED", "Finished", "Late", "MEDIA_MIX", "NO_TARGET", "POST_FULL", "POST_GONE", "POST_NO_ROOM", "POST_UNAVAILABLE",
    "STOPPED",
    "abandon", "board_post", "card", "finish", "known_version",
    "late", "logged_generation_ids", "media_part", "photo_of_media", "places", "places_with_room", "request", "rescue", "run", "shown", "stop_asked", "thread_part", "turn_state",
]
