"""An image action that does not say what becomes of the image its post already holds.

"Replace the image on this post with a blue circle" came as a new picture for the post, with no ``redo_of`` and no
``replace``, so a paid draw went beside the image it was to replace. Whether the new one takes an image's place or
stands beside it is the user's word, read by the model: an action whose targets hold an image says it in a field, or
``apply_actions`` refuses it before any draw (``post_holds_image``), naming the images. Not one kept in the chat, nor
a version the request itself decides (a card's Edit, Edit with AI, an edited Regenerate); a post made in this batch
and one with no image (a video is none) say nothing.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from app.agents.graph.agent_v2.actions import ImageAction
from app.agents.graph.agent_v2.refs import board_post
from app.agents.graph.agent_v2.validate import error, ref_kind, resolve_board_ref

logger = logging.getLogger(__name__)


def says_nothing(state: Any, action: ImageAction) -> bool:
    """Whether ``action`` puts an image on posts with no word of the ones they hold."""
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults, edit_photo

    if not action.targets or action.redo_of or action.replace or action.add or action.chat_only:
        return False
    chosen = chosen_defaults(state)
    return not (chosen.get("replace") or chosen.get("version_of") or edit_photo(state))


def _post(state: Any, ref: str) -> Optional[dict]:
    """The post a target names, as ``post_media.read`` takes one: a board post, or a calendar post not on the board."""
    if ref_kind(ref) == "made":
        return None
    if ref_kind(ref) == "cal":
        draft = str(ref).strip()[len("cal:"):]
        found = board_post(state, draft)
        if found is None:
            return {"id": f"cal:{draft}", "saved_draft_id": draft}
    else:
        found = resolve_board_ref(state, ref)[0]
    return next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == found), None)


async def held_image_errors(state: Any, actions: list) -> list[dict]:
    """``post_holds_image`` for each image action of the batch that names no fate of an image its posts hold."""
    from app.agents.graph.pipeline import post_media
    from app.agents.graph.pipeline.photo_notes import live_entries

    silent = {n: a for n, a in enumerate(actions, 1) if isinstance(a, ImageAction) and says_nothing(state, a)}
    asked = {ref: post for a in silent.values() for ref in a.targets if (post := _post(state, ref)) is not None}
    if not asked or not state.get("_user_id"):
        return []
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    snapshot["posts"] = list({str(p["id"]): p for p in asked.values()}.values())
    try:
        media = await asyncio.to_thread(post_media.read, str(state["_user_id"]), snapshot)
    except Exception:
        logger.error("[GRAPH:v2] post media not read", exc_info=True, extra={"failure_kind": "post_media_read"})
        return []
    numbers = {str(e["id"]): e["n"] for e in live_entries(state)}
    out = []
    for n, action in silent.items():
        posts = []
        for ref in action.targets:
            items = media.get(str(asked[ref]["id"])) or [] if ref in asked else []
            images = [_image(items, m, numbers) for m in items
                      if m["type"] not in ("video", "audio") and action.part in (0, m["part"])]
            if images:
                posts.append({"post": ref, "images": images})
        if posts:
            out.append(error(n, "redo_of", "post_holds_image", posts=posts))
    return out


def _image(items: list[dict], item: dict, numbers: dict[str, int]) -> dict:
    """An image as an action names it: its chat photo (``redo_of``), else its place in its part (``replace``)."""
    from app.agents.graph.pipeline import post_media

    part = {"part": item["part"]} if item["part"] > 1 else {}
    photo = next((numbers[i] for i in item["chat_ids"] if i in numbers), None)
    return {"redo_of": photo, **part} if photo else {
        "replace": post_media.on_part(items, item["part"]).index(item) + 1, **part}


__all__ = ["held_image_errors", "says_nothing"]
