"""Put a user's image on a background, change it or take it off.

The one path of every surface: the app, the chat, MCP, API v1. The image is found by any id the user
sees it by; it always becomes a library file first, so the result can go back to it. A framed image is
never framed again: the call starts from what it was made from (``MediaAsset.made_from``) and a setting
left out keeps its present value. The result is a new file beside the original, which is never changed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from fastapi import status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import media_library
from app.services.backdrops import presets, render
from app.services.coded_http_error import CodedHTTPException

logger = logging.getLogger(__name__)

KIND = "backdrop"
#: ``background`` that takes the background off.
NONE = "none"
DEFAULTS: dict[str, Any] = {"shape": "auto", "padding": 8, "corners": 4, "shadow": "soft"}
#: Written in the file with its recipe: raise it when the renderer draws the same recipe differently.
_VERSION = 1
#: The result's folder when none is named: the original's own.
SAME_FOLDER = object()

_REFUSALS: dict[str, tuple[int, str]] = {
    "image_not_found": (status.HTTP_404_NOT_FOUND, "Image not found."),
    "image_animated": (status.HTTP_422_UNPROCESSABLE_CONTENT, "An animated image can't go on a background."),
    "image_unreadable": (status.HTTP_422_UNPROCESSABLE_CONTENT, "Couldn't read this image."),
    "image_too_large": (status.HTTP_422_UNPROCESSABLE_CONTENT, "This image is too large to put on a background."),
    "background_required": (status.HTTP_422_UNPROCESSABLE_CONTENT, "Say which background to put the image on."),
    "background_not_found": (status.HTTP_404_NOT_FOUND, "Background not found."),
    "background_unreadable": (status.HTTP_422_UNPROCESSABLE_CONTENT, "Couldn't read this background image."),
    "background_which": (
        status.HTTP_422_UNPROCESSABLE_CONTENT, "This element has several images. Say which one is the background."),
    "background_gone": (
        status.HTTP_409_CONFLICT, "The background this image was put on was deleted. Choose another one."),
    "original_gone": (
        status.HTTP_409_CONFLICT, "The original of this image was deleted, so its background can't be changed."),
}


class BackdropRefused(Exception):
    """``code`` is one of :data:`_REFUSALS`; ``images`` the ids to choose from (``background_which``)."""

    def __init__(self, code: str, images: Optional[list[str]] = None):
        super().__init__(code)
        self.code, self.images = code, images or []

    @property
    def message(self) -> str:
        return _REFUSALS[self.code][1]


def http_refusal(exc: BackdropRefused) -> CodedHTTPException:
    return CodedHTTPException(_REFUSALS[exc.code][0], exc.message, code=exc.code,
                              fields={"images": exc.images} if exc.images else None)


@dataclass(frozen=True)
class Result:
    asset: MediaAsset
    #: The same image on the same background was already in Media: this is that file.
    duplicate: bool
    #: The library file it was made from (the result itself when the background was taken off).
    original_id: uuid.UUID
    recipe: dict = field(default_factory=dict)


def _live_image(db: Session, user_id, asset_id) -> Optional[MediaAsset]:
    return media_library._live(db, user_id).filter(
        MediaAsset.id == asset_id, MediaAsset.media_type == "image").first()


def _as_uuid(value) -> Optional[uuid.UUID]:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        return None


def _find(db: Session, user_id, image_id: uuid.UUID) -> MediaAsset | PostMedia | ChatAttachment | None:
    """The user's image by the id they see it by: a library file, an image on a post, a chat photo."""
    asset = _live_image(db, user_id, image_id)
    if asset is not None:
        return asset
    media = db.query(PostMedia).filter(
        PostMedia.id == image_id, PostMedia.user_id == user_id, PostMedia.status == "uploaded",
        PostMedia.media_type == "image",
    ).first()
    if media is not None:
        return media
    return db.query(ChatAttachment).filter(
        ChatAttachment.id == image_id, ChatAttachment.user_id == user_id, ChatAttachment.status == "uploaded",
        ChatAttachment.mime_type.startswith("image/"),
        or_(ChatAttachment.source_asset_id.is_not(None), ChatAttachment.expires_at.is_(None),
            ChatAttachment.expires_at > datetime.now(timezone.utc)),
    ).first()


