"""The ``video`` action's edit: "join Video 1 and 2", "trim Video 1 to 0:05-0:08", "cut 5-8 s out of Video 1",
"replace 1-10 s of Video 1 with Video 2" — the chat's own videos copied into a new one, no
model and no price (``services/videos/edit``).

``VideoAction.edit_parts`` holds the new video's parts in order, each a Video N whole or a range of its seconds.
:func:`check` is its gate (each a video this chat has, a range that is one, nothing else asked beside it);
:func:`run_edit` makes the same ``video_offer`` card an AI video has, started at once (``video_adapters._start`` →
``video_turn.start_offer``, whose edit branch writes the row), so the card shows "making" and then "Video N" under the
same number logic. The reply is the code's own line, never the agent's (``executor.answered_by_code``: ``video``).

A sound track rides on the same action: ``audio`` (one Audio N or library audio id; none named, the
pill's or this message's audio when ``audio_mode`` is set) laid over the edit by ``audio_mode``, ``audio_at`` and
``audio_from`` (``videos.edit.Track``); one whole Video N with a track is an edit too.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator, Optional

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

HINTS = {
    "no_such_edit_video": "edit_parts: each video a Video N this chat has (an upload or an AI video).",
    "edit_range": "edit_parts: start before end, both in seconds of that video; a part is whole when both are empty.",
    "edit_nothing": "edit_parts: two or more parts, or one part with start or end (one whole video changes nothing).",
    "edit_with_settings": "edit_parts stands alone: no prompt, model, photo or reference beside it.",
    "edit_one_audio": "edit_parts takes one audio.",
    "edit_audio_range": "audio_to comes after audio_from, both in seconds of the audio.",
    "edit_loop_unsaid": "audio_loop: audio that replaces the sound leaves silence after its own end; true for music, "
                        "false for a voice or when they want it once.",
}
#: What an edit action must not carry: it only edits (its sound track is ``audio``).
_SETTINGS = ("prompt", "model", "start_photo", "end_photo", "start_image", "end_image", "reference_photos",
             "reference_images", "reference_videos", "from_video", "target")


def _with_track(action: VideoAction) -> bool:
    return bool(action.audio or action.audio_mode or action.audio_at or action.audio_from or action.audio_to
                or action.audio_loop or action.audio_fade)


def check(state: Any, n: int, action: VideoAction, actions: list) -> list[dict]:
    """The parts are this chat's videos with ranges that are ranges, something changes, nothing else is asked."""
    from app.agents.graph.agent_v2.audio_edit_adapters import ref_errors
    from app.agents.graph.agent_v2.video_adapters import _video_entry

    out: list[dict] = []
    parts = action.edit_parts
    bad = [p.video for p in parts if _video_entry(state, p.video) is None]
    if bad:
        out.append({"action": n, "field": "edit_parts", "code": "no_such_edit_video",
                    "hint": HINTS["no_such_edit_video"], "videos": bad})
    if any((p.start is not None and p.start < 0) or (p.end is not None and p.end <= (p.start or 0)) for p in parts):
        out.append({"action": n, "field": "edit_parts", "code": "edit_range", "hint": HINTS["edit_range"]})
    if len(parts) == 1 and parts[0].start is None and parts[0].end is None and not _with_track(action):
        out.append({"action": n, "field": "edit_parts", "code": "edit_nothing", "hint": HINTS["edit_nothing"]})
    if len(action.audio) > 1:
        out.append({"action": n, "field": "audio", "code": "edit_one_audio", "hint": HINTS["edit_one_audio"]})
    out += ref_errors(state, n, "audio", action.audio, actions)
    if action.audio_to is not None and action.audio_to <= action.audio_from:
        out.append({"action": n, "field": "audio_to", "code": "edit_audio_range", "hint": HINTS["edit_audio_range"]})
    if _with_track(action) and action.audio_mode in ("", "replace") and action.audio_loop is None:
        out.append({"action": n, "field": "audio_loop", "code": "edit_loop_unsaid", "hint": HINTS["edit_loop_unsaid"]})
    if any(getattr(action, field) for field in _SETTINGS):
        out.append({"action": n, "field": "edit_parts", "code": "edit_with_settings",
                    "hint": HINTS["edit_with_settings"]})
    return out


def clock(seconds: Optional[float]) -> str:
    """``0:05``, ``1:02.5``: a time in a video as people say it."""
    tenths = round(max(0.0, float(seconds or 0)) * 10)  # rounded first: 59.97 is 1:00, never 0:60
    minutes, rest = divmod(tenths, 600)
    return f"{minutes}:{rest // 10:02d}" if rest % 10 == 0 else f"{minutes}:{rest / 10:04.1f}"


def _names(numbers: list[int]) -> str:
    named = [f"Video {n}" for n in numbers]
    return named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]


def _sound(audio: Optional[dict]) -> str:
    """How the track goes on, in words: "Audio 3 over it", "music.mp3 under its own sound"."""
    name = f"Audio {audio['n']}" if audio.get("n") else (audio.get("name") or "the audio")
    at = f" from {clock(audio.get('at'))}" if audio.get("at") else ""
    at += ", repeated to the end" if audio.get("loop") else ""
    at += ", fading out" if audio.get("fade_out") else ""
    return {"under": f"{name} quiet under its own sound{at}",
            "over": f"{name} over its own sound, turned down{at}"}.get(audio.get("mode"), f"{name} as its sound{at}")


