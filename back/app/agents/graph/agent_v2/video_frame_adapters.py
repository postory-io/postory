"""The ``video`` action's Save frame: "save the frame of Video 2 at 0:03", "take a still at 4.5 s as a start photo"
the still of a chat video at a moment, a new chat photo (its Photo N, ready for the next
generation). It is the chat's alone and goes with time (``video_frames``); ``VideoAction.keep_frame``, their ask to
have it in Media, saves it there too (every still cut for a next clip was kept in Media). Free, at once.

``VideoAction.frame_at`` names the second and ``from_video`` the clip. :func:`check` is its gate (a video this chat
has, a moment inside it, nothing else asked beside it); :func:`run_frame` takes it by ``services/video_frames``
(the same service as the app's button, MCP ``save_video_frame`` and ``POST /api/v1/videos/frame``), binds it to
the chat, numbers it on the chat's registry and shows it on a ``media_saved`` card. The reply is the
code's own line.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator, Optional

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

HINTS = {
    "no_such_frame_video": "frame_at: from_video is a Video N this chat has (an upload or an AI video).",
    "frame_time_out_of_range": "frame_at is a second inside from_video (0 to its length).",
    "frame_with_settings": "frame_at stands alone with from_video: no prompt, model, photo, upscale or reference.",
}
#: What a frame action must not carry: it only takes the still.
_SETTINGS = ("prompt", "model", "start_photo", "end_photo", "start_image", "end_image", "reference_photos",
             "reference_images", "reference_videos", "audio", "edit_parts", "upscale", "target")
FAILED = {
    "frame_time_out_of_range": "That moment is past the end of Video {n}: no frame was taken.",
    "frame_unreadable": "I couldn't read a frame from Video {n}: no frame was taken.",
    "video_not_found": "Video {n} is no longer available: no frame was taken.",
}


def check(state: Any, n: int, action: VideoAction) -> list[dict]:
    """``from_video`` is this chat's video, ``frame_at`` inside it, and nothing else is asked."""
    from app.agents.graph.agent_v2.video_adapters import _video_entry
    from app.services.video_frames import END_SLACK_S

    out: list[dict] = []
    entry = _video_entry(state, action.from_video)
    if entry is None:
        out.append({"action": n, "field": "from_video", "code": "no_such_frame_video",
                    "hint": HINTS["no_such_frame_video"]})
    else:
        seconds = entry.get("seconds")
        if action.frame_at < 0 or (isinstance(seconds, (int, float)) and action.frame_at > seconds + END_SLACK_S):
            out.append({"action": n, "field": "frame_at", "code": "frame_time_out_of_range",
                        "hint": HINTS["frame_time_out_of_range"]})
    if any(getattr(action, field) for field in _SETTINGS):
        out.append({"action": n, "field": "frame_at", "code": "frame_with_settings",
                    "hint": HINTS["frame_with_settings"]})
    return out


def _clock(seconds: float) -> str:
    whole = int(seconds)
    rest = seconds - whole
    text = f"{whole // 60}:{whole % 60:02d}"
    return text + (f".{round(rest * 10)}" if round(rest * 10) % 10 else "")


def line(video: int, photo: int, at: float, kept: Optional[bool] = None) -> str:
    """The reply once the frame is taken. ``kept``: None, only the chat has it; else it is in Media (False: it was
    there already)."""
    where = "" if kept is None else ", saved to Media too" if kept else ", already in Media"
    return f"The frame of Video {video} at {_clock(at)} is Photo {photo}{where}."


#: A registry entry's mark: the Video N this photo is a still of (Seedance refuses such a still with a person in it,
#: ``video_adapters.person_still_errors``).
FRAME_OF_KEY = "frame_of"


