"""What came of each video card, read on the session's GET (``image_offers``' video half).

A reply's ``video_offer`` card (``graph/pipeline/video_offer_card``) carries an ``offer_id``: its
click is ``POST /api/videos/generate`` with that ``offer_id`` (its idempotency key), and the dialog
opened from it ("Options…") sends the ``offer_id`` too, with a key of its own — so the generation a
card made is the newest ``video_generations`` row with that ``offer_id`` (:func:`read`). The card
shows it as ``video.generation``: queued or running ("Making your video…"), failed with its code
(nothing charged: the next press makes a new one), or made: the chat's video it became, shown on
that card (``video_n``, ``url``; no message of its own) — never a fresh Generate that invites a
second press after a reload.

A ``video`` card (a message of its own, ``videos.chat.outside_entry``) names its generation: read
back the same way, with its file while the chat's video is there (``url``; none once deleted or
removed), its number, a post target's ``placed`` / ``place_reason`` and ``placed_on`` — every board
post holding the video now (:func:`_placements`: a copy put there by "Add to post" too).
An open generation past its time is closed here (``jobs.close_stale``), one whose worker died is
picked up again (``pipeline.revive``).
"""

from __future__ import annotations

from typing import Iterable, Optional
from uuid import UUID

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import (
    ChatMessage, ImageCardPlacement, VideoCardAudio, VideoCardElement, VideoCardFrame, VideoCardGeneration,
    VideoCardReference,
)

#: ``read``'s keys: an offer's by its ``offer_id``, a ``video`` card's by its generation id.
OFFER_KEY = "video_offer:"
VIDEO_KEY = "video:"
#: ``read``'s addresses of every card's files, by id: a card not started has them read too, so its clips play.
FILES_KEY = "video_files"


def _uuid(value) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _cards(state: dict, kind: str) -> list[dict]:
    return [
        card
        for entry in state.get(ACTION_CARDS_LOG_KEY) or [] if isinstance(entry, dict)
        for card in entry.get("cards") or []
        if isinstance(card, dict) and card.get("kind") == kind
    ]


def read(state: dict) -> dict[str, dict]:
    """``{"video_offer:<offer_id>" | "video:<generation id>": {"generation", "chat_attachment_id", "video_n",
    "url", "duration_seconds", "width", "height", "placed", "place_reason", "placed_on"}}`` for the session's
    own user (blocking: call it through ``run_off_loop``)."""
    from app.database import SessionLocal
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.video_generation import VideoGeneration
    from app.services.chat_attachments import registry
    from app.services.sessions.image_offers import board_posts
    from app.services.images import references as image_refs
    from app.services.videos import chat as video_chat, element_refs, jobs, pipeline
    from app.services.videos import references as video_refs

    state = state or {}
    user_id = _uuid(state.get("_user_id"))
    offers = list(dict.fromkeys(k for k in (_uuid(c.get("offer_id")) for c in _cards(state, "video_offer")) if k))
    ids = list(dict.fromkeys(k for k in (
        _uuid(((c.get("video") or {}).get("generation") or {}).get("id")) for c in _cards(state, "video")) if k))
    if user_id is None or not (offers or ids):
        return {}
    db = SessionLocal()
    try:
        by_offer = db.query(VideoGeneration).filter(
            VideoGeneration.user_id == user_id, VideoGeneration.offer_id.in_(offers),
        ).order_by(VideoGeneration.created_at).all() if offers else []
        made = db.query(VideoGeneration).filter(
            VideoGeneration.user_id == user_id, VideoGeneration.id.in_(ids),
        ).all() if ids else []
        rows = list({row.id: row for row in [*by_offer, *made]}.values())
        jobs.close_stale(db, rows)
        for row in rows:
            pipeline.revive(db, row)
        photo_ids = [row.chat_attachment_id for row in rows if row.chat_attachment_id is not None]
        photos = {p.id: p for p in db.query(ChatAttachment).filter(ChatAttachment.id.in_(photo_ids)).all()} \
            if photo_ids else {}
        assets = {a.id: a for a in db.query(MediaAsset).filter(MediaAsset.id.in_(
            [row.asset_id for row in rows if row.asset_id is not None])).all()}
        board = board_posts(state)
        placements = _placements(db, user_id, board, list(photos.values())) if board else {}
        numbers = {str(e["id"]): e.get("n") for e in registry.registry(state)}
        gone = registry.removed_ids(state)
        cards = [c["video"] for kind in ("video_offer", "video") for c in _cards(state, kind)
                 if isinstance(c.get("video"), dict)]
        shown = _file_urls(db, user_id, rows, cards)
        # Who the cards name, by the generation each made: the set may have been changed on the card since.
        named = {str(c.get("offer_id") or ((c.get("video") or {}).get("generation") or {}).get("id")): [
            e.get("slug") for e in (c.get("video") or {}).get("element_map") or [] if isinstance(e, dict)]
            for kind in ("video_offer", "video") for c in _cards(state, kind)}

        def with_url(frame: Optional[dict]) -> Optional[dict]:
            # A library or post file's own address: the chat's registry knows only chat photos (
            # the viewer's Reference photos showed empty boxes).
            return {**frame, "url": shown.get(frame["id"])} if frame and not frame.get("url") else frame

        def who(row) -> list[dict]:
            return element_refs.among(
                db, user_id, image_refs.stored(row.reference_photos), video_refs.stored(row.reference_videos),
                video_refs.stored(row.reference_audios), named.get(str(row.offer_id)) or named.get(str(row.id)) or ())

        def now(row) -> dict:
            photo = photos.get(row.chat_attachment_id) if row.chat_attachment_id else None
            photo_id = str(photo.id) if photo is not None else None
            live = photo is not None and photo.status == "uploaded" and photo_id not in gone \
                and row.status == "succeeded"
            asset = assets.get(row.asset_id) if row.asset_id is not None else None
            return {
                # What was made, never the offer's first choice: the dialog may have changed it (a Regenerate
                # starts these again).
                "inputs": {**(made := video_chat.inputs(row, state)),
                           "start_frame": with_url(made["start_frame"]), "end_frame": with_url(made["end_frame"]),
                           "reference_photos": [with_url(f) for f in made["reference_photos"]],
                           # Its reference clips as made: a Regenerate sends them back; a chat
                           # clip's and a chat audio's number shown.
                           "reference_videos": registry.numbered(
                               state, [r for r in row.reference_videos or [] if isinstance(r, dict)]),
                           "reference_audios": registry.numbered(state, made["reference_audios"])},
                "element_map": who(row),
                "generation": _generation(row), "chat_attachment_id": photo_id,
                "video_n": numbers.get(photo_id) if photo_id else None,
                "url": photo.public_url if live else None,
                "duration_seconds": asset.duration_seconds if asset is not None else None,
                "width": asset.width if asset is not None else None,
                "height": asset.height if asset is not None else None,
                "placed": row.placed, "place_reason": row.place_reason,
                "placed_on": (placements.get(photo_id) or []) if live else [],
                "sent_prompt": row.sent_prompt,
            }

        out: dict[str, dict] = {}
        for row in by_offer:  # the newest click wins
            out[f"{OFFER_KEY}{row.offer_id}"] = now(row)
        for row in made:
            out[f"{VIDEO_KEY}{row.id}"] = now(row)
        out[FILES_KEY] = shown
        db.commit()
        return out
    finally:
        db.close()


