"""What ``put_image_on_background`` DOES — one of the user's images on a background with margins, round corners and a
shadow, saved in their media library; ``POST /api/v1/images/background`` is the same tool, the app's
window and the chat's ``backdrop`` action the same service (``services/backdrops``).

Free and at once, drawn by code. The image is a library ``asset_id``, a draft's ``media_id`` or a chat photo's id; one
already on a background is changed from its original. ``replace`` puts the result in that attachment's own place on the
draft: drafts only, as every media tool here, so an AI app never changes what a scheduled post will send. Answers the
library file, the settings it was made with, and the picture itself, small, for the model to see.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from app.mcp.errors import McpFailure
from app.mcp.frame_ops import _shown
from app.mcp.gates import require_writer

logger = logging.getLogger(__name__)

HINTS = {
    "image_not_found": "image_id is a library asset_id (list_media_library), a draft's media_id (get_draft) or a chat "
                       "photo's id.",
    "background_required": "background: an Element's slug (list_elements; the brand ones are category brand), a library "
                           "image's id (list_media_library) or a ready-made preset:<name>.",
    "background_which": "Call again with background set to one of `images`, the one that is the background.",
}


def _on_draft(db, user, image_id):
    """``(the attachment, its draft)``, locked, or a refusal: ``replace`` works on a draft's image alone."""
    from app.mcp.drafts_ops import require_editable
    from app.models.post_media import PostMedia
    from app.services import posts as posts_service

    media = db.query(PostMedia).filter(
        PostMedia.id == image_id, PostMedia.user_id == user.id, PostMedia.status == "uploaded",
        PostMedia.media_type == "image",
    ).first()
    if media is None:
        raise McpFailure(
            "With replace, image_id must be an image on a draft of this user.", code="media_not_found",
            hint="get_draft lists the draft's files: parts[n].media[].id.", hint_id="draft_media_ids",
        )
    post, _ = posts_service.get_post(db, user, media.post_id, for_update=True)
    require_editable(post)
    posts_service.refuse_if_mid_publish(db, [post.id], user.id)
    return media, post


def _settings(recipe: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """The recipe in the tool's own words: each value can be sent back as it is."""
    from app.services.backdrops import presets, service

    if not recipe:
        return None
    behind = recipe["background"]
    return {"background": f"{presets.PREFIX}{behind['preset']}" if "preset" in behind else behind["asset"],
            **{name: recipe[name] for name in service.DEFAULTS}}


def put(caller, image_id: str, wanted: Mapping[str, Any], *, replace: bool,
        folder: Optional[str]) -> tuple[dict, Optional[bytes]]:
    """``(the answer, the picture as a small JPEG)``."""
    from app.database import SessionLocal
    from app.mcp.common import parse_uuid
    from app.mcp.links import draft_url
    from app.mcp.media_library_ops import ROOT, asset_item, folders_by_id, resolve_folder
    from app.services import media_library, media_retention, r2_storage
    from app.services.backdrops import service
    from app.services.posts.media_swap import MEDIA_SWAP_GONE, swap_media

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        found = parse_uuid(image_id, "image_id")
        # The folder and the draft first: a wrong one is refused before anything is drawn.
        target = resolve_folder(db, user.id, folder)
        place = service.SAME_FOLDER if target is None else (None if target == ROOT else target.id)
        shown_now = None
        if replace:
            shown_now = _on_draft(db, user, found)[0].r2_key
            db.rollback()  # the lock is not held across the drawing
        try:
            made = service.put_on_background(db, user, found, wanted, source="api", folder_id=place)
        except service.BackdropRefused as exc:
            raise McpFailure(
                exc.message, code=exc.code, hint=HINTS.get(exc.code),
                hint_id=f"backdrop.{exc.code}" if exc.code in HINTS else None, images=exc.images or None,
            ) from exc
        asset = made.asset
        draft = None
        if replace:
            media, post = _on_draft(db, user, found)
            if media.r2_key != shown_now:  # another picture took its place while this one was drawn
                raise McpFailure("This image was changed in the meantime. Read the draft and try again.",
                                 code=MEDIA_SWAP_GONE)
            swap_media(db, user, post.id, media.id, asset.id)
            draft = {"post_id": str(post.id), "media_id": str(media.id), "url": draft_url(post.id)}
            db.commit()
        used = media_library.usage_counts(db, [asset.id]).get(asset.id, 0)
        deletes = media_retention.auto_delete_dates(db, user, [asset.id]).get(asset.id)
        info = {
            "asset": asset_item(asset, used, folders_by_id(db, user.id), deletes),
            "duplicate": made.duplicate,
            "original_id": str(made.original_id),
            "backdrop": _settings(made.recipe),
        }
        if draft:
            info["draft"] = draft
        key, size = asset.r2_key, asset.file_size
    finally:
        db.close()
    try:
        return info, _shown(r2_storage.read_range(key, 0, size))
    except Exception:  # noqa: BLE001 - the saved file is the answer, the picture a help
        logger.warning("backdrop: not shown to the caller", exc_info=True)
        return info, None
