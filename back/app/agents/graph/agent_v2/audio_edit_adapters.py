"""The ``audio`` action: "cut 10-20 s of Audio 3", "take out 5-8 s", "join Audio 1 and 2", "make 30 seconds of it",
"fade it out" — a new MP3 in Media and the chat's next "Audio N", free, at once.

``AudioAction.parts`` holds the new sound's parts in order, each an Audio N, a library audio or the file an earlier
action of this call saved (``"$N"``), whole or a range of its seconds. :func:`check` is its gate; :func:`run_audio`
makes it by ``services/audio/edit`` (the same service as MCP ``edit_audio`` and ``POST /api/v1/audio/edit``) and
numbers it (``chat_attachments.library_audio``), so a later action of the batch puts it on a video by ``"$N"``. The
reply is the code's own line (``executor.answered_by_code``).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator, Optional

from app.agents.graph.agent_v2.actions import AudioAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.library_save_file import file_ref, keep_by_action, saved_by_action

logger = logging.getLogger(__name__)

HINTS = {
    "no_such_audio": "audio: an Audio N of this chat (\"7\"), a library audio id, or \"$N\", the file an earlier audio or "
                     "library save_file action of this call makes.",
    "audio_range": "parts: start before end, both in seconds of that audio; whole when both are empty.",
    "audio_nothing": "parts: two or more, or one with start or end, or with length, fade_in or fade_out.",
}
FAILED = {
    "reference_unavailable": "That audio is no longer available, so nothing was made.",
    "reference_not_audio": "That file isn't an audio, so nothing was made.",
    "audio_edit_nothing": "It is already an MP3 and nothing in it was to change: tell me what to cut, repeat or fade.",
    "audio_edit_too_many": "That is too many parts for one audio: 20 at most.",
    "audio_range_invalid": "That range isn't inside the audio, so nothing was made.",
    "audio_too_long": "That audio would be too long: 10 minutes at most.",
    "audio_too_large": "Those audio files are too large together: 100 MB at most.",
    "audio_unreadable": "I couldn't read that audio: the file may be damaged.",
    "audio_edit_busy": "Other audio edits are running right now: ask me again in a few seconds.",
    "audio_edit_timeout": "That edit takes too long: try a shorter piece or fewer files.",
    "storage_unavailable": "The file storage didn't answer just now: ask me again in a moment.",
}
OTHER = "I couldn't make that audio: nothing was saved."


def ref_errors(state: Any, n: int, field: str, refs: list[str], actions: list) -> list[dict]:
    """An audio named that this call cannot have: no such Audio N, or a ``$N`` that makes no audio file."""
    from app.agents.graph.agent_v2.video_adapters import _audio_entry

    out = []
    for ref in refs:
        made = file_ref(ref)
        other = actions[made - 1] if made is not None and 1 <= made < n else None
        makes = other is not None and (other.kind == "audio" or (
            other.kind == "library" and getattr(other, "op", "") == "save_file"))
        if (made is not None and not makes) or (ref.isdigit() and _audio_entry(state, int(ref)) is None) or not ref:
            out.append({"action": n, "field": field, "code": "no_such_audio", "hint": HINTS["no_such_audio"],
                        "audio": ref})
    return out


def with_saved(ctx: Any, refs: list[str]) -> list[str]:
    """``refs`` with each ``"$N"`` as the Media file action N saved; one that saved nothing is dropped."""
    made = saved_by_action(ctx)
    out = [ref if file_ref(ref) is None else made.get(str(file_ref(ref))) for ref in refs]
    return [str(ref) for ref in out if ref]


def check(state: Any, n: int, action: AudioAction, actions: list) -> list[dict]:
    parts = action.parts
    out = ref_errors(state, n, "parts", [p.audio for p in parts], actions)
    if any((p.start is not None and p.start < 0) or (p.end is not None and p.end <= (p.start or 0)) for p in parts):
        out.append({"action": n, "field": "parts", "code": "audio_range", "hint": HINTS["audio_range"]})
    # One whole audio alone may still be an M4A made an MP3: the service knows, not the gate.
    if not parts:
        out.append({"action": n, "field": "parts", "code": "audio_nothing", "hint": HINTS["audio_nothing"]})
    return out


def line(name: str, number: Optional[int], seconds: float, duplicate: bool) -> str:
    from app.agents.graph.agent_v2.video_edit_adapters import clock

    what = f"Audio {number} (\"{name}\", {clock(seconds)})" if number else f"\"{name}\" ({clock(seconds)})"
    return f"{what} was already in Media from the same edit." if duplicate else f"Made {what}, saved to Media too."


async def _keep(ctx: Any, file: dict) -> None:
    """The file is the chat's: its Audio N, its card, and what a later action of this call names by ``"$N"``."""
    from app.agents.graph.schedule_cards import log_cards
    from app.agents.tools.tool_connectors_toolset import keep_saved, saved_cards
    from app.services.chat_attachments import library_audio

    state = ctx.state
    await library_audio.number(state, state.get("_user_id"), str(state.get("_session_id") or ""), [file])
    keep_saved(state, [file])
    keep_by_action(ctx, file["asset_id"])
    log_cards(state, saved_cards([file]))