def _its_file(db: Session, user_id, found) -> Optional[MediaAsset]:
    """The library file ``found`` is or shows, when it has one; nothing is written."""
    if found is None or isinstance(found, MediaAsset):
        return found
    linked = found.asset_id if isinstance(found, PostMedia) else found.source_asset_id
    asset = _live_image(db, user_id, linked) if linked else None
    return asset or media_library.asset_for_storage_key(db, user_id, found.r2_key)


def library_image(db: Session, user, image_id) -> Optional[MediaAsset]:
    """The user's image as a library file, made one now when it was not (kept no longer than what
    needs it). Commits then."""
    found = _find(db, user.id, image_id)
    asset = _its_file(db, user.id, found)
    if asset is not None or found is None:
        return asset
    if isinstance(found, PostMedia):
        asset, _ = media_library.link_post_file(db, user, found, explicit=False)
    else:
        from app.services.chat_attachments.library import link_chat_file

        asset, _ = link_chat_file(db, user, found, explicit=False)
    db.commit()
    return asset


def recipe_of(asset: Optional[MediaAsset]) -> Optional[dict]:
    """What a framed image was made from; None for any other file."""
    made = asset.made_from if asset is not None else None
    return made if isinstance(made, dict) and made.get("kind") == KIND else None


def _background(db: Session, user, value: str) -> tuple[dict, Optional[MediaAsset]]:
    """``(what the recipe keeps, the library file)``; a ready-made one has no file."""
    from app.services import elements

    value = value.strip()
    if value.startswith(presets.PREFIX):
        name = value.removeprefix(presets.PREFIX)
        if name not in presets.NAMES:
            raise BackdropRefused("background_not_found")
        return {"preset": name}, None
    element = elements.get_element(db, user.id, value)
    if element is not None:
        images = elements.live_images(db, user.id, element.asset_ids)
        ids = [i for i in element.asset_ids if i in images]
        if not ids:
            raise BackdropRefused("background_not_found")
        if len(ids) > 1:
            raise BackdropRefused("background_which", ids)
        return {"asset": ids[0]}, images[ids[0]]
    image_id = _as_uuid(value)
    asset = library_image(db, user, image_id) if image_id else None
    if asset is None:
        raise BackdropRefused("background_not_found")
    return {"asset": str(asset.id)}, asset


def _digest(recipe: Mapping[str, Any]) -> str:
    raw = json.dumps(recipe, sort_keys=True, separators=(",", ":"))
    return f"postory:{KIND}:{_VERSION}:{hashlib.sha256(raw.encode()).hexdigest()}"


def _file_name(original: str) -> str:
    stem = original.rsplit(".", 1)[0][:200].strip() or "image"
    return f"{stem} on background.jpg"