def line(parts: list[dict], audio: Optional[dict] = None) -> str:
    """The reply once the edit started, from the parts as checked (``n``, ``start``, ``end``, ``seconds``) and its
    sound track (``n`` or ``name``, ``mode``, ``at``)."""
    from app.services.videos.edit import kind_of, stored, stored_track

    kind = kind_of(stored(parts), stored_track([audio] if audio else None))
    if kind == "sound":
        return f"Putting {_sound(audio)} on Video {parts[0]['n']} · free · a few seconds"
    if audio:
        return line(parts) + f" · with {_sound(audio)}"
    # A start off a key frame is written anew (``videos.edit``): longer than a copy.
    tail = " · free" + (" · up to a minute or two" if any(p.get("start") for p in parts) else " · a few seconds")

    def span(p: dict) -> str:
        if p.get("start") is None and p.get("end") is None:
            return f"Video {p['n']}"
        return f"Video {p['n']} {clock(p.get('start'))}–{clock(p.get('end') if p.get('end') is not None else p.get('seconds'))}"

    if kind == "join":
        return f"Joining {_names([p['n'] for p in parts])} into one video" + tail
    if kind == "trim":
        p = parts[0]
        end = p.get("end") if p.get("end") is not None else p.get("seconds")
        return f"Trimming Video {p['n']} to about {clock(p.get('start'))}–{clock(end)}" + tail
    return "Making one video from " + ", ".join(span(p) for p in parts) + tail


#: How long music fades out when nobody said.
FADE_S = 2.0


def _lasting(action: VideoAction) -> dict:
    """``loop`` and ``fade_out``: music quiet under the video's sound lasts to its end and fades, unless the action
    says otherwise; a voice over it is said once."""
    loop = action.audio_mode == "under" if action.audio_loop is None else action.audio_loop
    fade = (FADE_S if loop else 0.0) if action.audio_fade is None else action.audio_fade
    return {"loop": loop, "fade_out": fade}


async def run_edit(ctx: Any, action: VideoAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.video_adapters import _key, _start, _video_entry
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import failed, refusal_code, refusal_line
    from app.services.videos import edit
    from app.services.videos.models import EDIT_MODEL

    state = ctx.state
    entries = [_video_entry(state, p.video) for p in action.edit_parts]
    if not entries or any(e is None for e in entries):
        yield ActionResult(ok=False, noop=True, code="edit_nothing",
                           text=await localize_reply(state, refusal_line("edit_nothing", {"video": {}})))
        return
    asked = [{"kind": "chat_video", "id": str(e["id"]), "start": p.start, "end": p.end}
             for e, p in zip(entries, action.edit_parts)]
    numbers = [int(e["n"]) for e in entries]
    user_id = state.get("_user_id")
    track = None
    if _with_track(action):
        from app.agents.graph.agent_v2.video_adapters import _asked_audios

        found = _asked_audios(state, action)[:1]
        if not found:
            yield ActionResult(ok=False, noop=True, code="edit_one_audio",
                               text=await localize_reply(state, "Send the audio or name its Audio number, and I'll "
                                                                "put it on the video."))
            return
        track = {"kind": found[0]["kind"], "id": found[0]["id"], "at": action.audio_at, "start": action.audio_from,
                 "mode": action.audio_mode or "replace", "end": action.audio_to, **_lasting(action), **({"n": found[0]["n"]} if found[0].get("n") else {})}

    def read() -> dict:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            return edit.preview(db, uuid.UUID(str(user_id)), asked, track)
        finally:
            db.close()

    card = {
        "kind": "video_offer", "offer_id": str(_key(state)), "session_post_id": None,
        "video": {"prompt": "", "model": EDIT_MODEL, "aspect": "16:9", "duration_s": 1, "resolution": "720p",
                  "sound": False, "start_frame": None, "end_frame": None, "target": "chat", "post_id": None,
                  "session_post_id": None, "price_credits": 0,
                  "reference_videos": [{**a, "n": n} for a, n in zip(asked, numbers)]},
    }
    refused = None
    try:
        shown = await run_off_loop(read)
        card["video"].update(duration_s=shown["seconds"], aspect=shown["aspect"], resolution=shown["resolution"],
                             reference_videos=[{**p, "n": n} for p, n in zip(shown["parts"], numbers)])
        if shown.get("audio"):
            card["video"].update(sound=True, reference_audios=[
                {**shown["audio"], **({"n": track["n"]} if track.get("n") else {})}])
        started, code = await _start(state, card, None)
    except Exception as exc:  # noqa: BLE001 - a refusal of the checks is the card's failed state; the turn goes on
        code = refusal_code(exc)
        detail = getattr(exc, "detail", None)
        if code == "edit_range_invalid" and isinstance(detail, dict) and detail.get("part"):
            number = numbers[min(len(numbers), int(detail["part"])) - 1]
            refused = (f"Video {number} is {clock(detail.get('seconds'))} long: pick a range inside it, "
                       "at least half a second.")
        card["video"]["generation"] = failed(code, card)
        started = False
    log_cards(state, [card])
    logger.info("[GRAPH:v2] video edit %s: %s parts", "started" if started else code, len(asked))
    if not started:
        yield ActionResult(ok=False, noop=True, code=code or "failed",
                           text=await localize_reply(state, refused or refusal_line(code or "failed", card)))
        return
    after = f" {action.next_step.strip()}" if action.next_step.strip() else ""  # what the cut is for, in their language
    yield ActionResult(ok=True, noop=True, text=await localize_reply(state, line(
        card["video"]["reference_videos"], (card["video"].get("reference_audios") or [None])[0])) + after)


__all__ = ["HINTS", "check", "clock", "line", "run_edit"]