def _file_urls(db, user_id: UUID, rows: list, cards: Iterable[dict] = ()) -> dict[str, str]:
    """``{id: url}`` of the files the rows and the cards' clips are made from (frames, reference photos, videos and
    audio), the user's own only; a chat photo's comes from the chat's registry."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    models = {"library": MediaAsset, "post_media": PostMedia, "chat_video": ChatAttachment, "chat_audio": ChatAttachment}
    ids: dict[type, set[UUID]] = {}
    refs = [ref for row in rows for ref in (
        row.start_ref, row.end_ref, *(row.reference_photos or []), *(row.reference_videos or []),
        *(row.reference_audios or []))]
    refs += [ref for card in cards for ref in (
        card.get("continue_video"), *(card.get("reference_videos") or []), *(card.get("reference_audios") or []))]
    for ref in refs:
        if isinstance(ref, dict) and ref.get("kind") in models and (found := _uuid(ref.get("id"))) is not None:
            ids.setdefault(models[ref["kind"]], set()).add(found)
    out: dict[str, str] = {}
    for model, wanted in ids.items():
        query = db.query(model.id, model.public_url).filter(model.user_id == user_id, model.id.in_(wanted))
        if model is ChatAttachment:  # a chat's file taken off or expired plays nowhere
            query = query.filter(model.status == "uploaded")
        out.update({str(i): url for i, url in query.all()})
    return out


def _placements(db, user_id: UUID, board: dict, photos: list) -> dict[str, list[dict]]:
    """``{chat video id: [placement, …]}``: the board posts whose media holds the video now — its library
    file (the post target's own media, an "Add to post" copy: ``attach_from_library``) or a copy named by
    it (``attach.photo_key`` in the file name), by board number, with the thread part."""
    from app.models.post_media import PostMedia
    from app.models.post_segment import PostSegment
    from app.services.chat_attachments.attach import file_photo_key, photo_key
    from app.services.images.chat_turn import thread_part

    if not board or not photos:
        return {}
    by_asset = {str(p.source_asset_id): str(p.id) for p in photos if p.source_asset_id}
    by_key = {photo_key(p.id): str(p.id) for p in photos}
    rows = db.query(PostMedia.id, PostMedia.post_id, PostMedia.segment_id, PostMedia.file_name,
                    PostMedia.asset_id).filter(
        PostMedia.user_id == user_id, PostMedia.post_id.in_(list(board)),
        PostMedia.status.in_(("pending", "uploaded")), PostMedia.unplaced.is_(False),
        PostMedia.media_type == "video",
    ).all()
    segments = {r.segment_id for r in rows if r.segment_id is not None}
    positions = dict(db.query(PostSegment.id, PostSegment.position).filter(
        PostSegment.id.in_(list(segments))).all()) if segments else {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        photo = by_asset.get(str(r.asset_id)) or by_key.get(file_photo_key(r.file_name) or "")
        if photo is None or (r.segment_id is not None and r.segment_id not in positions):
            continue
        number, session_post_id, post = board[r.post_id]
        out.setdefault(photo, []).append({
            "session_post_id": session_post_id, "number": number, "media_id": str(r.id),
            "part": thread_part(post, positions.get(r.segment_id) if r.segment_id is not None else None),
        })
    return {photo: sorted(found, key=lambda p: p["number"]) for photo, found in out.items()}


def _generation(row) -> dict:
    from app.services.videos.models import expected_seconds

    return {"id": str(row.id), "status": row.status, "error_code": row.error_code,
            "price_credits": float(row.price_credits or 0), "credits_charged": float(row.credits_charged or 0),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "expected_seconds": expected_seconds(row.model, row.duration_s, row.resolution)}


def _refreshed(card, reads: dict):
    if card.video is None:
        return card
    if card.kind == "video_offer":
        found = reads.get(f"{OFFER_KEY}{card.offer_id}")
    elif card.kind == "video" and card.video.generation is not None:
        found = reads.get(f"{VIDEO_KEY}{card.video.generation.id}")
    else:
        return card
    urls = reads.get(FILES_KEY) or {}
    if found is None:
        return card.model_copy(update={"video": _with_urls(card.video, urls)})
    inputs = dict(found["inputs"])
    for side in ("start_frame", "end_frame"):
        inputs[side] = VideoCardFrame(**inputs[side]) if inputs[side] else None
    inputs["reference_videos"] = [VideoCardReference(**r) for r in inputs.get("reference_videos") or []]
    inputs["reference_photos"] = [VideoCardFrame(**r) for r in inputs.get("reference_photos") or []]
    inputs["reference_audios"] = [VideoCardAudio(**r) for r in inputs.get("reference_audios") or []]
    update = {
        **inputs,
        "generation": VideoCardGeneration(**found["generation"]),
        "chat_attachment_id": found["chat_attachment_id"] or card.video.chat_attachment_id,
        "video_n": found["video_n"] or card.video.video_n, "url": found["url"],
        "duration_seconds": found["duration_seconds"] or card.video.duration_seconds,
        "width": found["width"] or card.video.width, "height": found["height"] or card.video.height,
        "placed": found["placed"], "place_reason": found["place_reason"],
        "placed_on": [ImageCardPlacement(**p) for p in found["placed_on"]],
    }
    if found.get("element_map") is not None:
        update["element_map"] = [VideoCardElement(**e) for e in found["element_map"]]
    if found.get("sent_prompt"):
        # What the made video was sent (the user's edit too): its Edit opens on it and sends it as it is again.
        update["sent_prompt"] = found["sent_prompt"]
    return card.model_copy(update={"video": _with_urls(card.video.model_copy(update=update), urls)})


def _with_urls(video, urls: dict[str, str]):
    """The card's clips and audio with where each plays now; none for a file that is gone."""
    def shown(refs):
        return [r.model_copy(update={"url": urls.get(r.id)}) for r in refs]

    return video.model_copy(update={
        "reference_videos": shown(video.reference_videos), "reference_audios": shown(video.reference_audios),
        "continue_video": shown([video.continue_video])[0] if video.continue_video else None,
    })


#: A ``video`` card's own message while its generation is open, and once it failed (a video
#: turn's card is logged at the send, before it is made).
MAKING_LINE = "Making your video."
FAILED_LINE = "The video wasn't made."


def _line(card) -> Optional[str]:
    """A ``video`` card's own message as its generation stands (``action_cards._outside_line``'s words once
    made), a composer turn's offer card's once it was started; None for any other card."""
    video = card.video if card.kind in ("video", "video_offer") else None
    if video is None or (card.kind == "video_offer" and video.generation is None):
        return None
    status = video.generation.status if video.generation is not None else "succeeded"
    if status == "failed":
        return FAILED_LINE
    if status != "succeeded":
        return MAKING_LINE
    if video.target == "post" and video.placed_on and video.placed_on[0].number:
        return f"New video on post {video.placed_on[0].number}."
    return f"Video {video.video_n} is ready." if video.video_n else "New video."


def apply(messages: list[ChatMessage], reads: Optional[dict]) -> list[ChatMessage]:
    """Each video card as its generation stands now, a ``video`` card's own message its line anew; copies only."""
    if not reads:
        return messages
    out = []
    for message in messages:
        if message.cards and any(c.kind in ("video_offer", "video") for c in message.cards):
            cards = [_refreshed(card, reads) for card in message.cards]
            update: dict = {"cards": cards}
            if message.id and message.id.startswith((VIDEO_KEY, OFFER_KEY)) and (line := _line(cards[0])) is not None:
                update["content"] = line
            message = message.model_copy(update=update)
        out.append(message)
    return out


__all__ = ["FILES_KEY", "OFFER_KEY", "VIDEO_KEY", "apply", "read"]
