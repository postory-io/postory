"""An AI video in a chat: its number, its card and its message.

A finished video of a chat — a chat target's (``store.in_chat``: an offer card's click, the
dialog opened from the chat) or a board post's (``store.link_post_chat``) — is a sent chat
attachment pointing at its library file. ``images.chat_turn.late`` adopts it into the chat's one
numbering ("Video N", the registry's next ``n``, as a photo the user sent or an image drawn) with a
message of its own (:func:`outside_entry`: a ``video`` card) — none for one an offer card in the chat
made (:func:`offered_ids`): that card shows it — written with the chat's next send, an
edit of a photo, its removal or its "Add to post", shown before then by the session's reads
(``chat_turn.shown``). So the video exists for the agent ("video 2"), for Add to post and for
removal, not only for its card. Its registry entry carries ``ai_video`` and its ``prompt`` (the
agent's note of it, ``photo_notes``) and ``video_generation_id``.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services.chat_attachments import registry

#: A registry entry's mark: an AI video made in or for this chat.
AI_VIDEO = "ai_video"
#: A ``video`` card's message id in the cards log.
MESSAGE_PREFIX = "video:"


def finished(db: Session, user_id, session_id: str) -> list[tuple[VideoGeneration, ChatAttachment]]:
    """This chat's made videos whose attachment is still there, oldest first."""
    return (
        db.query(VideoGeneration, ChatAttachment)
        .join(ChatAttachment, ChatAttachment.id == VideoGeneration.chat_attachment_id)
        .filter(
            VideoGeneration.user_id == user_id, ChatAttachment.session_id == session_id,
            VideoGeneration.status == "succeeded", ChatAttachment.status == "uploaded",
        )
        .order_by(VideoGeneration.finished_at)
        .all()
    )


def entry(state: Any, photo: ChatAttachment, row: VideoGeneration) -> dict:
    """The video's registry entry, numbered next in the chat's one numbering."""
    entries = registry.registry(state)
    n = max((int(e.get("n") or 0) for e in entries), default=0) + 1
    return {
        "n": n, "id": str(photo.id), "url": photo.public_url, "w": photo.width, "h": photo.height,
        "mime": photo.mime_type, "r2_key": photo.r2_key,
        "expires_at": photo.expires_at.isoformat() if photo.expires_at else None,
        "source_asset_id": str(photo.source_asset_id) if photo.source_asset_id else None,
        **({"seconds": row.duration_s} if row.duration_s else {}),
        AI_VIDEO: True, "prompt": row.prompt or row.sent_prompt or "", "video_generation_id": str(row.id),
    }


def logged_ids(log: Any) -> set[str]:
    """The generations whose ``video`` card is in the cards log already."""
    ids: set[str] = set()
    for item in (log or []):
        for card in (item.get("cards") or []) if isinstance(item, dict) else []:
            if not isinstance(card, dict) or card.get("kind") != "video":
                continue
            gen = (card.get("video") or {}).get("generation") or {}
            if gen.get("id"):
                ids.add(str(gen["id"]))
    return ids


def offered_ids(log: Any) -> set[str]:
    """The ``offer_id`` of each ``video_offer`` card in the cards log: a video made by one shows on that card."""
    return {
        str(card["offer_id"])
        for item in (log or []) if isinstance(item, dict)
        for card in item.get("cards") or []
        if isinstance(card, dict) and card.get("kind") == "video_offer" and card.get("offer_id")
    }


def frame(state: Any, ref: Optional[dict]) -> Optional[dict]:
    """A stored ``{kind, id}`` frame as a card's, with its chat number when it is a photo of this chat."""
    if not isinstance(ref, dict) or not ref.get("id"):
        return None
    known = registry.by_id(state).get(str(ref["id"])) if ref.get("kind") == "chat_photo" else None
    return {"kind": ref.get("kind"), "id": str(ref["id"]), "n": (known or {}).get("n"), "url": (known or {}).get("url")}


def generation(row: VideoGeneration) -> dict:
    return {"id": str(row.id), "status": row.status, "error_code": row.error_code,
            "price_credits": float(row.price_credits or 0), "credits_charged": float(row.credits_charged or 0)}


