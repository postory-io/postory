"""The ``video`` action's change: "swap the man in Video 2 for the woman in Photo 3", "make the flowers in it
sunflowers" — something inside the chat's video changed by a changer (``services/videos/change``):
the same clip, its motion and sound kept, a new video in the chat, the original kept.

``VideoAction.change`` names the changer (``auto``: by the photos), ``from_video`` the clip, ``prompt`` what to change
and ``reference_photos`` the chat photos of a person or thing to put in. :func:`check` is its gate; :func:`run_change`
makes the ``video_offer`` card an upscale has, priced on the clip, started at once (``video_adapters._start`` →
``video_turn.start_offer``, whose change branch writes the row). The reply is the code's own line.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

HINTS = {
    "no_such_change_video": "change: from_video is a Video N this chat has (an upload or an AI video).",
    "change_without_words": "change: prompt says what to change in from_video.",
    "change_with_settings": "change takes from_video, prompt and reference_photos only.",
}
#: What a change must not carry: it keeps the clip's model, shape, length and sound.
_SETTINGS = ("model", "start_photo", "end_photo", "start_image", "end_image", "reference_images", "reference_videos",
             "audio", "edit_parts", "upscale", "target", "seconds", "aspect", "resolution")


def check(state: Any, n: int, action: VideoAction) -> list[dict]:
    """``from_video`` is this chat's video, the words say what to change, its photos are live, nothing else asked."""
    from app.agents.graph.agent_v2.validate import error
    from app.agents.graph.agent_v2.video_adapters import _video_entry
    from app.agents.graph.pipeline.photo_notes import live_entries

    out: list[dict] = []
    if _video_entry(state, action.from_video) is None:
        out.append({"action": n, "field": "from_video", "code": "no_such_change_video",
                    "hint": HINTS["no_such_change_video"]})
    if not action.prompt.strip():
        out.append({"action": n, "field": "prompt", "code": "change_without_words",
                    "hint": HINTS["change_without_words"]})
    if any(getattr(action, field) for field in _SETTINGS) or action.frame_at is not None:
        out.append({"action": n, "field": "change", "code": "change_with_settings",
                    "hint": HINTS["change_with_settings"]})
    live = {e["n"] for e in live_entries(state)}
    for photo in action.reference_photos:
        if photo not in live:
            out.append(error(n, "reference_photos", "no_such_photo", photo=photo))
    return out


def line(number: int, label: str, price: int, seconds: float) -> str:
    """The reply once the change started."""
    minutes = max(1, round(seconds / 60))
    when = f"about {round(seconds / 5) * 5 or 5} s" if seconds < 90 else f"about {minutes} min"
    return f"Changing Video {number} with {label} · up to {price} credits · {when}"


def asked_changer(state: Any, action: VideoAction) -> str | None:
    """The changer's key: the one the words name, else (``auto``) the one picked in the Video pill,
    else None (the service's: Kling with photos, else FLUX)."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    if action.change and action.change != "auto":
        return action.change
    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    return (pill.get("changer") if isinstance(pill, dict) else None) or None


async def run_change(ctx: Any, action: VideoAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.video_adapters import _key, _start, _video_entry
    from app.agents.graph.pipeline.image_offer_card import chat_photo_refs
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import failed, refusal_code, refusal_line
    from app.services.videos import change
    from app.services.videos.edit import shape

    state = ctx.state
    entry = _video_entry(state, action.from_video)
    if entry is None:
        yield ActionResult(ok=False, noop=True, code="reference_unavailable",
                           text=await localize_reply(state, refusal_line("reference_unavailable", {"video": {}})))
        return
    photos, lines = chat_photo_refs(state, list(action.reference_photos)) if action.reference_photos else ([], [])
    if len(photos) < len(set(action.reference_photos)):
        text = " ".join([*(lines or ["A photo to put into the video isn't in this chat."]),
                         "So I didn't start the change."])
        yield ActionResult(ok=False, noop=True, code="reference_unavailable", text=await localize_reply(state, text))
        return
    try:
        chosen = change.get_changer(asked_changer(state, action), len(photos))
    except Exception as exc:  # noqa: BLE001 - an unknown changer is the service's refusal
        yield ActionResult(ok=False, noop=True, code=refusal_code(exc),
                           text=await localize_reply(state, refusal_line(refusal_code(exc), {"video": {}})))
        return
    asked = {"kind": "chat_video", "id": str(entry["id"])}
    number = int(entry["n"])
    user_id = state.get("_user_id")

    def read() -> dict:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            return change.options(db, uuid.UUID(str(user_id)), asked, len(photos))
        finally:
            db.close()

    card = {
        "kind": "video_offer", "offer_id": str(_key(state)), "session_post_id": None,
        "video": {"prompt": action.prompt.strip(), "model": chosen.id, "aspect": "9:16", "duration_s": 1,
                  "resolution": "720p", "sound": True, "start_frame": None, "end_frame": None, "target": "chat",
                  "post_id": None, "session_post_id": None, "price_credits": 0,
                  "reference_videos": [{**asked, "n": number}], "reference_photos": photos},
    }
    pick = None
    try:
        shown = await run_off_loop(read)
        pick = next(o for o in shown["changers"] if o["key"] == chosen.key)
        clip = shown["video"]
        card["video"].update(duration_s=max(1, round(float(clip["seconds"] or 0))), price_credits=pick["price_credits"],
                             aspect=shape(clip["width"], clip["height"]),
                             resolution="720p" if chosen.min_side else clip["resolution"],
                             reference_videos=[{**asked, "n": number, "seconds": clip["seconds"]}])
        started, code = await _start(state, card, pick["refusal"])
    except Exception as exc:  # noqa: BLE001 - a refusal of the checks is the card's failed state; the turn goes on
        code = refusal_code(exc)
        card["video"]["generation"] = failed(code, card)
        started = False
    log_cards(state, [card])
    logger.info("[GRAPH:v2] video change %s: %s", "started" if started else code, chosen.key)
    if not started:
        yield ActionResult(ok=False, noop=True, code=code or "failed",
                           text=await localize_reply(state, refusal_line(code or "failed", card)))
        return
    seconds = float((pick or {}).get("expected_seconds") or 60)
    # The agent's own word under it (its message goes unshown beside a line code writes): what the change will not do.
    after = f" {action.next_step.strip()}" if action.next_step.strip() else ""
    yield ActionResult(ok=True, noop=True, text=await localize_reply(
        state, line(number, chosen.label, int(card["video"]["price_credits"]), seconds)) + after)


__all__ = ["HINTS", "asked_changer", "check", "line", "run_change"]
