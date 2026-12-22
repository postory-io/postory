"""A library video named by its file id where a ``video`` action takes a Video N.

"Continue my clip beach.mp4": ``get_my_settings`` part "media" gives the file's id, and the action names it in
``continue_video`` (or ``from_video``, ``reference_videos``, a part of ``edit_parts``). Before the batch is read,
:func:`numbered` puts the file into the chat as one the user attached, its next Video N, and writes that number in the
id's place: every check, card and run after it knows only the chat's numbers.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable, Iterator, Optional

logger = logging.getLogger(__name__)

CODE = "no_such_library_video"
HINT = ('A Video N of this chat ("2"), or the file_id of one of their library videos (get_my_settings part "media", '
        "search: its name).")


def _file_id(value: Any) -> Optional[str]:
    """The library id in a video field, or None for a chat number."""
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        return None


def _mapped(action: dict, put: Callable[[str, Any], Any]) -> dict:
    """The raw video action with each of its video fields' values passed through ``put(field, value)``."""
    out = dict(action)
    for field in ("continue_video", "from_video"):
        if field in out:
            out[field] = put(field, out[field])
    if isinstance(out.get("reference_videos"), list):
        out["reference_videos"] = [put("reference_videos", v) for v in out["reference_videos"]]
    if isinstance(out.get("edit_parts"), list):
        out["edit_parts"] = [{**p, "video": put("edit_parts", p.get("video"))} if isinstance(p, dict) else p
                             for p in out["edit_parts"]]
    return out


def _named(actions: list) -> Iterator[tuple[int, str, str]]:
    """``(action, field, library id)`` of every library video the batch names."""
    for n, action in enumerate(actions, 1):
        if isinstance(action, dict) and action.get("kind") == "video":
            found: list[tuple[int, str, str]] = []

            def note(field: str, value: Any) -> Any:
                if asset := _file_id(value):
                    found.append((n, field, asset))
                return value

            _mapped(action, note)
            yield from found


async def numbered(state: Any, actions: Any) -> tuple[Any, list[dict]]:
    """``(the raw actions with every library video as its Video N, the refusals)``: an id that is no video in the
    user's library is refused by its field."""
    from app.services.chat_attachments import library_audio

    named = list(_named(actions)) if isinstance(actions, list) else []
    if not named:
        return actions, []
    numbers = await library_audio.number_videos(state, state.get("_user_id"), str(state.get("_session_id") or ""),
                                                [asset for _n, _field, asset in named])
    errors = [{"action": n, "field": field, "code": CODE, "hint": HINT, "video": asset}
              for n, field, asset in named if asset not in numbers]
    if errors:
        return actions, errors
    logger.info("[TOOL:apply_actions] %d library video(s) in the chat by number", len(numbers))
    return [_mapped(a, lambda _field, v: numbers.get(_file_id(v) or "", v))
            if isinstance(a, dict) and a.get("kind") == "video" else a for a in actions], []


__all__ = ["CODE", "numbered"]