def put_on_background(
    db: Session, user, image_id, wanted: Mapping[str, Any], *, source: media_library.Source = "upload",
    folder_id=SAME_FOLDER,
) -> Result:
    """The user's image ``image_id`` on ``wanted["background"]``, saved in Media; ``wanted`` holds
    ``schemas.backdrop.BackdropSettings``' fields, None or absent for one left out. Raises
    :class:`BackdropRefused` and the library's own refusals (``media_library_full``, the upload
    quota). Commits."""
    from app.services import media_library_uploads, r2_storage

    asset = library_image(db, user, _as_uuid(image_id))
    if asset is None:
        raise BackdropRefused("image_not_found")
    present = recipe_of(asset) or {}
    original = asset
    if present:
        original = _live_image(db, user.id, _as_uuid(present["original"]))
        if original is None:
            raise BackdropRefused("original_gone")
    named = wanted.get("background")
    if named is not None and named.strip().lower() == NONE:
        original.last_used_at = datetime.now(timezone.utc)
        db.commit()
        return Result(original, True, original.id)
    if named is not None:
        background, back_file = _background(db, user, named)
    elif not present:
        raise BackdropRefused("background_required")
    else:
        background = dict(present["background"])
        back_file = _live_image(db, user.id, _as_uuid(background["asset"])) if "asset" in background else None
        if "asset" in background and back_file is None:
            raise BackdropRefused("background_gone")
    recipe = {
        "kind": KIND, "original": str(original.id), "background": background,
        **{name: wanted[name] if wanted.get(name) is not None else present.get(name, default)
           for name, default in DEFAULTS.items()},
    }
    original_id = original.id
    same = media_library._live(db, user.id).filter(MediaAsset.made_from == recipe).first()
    if same is not None:
        same.keep_in_library, same.last_used_at = True, datetime.now(timezone.utc)
        db.commit()
        return Result(same, True, original_id, recipe)

    photo_key, photo_size, name, alt = original.r2_key, original.file_size, original.file_name, original.alt_text
    folder = original.folder_id if folder_id is SAME_FOLDER else folder_id
    back_at = (back_file.r2_key, back_file.file_size) if back_file is not None else None
    db.rollback()  # nothing held across storage and the drawing
    try:
        photo = r2_storage.read_range(photo_key, 0, photo_size)
    except Exception as exc:  # noqa: BLE001 - storage failure: the image cannot be read now
        logger.warning("backdrop: could not read %s", photo_key, exc_info=True)
        raise BackdropRefused("image_unreadable") from exc
    try:
        behind = r2_storage.read_range(back_at[0], 0, back_at[1]) if back_at else presets.read(background["preset"])
    except Exception as exc:  # noqa: BLE001 - as above, for the background
        logger.warning("backdrop: could not read the background %s", background, exc_info=True)
        raise BackdropRefused("background_unreadable") from exc
    try:
        drawn = render.render(photo, behind, shape=recipe["shape"], padding=recipe["padding"],
                              corners=recipe["corners"], shadow=recipe["shadow"], comment=_digest(recipe))
    except render.BackgroundRefused as exc:
        raise BackdropRefused("background_unreadable") from exc
    except render.RenderRefused as exc:
        raise BackdropRefused(exc.code) from exc
    saved, duplicate = media_library_uploads.save_file(
        db, user, drawn.data, file_name=_file_name(name), mime_type=drawn.mime_type, source=source,
        folder_id=folder, made_from=recipe, alt_text=alt,
    )
    return Result(saved, duplicate, original_id, recipe)


def _image(asset: MediaAsset) -> dict:
    return {"id": asset.id, "url": asset.public_url, "width": asset.width, "height": asset.height}


def recipe_response(db: Session, user_id, asset: Optional[MediaAsset]) -> Optional[dict]:
    """``schemas.backdrop.BackdropRecipe`` of a framed image, None for any other."""
    recipe = recipe_of(asset)
    if recipe is None:
        return None
    background = recipe["background"]
    if preset := background.get("preset"):
        where = {"preset": preset, "background_url": presets.path(preset)}
    else:
        file = _live_image(db, user_id, _as_uuid(background["asset"]))
        where = {"background_id": background["asset"], "background_url": file.public_url if file else None}
    return {**where, **{name: recipe[name] for name in DEFAULTS}}


def describe(db: Session, user, image_id) -> dict:
    """``schemas.backdrop.BackdropState``: what the window opens with. Writes nothing."""
    found = _find(db, user.id, _as_uuid(image_id))
    if found is None:
        raise BackdropRefused("image_not_found")
    asset = _its_file(db, user.id, found)
    recipe = recipe_of(asset)
    if recipe is None:
        return {"original": _image(asset or found), "backdrop": None}
    original = _live_image(db, user.id, _as_uuid(recipe["original"]))
    return {"original": _image(original) if original else None,
            "backdrop": recipe_response(db, user.id, asset)}


__all__ = ["DEFAULTS", "NONE", "SAME_FOLDER", "BackdropRefused", "Result", "describe", "http_refusal", "library_image", "put_on_background", "recipe_of", "recipe_response"]