def _register(state: Any, row, video: int = 0) -> int:
    """The frame on the chat's registry, numbered after its files and marked as Video ``video``'s still; the list
    grows in place, one step with no await (``user_settings_adapters._number``)."""
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.binding import turn_photos_delta

    delta = turn_photos_delta(state, [], None, bases=[(row, "")])
    held = state.get(registry.REGISTRY_KEY)
    entries = delta.get(registry.REGISTRY_KEY) or registry.registry(state)
    if video:
        for entry in entries:
            if str(entry.get("id")) == str(row.id):
                entry[FRAME_OF_KEY] = video
    if isinstance(held, list):
        held[:] = entries
        entries = held
    state[registry.REGISTRY_KEY] = entries
    return registry.photo_numbers(state, [str(row.id)])[0]


async def run_frame(ctx: Any, action: VideoAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.video_adapters import _video_entry
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import refusal_code

    state = ctx.state
    entry = _video_entry(state, action.from_video)
    number = action.from_video
    if entry is None:
        yield ActionResult(ok=False, noop=True, code="video_not_found",
                           text=await localize_reply(state, FAILED["video_not_found"].format(n=number)))
        return
    user_id, session_id = state.get("_user_id"), str(state.get("_session_id") or "")

    def take():
        from app.database import SessionLocal
        from app.models.chat_attachment import ChatAttachment
        from app.models.user import User
        from app.services import video_frames
        from app.services.chat_attachments.binding import bind
        from app.services.chat_attachments.library import save_to_library

        db = SessionLocal()
        try:
            user = db.get(User, uuid.UUID(str(user_id)))
            row, frame = video_frames.frame_to_chat(db, user, uuid.UUID(str(entry["id"])), float(action.frame_at))
            row = bind(db, user.id, session_id, [row.id])[0]  # bind hands its rows back detached
            # What it is called wherever it is listed: by what it is, not as a chat photo.
            name = f"Video {number} frame {_clock(frame.at_seconds).replace(':', '-')}.{row.r2_key.rsplit('.', 1)[-1]}"
            asset_id, kept = None, None
            if action.keep_frame:
                photo_id = row.id
                asset, duplicate = save_to_library(db, user, photo_id)
                if duplicate:
                    name = asset.file_name
                else:
                    asset.file_name = name
                    db.commit()
                asset_id, kept = str(asset.id), not duplicate
                row = db.get(ChatAttachment, photo_id)
                db.refresh(row)
                db.expunge(row)
            return row, frame, {"asset_id": asset_id, "name": name, "media_type": "image", "large": True,
                                "duration_seconds": None, "url": row.public_url}, kept
        finally:
            db.close()

    from app.services.video_frames import FrameRefused

    try:
        row, frame, saved, kept = await run_off_loop(take)
    except FrameRefused as exc:
        logger.info("[GRAPH:v2] video frame refused: %s", exc.code)
        yield ActionResult(ok=False, noop=True, code=exc.code, text=await localize_reply(
            state, FAILED.get(exc.code, FAILED["frame_unreadable"]).format(n=number)))
        return
    except Exception as exc:  # noqa: BLE001 - a quota or storage refusal is the turn's line, not a crash
        code = refusal_code(exc)
        logger.warning("[GRAPH:v2] video frame failed: %s", code, exc_info=not hasattr(exc, "status_code"))
        yield ActionResult(ok=False, noop=True, code=code or "failed", text=await localize_reply(
            state, "I couldn't take the frame."))
        return
    photo = _register(state, row, number)
    saved.update(chat_photo_id=str(row.id), photo_n=photo, width=row.width, height=row.height)
    log_cards(state, [{"kind": "media_saved", "saved_files": [saved]}])
    logger.info("[GRAPH:v2] video frame taken: Video %s at %.3f s → Photo %s", number, frame.at_seconds, photo)
    # ``photos``: a later video of the batch starts on it or shows it (``start_image``, ``reference_images``).
    yield ActionResult(ok=True, noop=True, photos=[photo], text=await localize_reply(
        state, line(number, photo, frame.at_seconds, kept)))


__all__ = ["HINTS", "check", "line", "run_frame"]