def _from_library(user_id: Any, item: dict) -> Optional[dict]:
    """The library audio of a whole, unchanged part: nothing to make, it only comes into the chat."""
    from app.database import SessionLocal
    from app.models.media_asset import MediaAsset

    db = SessionLocal()
    try:
        row = db.query(MediaAsset).filter(MediaAsset.id == uuid.UUID(item["id"]),
                                          MediaAsset.user_id == uuid.UUID(str(user_id))).one_or_none()
        return None if row is None else {
            "asset_id": str(row.id), "name": row.file_name, "media_type": "audio",
            "duration_seconds": row.duration_seconds, "url": row.public_url}
    finally:
        db.close()


async def run_audio(ctx: Any, action: AudioAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.video_adapters import _audio_entry
    from app.agents.graph.agent_v2.video_edit_adapters import clock
    from app.agents.graph.reply_language import localize_reply
    from app.services.audio import edit
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import refusal_code

    state = ctx.state
    items, names = [], []
    for part in action.parts:
        ref = (with_saved(ctx, [part.audio]) or [""])[0]
        entry = _audio_entry(state, int(ref)) if ref.isdigit() else None
        items.append({"kind": "chat_audio", "id": str(entry["id"])} if entry is not None
                     else {"kind": "library", "id": ref})
        items[-1].update(start=part.start, end=part.end)
        names.append(f"Audio {ref}" if entry is not None else "The audio")

    def make() -> dict:
        from app.database import SessionLocal
        from app.models.user import User

        db = SessionLocal()
        try:
            user = db.get(User, uuid.UUID(str(state.get("_user_id"))))
            got = edit.to_library(db, user, items, length=action.length, fade_in=action.fade_in,
                                  fade_out=action.fade_out, source="chat")
            return {"asset_id": str(got.asset.id), "name": got.asset.file_name, "media_type": "audio",
                    "duration_seconds": got.seconds, "url": got.asset.public_url, "duplicate": got.duplicate}
        finally:
            db.close()

    try:
        file = await run_off_loop(make)
    except Exception as exc:  # noqa: BLE001 - a refusal is the turn's line, not a crash
        code = refusal_code(exc)
        if code == "audio_edit_nothing" and len(items) == 1 and items[0]["kind"] == "library" \
                and (file := await run_off_loop(_from_library, state.get("_user_id"), items[0])) is not None:
            await _keep(ctx, file)
            name = f"\"{file['name']}\" ({clock(file['duration_seconds'])})"
            number = f" is Audio {file['audio_n']} of this chat." if file.get("audio_n") else " is in your Media."
            yield ActionResult(ok=True, noop=True, text=await localize_reply(state, name + number))
            return
        fields = getattr(exc, "fields", None) or {}
        logger.warning("[GRAPH:v2] audio edit failed: %s", code, exc_info=not hasattr(exc, "status_code"))
        text = FAILED.get(code, OTHER)
        if code == "audio_range_invalid" and fields.get("part") and fields.get("seconds"):
            text = (f"{names[min(len(names), int(fields['part'])) - 1]} is {clock(fields['seconds'])} long: pick a "
                    "range inside it.")
        yield ActionResult(ok=False, noop=True, code=code or "failed", text=await localize_reply(state, text))
        return
    await _keep(ctx, file)
    logger.info("[GRAPH:v2] audio edit: %d part(s) -> Audio %s, %.2f s", len(items), file.get("audio_n"),
                file["duration_seconds"])
    yield ActionResult(ok=True, noop=True, text=await localize_reply(state, line(
        file["name"], file.get("audio_n"), file["duration_seconds"], file["duplicate"])))


__all__ = ["HINTS", "check", "line", "ref_errors", "run_audio", "with_saved"]
