"""What made an AI file in the library, in full ("the prompt it was made
from, and the assets attached to it, shown too — and Edit puts them back").

:func:`ai_detail` reads the generation that made one library file — ``image_generations.asset_id``
first, then ``video_generations.asset_id``, as ``media_library_list.ai_of`` does for the gallery — and
answers the preview's AI facts: the model (and, for a retired one, the model that stands in for it now,
``current_model_id``), the user's words and the prompt the model got, the settings, and its inputs —
an image's input photos, a video's start and end photos, its reference clips, reference photos (a logo it
shows, ``reference_photo``) and reference audio (the sound it follows, ``reference_audio``) — each resolved to the
caller's file (:func:`resolve`): its URL while it lives, ``available`` False once it is deleted or
expired (the preview shows it as gone; an Edit leaves it out). Only the caller's own rows are read.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia


def _alive(expires_at: Optional[datetime], now: datetime) -> bool:
    return expires_at is None or expires_at > now


def _uuid(value: Any) -> Optional[UUID]:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (TypeError, ValueError):
        return None


def resolve(db: Session, user_id: UUID, ref: Any, role: str) -> Optional[dict]:
    """One stored input ``{"kind", "id", …}`` as the preview shows it: ``{role, kind, id, media_type, url,
    seconds, asset_id, available}`` — ``asset_id`` its library file (a library input itself, a post's or a
    chat's copy of one), ``url`` None and ``available`` False once it is no longer the caller's live file.
    None for a malformed ref."""
    if not isinstance(ref, dict):
        return None
    kind, ref_id = ref.get("kind"), _uuid(ref.get("id"))
    if kind not in ("chat_photo", "chat_video", "chat_audio", "post_media", "library") or ref_id is None:
        return None
    now = datetime.now(timezone.utc)
    out = {"role": role, "kind": kind, "id": ref_id,
           "media_type": {"reference": "video", "reference_audio": "audio"}.get(role, "image"),
           "url": None, "seconds": ref.get("seconds"), "asset_id": None, "available": False}
    if kind == "library":
        from app.services.media_library import _live

        asset = _live(db, user_id).filter(MediaAsset.id == ref_id).first()
        if asset is not None:
            out.update(url=asset.public_url, media_type=asset.media_type, asset_id=asset.id, available=True,
                       seconds=asset.duration_seconds if asset.media_type in ("video", "audio") else None,
                       name=asset.file_name if asset.media_type == "audio" else None)
        return out
    if kind == "post_media":
        media = db.query(PostMedia).filter(PostMedia.id == ref_id, PostMedia.user_id == user_id).first()
        if media is not None and media.status == "uploaded" and _alive(media.expires_at, now):
            out.update(url=media.public_url, media_type=media.media_type, asset_id=media.asset_id, available=True,
                       seconds=media.duration_seconds if media.media_type in ("video", "audio") else None,
                       name=media.file_name if media.media_type == "audio" else None)
        return out
    photo = db.query(ChatAttachment).filter(ChatAttachment.id == ref_id, ChatAttachment.user_id == user_id).first()
    if photo is not None and photo.status == "uploaded" and _alive(photo.expires_at, now):
        mime = photo.mime_type or ""
        media_type = "video" if mime.startswith("video/") else "audio" if mime.startswith("audio/") else "image"
        seconds, name = out["seconds"], None
        if media_type != "image" and photo.source_asset_id is not None:
            # A chat's video or audio links its library file: its length and name are there.
            asset = db.get(MediaAsset, photo.source_asset_id)
            seconds = asset.duration_seconds if asset is not None else seconds
            name = asset.file_name if asset is not None and media_type == "audio" else None
        out.update(url=photo.public_url, media_type=media_type, asset_id=photo.source_asset_id,
                   available=True, seconds=seconds if media_type != "image" else None,
                   **({"name": name} if media_type == "audio" else {}))
    return out


def _inputs(db: Session, user_id: UUID, pairs: list[tuple[Any, str]]) -> list[dict]:
    return [found for ref, role in pairs if (found := resolve(db, user_id, ref, role)) is not None]


def ai_detail(db: Session, user_id: UUID, asset_id: UUID) -> Optional[dict]:
    """The generation that made the caller's library file ``asset_id``, in full; None for a file no
    generation of theirs made."""
    return ai_details(db, user_id, [asset_id]).get(asset_id)


def ai_details(db: Session, user_id: UUID, asset_ids: list[UUID]) -> dict[UUID, dict]:
    """:func:`ai_detail` of each file of a page that has one: one query per kind of generation, however many files."""
    from app.models.video_generation import VideoGeneration

    out: dict[UUID, dict] = {}
    left = list(asset_ids)
    for model, detail in ((ImageGeneration, _image_detail), (VideoGeneration, _video_detail)):
        if not left:
            break
        rows = db.query(model).filter(model.asset_id.in_(left), model.user_id == user_id).distinct(
            model.asset_id).order_by(model.asset_id, model.created_at, model.id).all()
        for row in rows:
            if (found := detail(db, user_id, row)) is not None:
                out[row.asset_id] = found
        left = [asset_id for asset_id in left if asset_id not in out]
    return out


def _image_detail(db: Session, user_id: UUID, image: ImageGeneration) -> dict:
    from app.services.images.models import get_model, model_label

    model = get_model(image.model)
    return {
        "kind": "image", "generation_id": image.id,
        "model_id": image.model, "model_name": model_label(image.model),
        "current_model_id": model.id if model is not None else None,
        "prompt": image.prompt, "sent_prompt": image.sent_prompt, "created_at": image.created_at,
        "aspect": image.aspect, "resolution": image.resolution,
        "inputs": _inputs(db, user_id, [(ref, "example" if ref.get("role") == "example" else "photo")
                                        for ref in image.references or [] if isinstance(ref, dict)]),
    }


def _video_detail(db: Session, user_id: UUID, video) -> Optional[dict]:
    from app.services.videos.models import EDIT_MODEL, changer_of, get_model as video_model, model_label, retired, upscaler_of

    # An edit of the user's clips or a clip recreated in 1080p (``videos.upscale``): no prompt made the clip itself,
    # none makes it again.
    if video.model == EDIT_MODEL or upscaler_of(video.model) is not None:
        return None
    if changer_of(video.model) is not None:
        # Changed (``videos.change``): the words and the changer said, made from its clip and photos; no model makes it
        # again from these (``current_model_id`` None, the app offers no Edit, :func:`for_agents` leaves it out).
        return {
            "kind": "video", "generation_id": video.id,
            "model_id": video.model, "model_name": model_label(video.model) or video.model, "current_model_id": None,
            "prompt": video.prompt, "sent_prompt": video.sent_prompt, "created_at": video.created_at,
            "aspect": video.aspect, "duration_s": video.duration_s, "resolution": video.resolution, "sound": video.sound,
            "skills": [],
            "inputs": _inputs(db, user_id, [*[(ref, "reference") for ref in video.reference_videos or []],
                                            *[(ref, "reference_photo") for ref in video.reference_photos or []]]),
        }
    current = video_model(video.model)
    if current is None and (gone := retired(video.model)):
        current = video_model(gone[1])  # a retired model's clip is edited on the one that stands in for it
    return {
        "kind": "video", "generation_id": video.id,
        "model_id": video.model, "model_name": model_label(video.model) or video.model,
        "current_model_id": current.id if current is not None else None,
        "prompt": video.prompt, "sent_prompt": video.sent_prompt, "created_at": video.created_at,
        "aspect": video.aspect, "duration_s": video.duration_s,
        "resolution": video.resolution, "sound": video.sound,
        # The skills the user picked (a chip, a typed /slug); the chat router's own (``auto``) are its to pick again.
        "skills": [str(s["slug"]) for s in video.skills or []
                   if isinstance(s, dict) and s.get("slug") and not s.get("auto")],
        "inputs": _inputs(db, user_id, [(video.start_ref, "start"), (video.end_ref, "end"),
                                        *[(ref, "reference") for ref in video.reference_videos or []],
                                        *[(ref, "reference_photo") for ref in video.reference_photos or []],
                                        *[(ref, "reference_audio") for ref in video.reference_audios or []]]),
    }


def for_agents(detail: Optional[dict]) -> Optional[dict]:
    """:func:`ai_detail` as an AI app or the public API reads a library file (MCP ``list_media_library``,
    ``GET /api/v1/media-library``): what to make it again with — ``model`` the one it is made
    with now (a retired one's stand-in), the user's words (``prompt``), the settings, the skills they picked,
    and each input with its library ``asset_id`` (what a generate call takes), ``available`` false once it
    is gone. Empty values are left out."""
    from app.services.videos.models import changer_of

    if detail is None or changer_of(detail["model_id"]) is not None:
        return None
    out: dict = {
        "kind": detail["kind"], "model": detail.get("current_model_id") or detail["model_id"],
        "model_name": detail.get("model_name"), "prompt": detail.get("prompt") or None,
        "sent_prompt": detail.get("sent_prompt") if detail.get("sent_prompt") != detail.get("prompt") else None,
    }
    for key in ("aspect", "duration_s", "resolution", "sound", "skills"):
        out[key] = detail.get(key)
    out["inputs"] = [
        {k: (str(v) if isinstance(v, UUID) else v) for k, v in {
            "role": i["role"], "kind": i["kind"], "id": i["id"], "type": i["media_type"],
            "asset_id": i["asset_id"] if i["available"] else None, "seconds": i["seconds"],
            "available": i["available"],
        }.items() if v is not None}
        for i in detail.get("inputs") or []
    ]
    return {k: v for k, v in out.items() if v not in (None, [], "")}
