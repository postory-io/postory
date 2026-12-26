"""What ``save_video_frame`` DOES — the still of one of the user's videos at a moment (Save frame);
``POST /api/v1/videos/frame`` is the same tool, the chat agent's ``video`` action with ``frame_at`` the same service
(``services/video_frames``).

Free and at once: no quote, no confirmation. The video is a library ``asset_id``, a draft's ``media_id`` or a chat
video's id. An AI app cuts a still mostly on the way to the next clip, so by default it is temporary
(``frame_to_temporary``): its id is an image input of the generations, it is in no library and goes within a day
(kept ones piled up in the library, to be deleted one by one). ``keep``, or a
``folder``, makes it a library file: in that folder, else beside a library video, else where new files land. The REST
route keeps by default, as it always did: a script asks for the file itself.

Answers the file as ``list_media_library`` lists one (a temporary one: ``temporary`` true, ``auto_delete_at``), with
``at_seconds`` (the frame's own time), and the picture itself, small, for the model to see (an AI app cannot open our
storage: it described a room blind).
"""

from __future__ import annotations

import logging
from typing import Optional

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

logger = logging.getLogger(__name__)

MESSAGES = {
    "video_not_found": "None of this user's videos has that video_id (a library asset_id, a draft media_id or a "
                       "chat video id).",
    "frame_time_out_of_range": "That moment is past the end of the video.",
    "frame_unreadable": "Postory couldn't read a frame from this video.",
}


#: The picture an AI app sees beside the answer: its longest side and its size at most.
SHOWN_SIDE = 1024
SHOWN_BYTES = 300_000


def _shown(data: bytes) -> Optional[bytes]:
    """The frame as a small JPEG; None when it cannot be made (the frame is saved all the same)."""
    from app.mcp.draft_media_ops import _fit

    try:
        return _fit(data, SHOWN_BYTES, SHOWN_SIDE)
    except Exception:  # noqa: BLE001 - the saved file is the answer, the picture a help
        logger.warning("video frame: not shown to the caller", exc_info=True)
        return None


def _temporary_item(row, at_seconds: float) -> dict:
    """An unsent chat photo in ``asset_item``'s words."""
    from app.mcp.common import iso
    from app.services.chat_attachments.cleanup import UNSENT_MAX_AGE

    return {
        "id": str(row.id), "file_name": f"Video frame {at_seconds:.2f}s.{row.r2_key.rsplit('.', 1)[-1]}",
        "type": "image", "mime_type": row.mime_type, "size_bytes": int(row.file_size),
        "width": row.width, "height": row.height, "url": row.public_url, "created_at": iso(row.created_at),
        "temporary": True, "auto_delete_at": iso(row.created_at + UNSENT_MAX_AGE),
    }


def save(caller, video_id: str, at_seconds: float, folder: Optional[str],
         keep: bool = False) -> tuple[dict, Optional[bytes]]:
    """``(the answer, the frame as a small JPEG)``."""
    from app.database import SessionLocal
    from app.mcp.common import parse_uuid
    from app.mcp.media_library_ops import ROOT, asset_item, folders_by_id, resolve_folder
    from app.services import media_library, media_retention, video_frames

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        clip_id = parse_uuid(video_id, "video_id")
        # The folder first: a wrong name is refused before anything is made.
        target = resolve_folder(db, user.id, folder)
        place = video_frames.SAME_FOLDER if target is None else (None if target == ROOT else target.id)
        try:
            if not (keep or folder):
                row, frame = video_frames.frame_to_temporary(db, user, clip_id, at_seconds)
                info = {"asset": _temporary_item(row, frame.at_seconds), "duplicate": False,
                        "at_seconds": frame.at_seconds}
                db.rollback()  # nothing held across the resize
                return info, _shown(frame.data)
            asset, duplicate, frame = video_frames.frame_to_library(
                db, user, clip_id, at_seconds, source="api", folder_id=place)
        except video_frames.FrameRefused as exc:
            raise McpFailure(MESSAGES.get(exc.code, MESSAGES["frame_unreadable"]), code=exc.code) from exc
        used = media_library.usage_counts(db, [asset.id]).get(asset.id, 0)
        deletes = media_retention.auto_delete_dates(db, user, [asset.id]).get(asset.id)
        info = {
            "asset": asset_item(asset, used, folders_by_id(db, user.id), deletes),
            "duplicate": duplicate,
            "at_seconds": frame.at_seconds,
        }
        db.rollback()  # nothing held across the resize
        return info, _shown(frame.data)
    finally:
        db.close()
