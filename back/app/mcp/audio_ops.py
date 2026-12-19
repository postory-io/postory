"""What ``edit_audio`` DOES — the user's own sounds trimmed, a part cut out, joined, looped to a length and faded, into
their media library; ``POST /api/v1/audio/edit`` is the same tool, the chat agent's
``audio`` action the same service (``services/audio/edit``).

Free and at once, as ``save_video_frame``: no quote, no confirmation. A part is a library ``asset_id`` or a draft's
``media_id``; the new MP3 lands in ``folder`` when named, else beside the first audio. Answers the library file as
``list_media_library`` lists it, with its ``seconds``; its ``asset_id`` is what ``edit_video``'s ``audio`` lays on a
video.
"""

from __future__ import annotations

from typing import Optional

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer


def save(caller, parts: list[dict], length: Optional[float], fade_in: Optional[float], fade_out: Optional[float],
         folder: Optional[str]) -> dict:
    from app.database import SessionLocal
    from app.mcp.common import parse_uuid
    from app.mcp.media_library_ops import ROOT, asset_item, folders_by_id, resolve_folder
    from app.mcp.video_ops import _clip_kind
    from app.services import media_library, media_retention
    from app.services.audio import edit

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        items = []
        for number, part in enumerate(parts, start=1):
            audio_id = parse_uuid(part.get("audio_id"), "parts.audio_id")
            kind = _clip_kind(db, user.id, audio_id)
            if kind not in ("library", "post_media"):
                raise McpFailure(edit.MESSAGES["reference_unavailable"], code="reference_unavailable", part=number)
            items.append({"kind": kind, "id": str(audio_id), "start": part.get("start"), "end": part.get("end")})
        # The folder first: a wrong name is refused before anything is made.
        target = resolve_folder(db, user.id, folder)
        place = edit.SAME_FOLDER if target is None else (None if target == ROOT else target.id)
        try:
            made = edit.to_library(db, user, items, length=length, fade_in=fade_in, fade_out=fade_out, source="api",
                                   folder_id=place)
        except edit.AudioRefused as exc:
            raise McpFailure(edit.MESSAGES[exc.code], code=exc.code, **(exc.fields or {})) from exc
        used = media_library.usage_counts(db, [made.asset.id]).get(made.asset.id, 0)
        deletes = media_retention.auto_delete_dates(db, user, [made.asset.id]).get(made.asset.id)
        return {
            "asset": asset_item(made.asset, used, folders_by_id(db, user.id), deletes),
            "duplicate": made.duplicate,
            "seconds": made.seconds,
        }
    finally:
        db.close()
