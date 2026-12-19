"""The ``video`` action's upscale: "make Video 2 1080p", "recreate it in HD with ByteDance Pro"
the chat's video recreated in 1080p by one of the three upscalers (``services/videos/upscale``), a new
video in the chat, the original kept.

``VideoAction.upscale`` names the upscaler and ``from_video`` the clip. :func:`check` is its gate (a video this chat
has, nothing else asked beside it); :func:`run_upscale` makes the ``video_offer`` card an AI video has, priced on the
clip, started at once (``video_adapters._start`` → ``video_turn.start_offer``, whose upscale branch writes the row),
so the card shows "making" and then the 1080p "Video N". The reply is the code's own line.

A video longer than the upscaler makes in one go starts nothing at the first ask: its card waits with
the price and a Make it 1080p button, and the reply says it is split into parts, made and joined back, and asks. The
same action again — the user's yes — starts it (:func:`_take_offer`: the waiting card is the fact).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

HINTS = {
    "no_such_upscale_video": "upscale: from_video is a Video N this chat has (an upload or an AI video).",
    "upscale_with_settings": "upscale stands alone with from_video: no prompt, model, photo or reference beside it.",
}
#: What an upscale action must not carry: it only recreates the clip.
_SETTINGS = ("prompt", "model", "start_photo", "end_photo", "start_image", "end_image", "reference_photos",
             "reference_images", "reference_videos", "audio", "edit_parts", "target")


def check(state: Any, n: int, action: VideoAction) -> list[dict]:
    """``from_video`` is this chat's video and nothing else is asked."""
    from app.agents.graph.agent_v2.video_adapters import _video_entry

    out: list[dict] = []
    if _video_entry(state, action.from_video) is None:
        out.append({"action": n, "field": "from_video", "code": "no_such_upscale_video",
                    "hint": HINTS["no_such_upscale_video"]})
    if any(getattr(action, field) for field in _SETTINGS):
        out.append({"action": n, "field": "upscale", "code": "upscale_with_settings",
                    "hint": HINTS["upscale_with_settings"]})
    return out


def asked_upscaler(state: Any, action: VideoAction) -> str | None:
    """The upscaler's key: the one the words name, else (``auto``) the one picked in the Video pill, else None (the
    service's default)."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    if action.upscale and action.upscale != "auto":
        return action.upscale
    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    return (pill.get("upscaler") if isinstance(pill, dict) else None) or None


def line(number: int, label: str, price: int, seconds: float) -> str:
    """The reply once the upscale started."""
    minutes = max(1, round(seconds / 60))
    when = f"about {round(seconds / 5) * 5 or 5} s" if seconds < 90 else f"about {minutes} min"
    return f"Recreating Video {number} in 1080p with {label} · up to {price} credits · {when}"


def split_line(number: int, label: str, price: int, part_seconds: int, parts: int, seconds: float) -> str:
    """The reply for a long video, before anything starts: what will be done to it, the whole price, the question."""
    from app.services.videos.upscale import length_text

    return (f"Video {number} is {length_text(seconds, part_seconds)} s long, and {label} takes at most {part_seconds} s at a time. I can split "
            f"it into {parts} parts, make each 1080p and join them back into one video with its own sound: up to {price} "
            "credits for all of it. Shall I?")


def _take_offer(state: Any, model: str, video_id: str) -> str | None:
    """The ``offer_id`` of this clip's upscale offered in parts and not started: asking for it again is the yes. Its
    waiting card leaves its reply, the started one under the same offer stands in the new reply: the card's button and
    the yes pay for one video (``jobs.by_offer``)."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    def waits(card: Any) -> bool:
        video = card.get("video") if isinstance(card, dict) and card.get("kind") == "video_offer" else None
        return (isinstance(video, dict) and video.get("model") == model and not video.get("generation")
                and [str(r.get("id")) for r in video.get("reference_videos") or []] == [video_id])

    log, taken = [], None
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        cards = entry.get("cards") or []
        kept = [c for c in cards if not waits(c)]
        if len(kept) != len(cards):
            taken = str(next(c for c in reversed(cards) if waits(c))["offer_id"])
            entry = {**entry, "cards": kept}
        if entry.get("cards"):
            log.append(entry)
    if taken:
        state[ACTION_CARDS_LOG_KEY] = log
    return taken


async def run_upscale(ctx: Any, action: VideoAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.video_adapters import _key, _start, _video_entry
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import failed, refusal_code, refusal_line
    from app.services.videos import upscale
    from app.services.videos.edit import shape

    state = ctx.state
    entry = _video_entry(state, action.from_video)
    if entry is None:
        yield ActionResult(ok=False, noop=True, code="reference_unavailable",
                           text=await localize_reply(state, refusal_line("reference_unavailable", {"video": {}})))
        return
    chosen = upscale.get_upscaler(asked_upscaler(state, action))
    asked = {"kind": "chat_video", "id": str(entry["id"])}
    number = int(entry["n"])
    user_id = state.get("_user_id")

    def read() -> dict:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            return upscale.options(db, uuid.UUID(str(user_id)), asked)
        finally:
            db.close()

    card = {
        "kind": "video_offer", "offer_id": str(_key(state)), "session_post_id": None,
        "video": {"prompt": "", "model": chosen.id, "aspect": "9:16", "duration_s": 1, "resolution": "1080p",
                  "sound": True, "start_frame": None, "end_frame": None, "target": "chat", "post_id": None,
                  "session_post_id": None, "price_credits": 0,
                  "reference_videos": [{**asked, "n": number}]},
    }
    pick = None
    try:
        shown = await run_off_loop(read)
        pick = next(o for o in shown["upscalers"] if o["key"] == chosen.key)
        clip = shown["video"]
        card["video"].update(duration_s=max(1, round(float(clip["seconds"] or 0))), price_credits=pick["price_credits"],
                             aspect=shape(clip["width"], clip["height"]),
                             reference_videos=[{**asked, "n": number, "seconds": clip["seconds"]}])
        refused = pick["refusal"]
        offered = _take_offer(state, chosen.id, asked["id"])
        if offered:
            card["offer_id"] = offered
        elif not refused and pick["parts"] > 1:
            log_cards(state, [card])
            logger.info("[GRAPH:v2] video upscale offered in %s parts: %s", pick["parts"], chosen.key)
            yield ActionResult(ok=True, noop=True, text=await localize_reply(state, split_line(
                number, chosen.label, int(pick["price_credits"]), pick["part_seconds"], pick["parts"],
                float(clip["seconds"] or 0))))
            return
        started, code = await _start(state, card, refused)
    except Exception as exc:  # noqa: BLE001 - a refusal of the checks is the card's failed state; the turn goes on
        code = refusal_code(exc)
        card["video"]["generation"] = failed(code, card)
        started = False
    log_cards(state, [card])
    logger.info("[GRAPH:v2] video upscale %s: %s", "started" if started else code, chosen.key)
    if not started:
        yield ActionResult(ok=False, noop=True, code=code or "failed",
                           text=await localize_reply(state, refusal_line(code or "failed", card)))
        return
    seconds = float((pick or {}).get("expected_seconds") or 60)
    yield ActionResult(ok=True, noop=True, text=await localize_reply(
        state, line(number, chosen.label, int(card["video"]["price_credits"]), seconds)))


__all__ = ["HINTS", "check", "line", "run_upscale", "split_line"]