def inputs(row: VideoGeneration, state: Any) -> dict:
    """What made the clip: a Regenerate starts the same again."""
    return {
        "prompt": row.prompt or "", "model": row.model, "aspect": row.aspect,
        "duration_s": row.duration_s, "resolution": row.resolution, "sound": bool(row.sound),
        "start_frame": frame(state, row.start_ref), "end_frame": frame(state, row.end_ref),
        "reference_photos": [f for f in (frame(state, r) for r in row.reference_photos or []) if f is not None],
        "reference_audios": [r for r in row.reference_audios or [] if isinstance(r, dict)],
        "target": "post" if row.target == "post" else "chat",
        "post_id": str(row.post_id) if row.post_id else None, "price_credits": int(row.price_credits or 0),
    }


def card(db: Session, row: VideoGeneration, state: Any, photo: Optional[ChatAttachment] = None,
         n: Optional[int] = None) -> dict:
    """The ``video`` card of this generation as it stands (``ActionCard`` fields)."""
    asset = db.get(MediaAsset, row.asset_id) if row.asset_id is not None else None
    live = photo is not None and photo.status == "uploaded" and row.status == "succeeded"
    return {
        "kind": "video", "offer_id": str(row.offer_id) if row.offer_id else None,
        "video": {
            **inputs(row, state), "generation": generation(row),
            "chat_attachment_id": str(photo.id) if photo is not None else None, "video_n": n,
            "url": photo.public_url if live else None, "poster_url": None,
            "duration_seconds": asset.duration_seconds if asset is not None else None,
            "width": (asset.width if asset is not None else None) or (photo.width if photo is not None else None),
            "height": (asset.height if asset is not None else None) or (photo.height if photo is not None else None),
            "placed": row.placed, "place_reason": row.place_reason, "placed_on": [],
        },
    }


def take_entry(db: Session, row: VideoGeneration, state: dict, ts: float) -> dict:
    """The chat's message for a new take started from a made video's Edit: a checked ``video_offer`` card of this row
    (its ``offer_id`` the row's) at the chat's end — "making" with its progress, then the video in its place, or why it
    was not made, with the same Generate and Edit."""
    from app.services.sessions.image_offers import board_posts
    from app.services.sessions.video_offers import OFFER_KEY
    from app.services.videos import element_refs
    from app.services.images import references as image_refs
    from app.services.videos import references as video_refs

    photos, clips = image_refs.stored(row.reference_photos), video_refs.stored(row.reference_videos)
    audios = video_refs.stored(row.reference_audios)
    session_post_id = (board_posts(state).get(row.post_id) or (None, None, None))[1] if row.post_id else None
    item = {
        "kind": "video_offer", "offer_id": str(row.offer_id), "session_post_id": session_post_id,
        "video": {
            **inputs(row, state), "session_post_id": session_post_id,
            "reference_videos": registry.numbered(state, [r for r in row.reference_videos or [] if isinstance(r, dict)]),
            "continue_video": next(iter(registry.numbered(state, [row.continue_ref] if row.continue_ref else [])), None),
            "element_map": element_refs.among(db, row.user_id, photos, clips, audios),
            "replace_media_id": str(row.replace_media_id) if row.replace_media_id else None,
            "confirm": True, "sent_prompt": row.sent_prompt or row.prompt,
            "skill_ids": [str(s["id"]) for s in row.skills or [] if isinstance(s, dict) and s.get("id")],
            "generation": generation(row),
        },
    }
    return {"ts": ts, "cards": [item], "outside": True, "id": f"{OFFER_KEY}{row.offer_id}"}


def outside_entry(db: Session, row: VideoGeneration, photo: ChatAttachment, state: dict, entry_: dict) -> dict:
    """The cards-log entry of a finished video: a message of its own (``outside``, ``id``)."""
    after = {**state, registry.REGISTRY_KEY: [*registry.registry(state), entry_]}
    result = card(db, row, after, photo, entry_["n"])
    if row.target == "post" and row.post_id is not None:
        from app.services.sessions.image_offers import board_posts

        number, session_post_id, _post = board_posts(state).get(row.post_id) or (None, None, None)
        result["video"]["session_post_id"] = session_post_id
        if row.placed and row.media_id is not None and session_post_id is not None:
            result["video"]["placed_on"] = [{"session_post_id": session_post_id, "number": number,
                                             "media_id": str(row.media_id)}]
    return {"ts": (row.finished_at or row.created_at).timestamp(), "cards": [result], "outside": True,
            "id": f"{MESSAGE_PREFIX}{row.id}"}


__all__ = ["AI_VIDEO", "MESSAGE_PREFIX", "card", "entry", "finished", "frame", "generation", "inputs",
           "logged_ids", "offered_ids", "outside_entry", "take_entry"]
