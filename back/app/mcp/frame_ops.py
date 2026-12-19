"""What ``save_video_frame`` DOES — the still of one of the user's videos at a moment, into their media library
(Save frame); ``POST /api/v1/videos/frame`` is the same tool, the chat agent's ``video`` action with
``frame_at`` the same service (``services/video_frames``).

Free and at once: no quote, no confirmation. The video is a library ``asset_id``, a draft's ``media_id`` or a chat
video's id; the frame lands in ``folder`` when named, else beside a library video (its folder), else where new files
land. Answers the library file as ``list_media_library`` lists it, with ``at_seconds`` (the frame's own time).
"""

from __future__ import annotations

from typing import Optional

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

MESSAGES = {
    "video_not_found": "None of this user's videos has that video_id (a library asset_id, a draft media_id or a "
                       "chat video id).",
    "frame_time_out_of_range": "That moment is past the end of the video.",
    "frame_unreadable": "Postory couldn't read a frame from this video.",
}


def save(caller, video_id: str, at_seconds: float, folder: Optional[str]) -> dict:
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
            asset, duplicate, frame = video_frames.frame_to_library(
                db, user, clip_id, at_seconds, source="api", folder_id=place)
        except video_frames.FrameRefused as exc:
            raise McpFailure(MESSAGES.get(exc.code, MESSAGES["frame_unreadable"]), code=exc.code) from exc
        used = media_library.usage_counts(db, [asset.id]).get(asset.id, 0)
        deletes = media_retention.auto_delete_dates(db, user, [asset.id]).get(asset.id)
        return {
            "asset": asset_item(asset, used, folders_by_id(db, user.id), deletes),
            "duplicate": duplicate,
            "at_seconds": frame.at_seconds,
        }
    finally:
        db.close()
