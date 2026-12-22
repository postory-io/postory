"""A library file as this chat's "Audio N" or "Video N": a song a connector made or an edit of
one, named by its number in the next message ("cut 10-20 s of Audio 3", "put Audio 3 on Video 1") as one the user sent.

Every way an audio reaches Media from a chat numbers it here: an edit (``audio_edit_adapters``), a connector's file
saved by the agent (``library_save_file``), by the call itself or after its Approve (``tool_connectors_toolset``,
``connector_approval``), and by the user's own click (``routes/sessions_tool_sources``). A file that has a live number
keeps it: a second save of the same song is the same Audio N.

* :func:`number` — in a running turn: the files' rows linked and bound off the loop, then put on the state's registry;
* :func:`number_outside` — the same from a route, under the chat's edit lease;
* :func:`number_videos` — the library videos a ``video`` action names by their ids, in a running turn.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from app.services.chat_attachments import registry

logger = logging.getLogger(__name__)


def _numbered(state: Any, asset_id: str, kind: str = registry.AUDIO) -> Optional[dict]:
    """The chat's live audio (or video) that is this Media file, or None."""
    removed = registry.removed_ids(state)
    return next((e for e in registry.registry(state)
                 if registry.kind(e) == kind and str(e.get("source_asset_id")) == asset_id
                 and str(e["id"]) not in removed and not registry.expired(e)), None)


def _link(user_id: Any, session_id: str, asset_ids: list[str], kind: str = registry.AUDIO) -> list:
    """Each file linked to the chat, its row as ``bind`` hands it back; one that is gone, another user's or of
    another kind is left out."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments.binding import bind
    from app.services.chat_attachments.library import from_library
    from app.services.media_library import owned_asset

    out = []
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        for asset_id in asset_ids if user is not None else []:
            try:
                asset = owned_asset(db, user.id, uuid.UUID(asset_id))
                if asset.media_type != kind:
                    continue
                name = asset.file_name
                row = from_library(db, user, uuid.UUID(asset_id), audio=True)
                bound = bind(db, user.id, session_id, [row.id])
                for linked in bound:
                    linked.media_name = name  # a video too: the user never saw it get its number, so it is said
                out += bound
            except HTTPException as exc:  # deleted in the meantime: the file has no number, the turn goes on
                db.rollback()
                logger.info("chat %s %s not numbered: %s", kind, asset_id, getattr(exc, "code", exc.status_code))
    finally:
        db.close()
    return out


def _late(user_id: Any, session_id: str, state: dict) -> dict:
    """What a drawn image no turn numbered yet adds: it keeps the number the chat shows it with."""
    from app.database import SessionLocal
    from app.services.images.chat_turn import late

    db = SessionLocal()
    try:
        return late(db, uuid.UUID(str(user_id)), session_id, state).delta(state)
    finally:
        db.close()


def _wanted(state: Any, files: list[dict]) -> list[str]:
    audios = [str(f["asset_id"]) for f in files if f.get("media_type") == "audio" and f.get("asset_id")]
    return [a for a in dict.fromkeys(audios) if _numbered(state, a) is None]


def _entries(state: Any, rows: list, kind: str = registry.AUDIO) -> list[dict]:
    """The registry with ``rows`` numbered after its files; one another call numbered meanwhile keeps that number."""
    from app.services.chat_attachments.binding import turn_photos_delta

    fresh = [r for r in rows if _numbered(state, str(r.source_asset_id), kind) is None]
    delta = turn_photos_delta(state, [], None, bases=[(r, "") for r in fresh])
    return delta.get(registry.REGISTRY_KEY) or registry.registry(state)


def _keep(state: Any, rows: list, kind: str = registry.AUDIO) -> None:
    """The rows on a running turn's registry: one step with no await, the list grown in place, so two calls of one
    model answer share it (``user_settings_adapters._number``)."""
    held, entries = state.get(registry.REGISTRY_KEY), _entries(state, rows, kind)
    if isinstance(held, list):
        held[:] = entries
        entries = held
    state[registry.REGISTRY_KEY] = entries


def _mark(state: Any, files: list[dict]) -> None:
    for f in files:
        entry = _numbered(state, str(f.get("asset_id"))) if f.get("media_type") == "audio" else None
        if entry is not None:
            f["audio_n"] = int(entry["n"])


async def number(state: Any, user_id: Any, session_id: str, files: Any) -> None:
    """Each audio of ``files`` (``{asset_id, media_type, …}``, changed in place) gets its ``audio_n``. Never raises: a
    file without a number is still saved."""
    from app.services.loop_safe_locks import run_off_loop

    files = [f for f in files if isinstance(f, dict)] if isinstance(files, list) else []
    try:
        if wanted := _wanted(state, files):
            _keep(state, await run_off_loop(_link, user_id, str(session_id), wanted))
        _mark(state, files)
    except Exception:  # noqa: BLE001 - the file is in Media either way
        logger.exception("chat audio not numbered")


async def number_videos(state: Any, user_id: Any, session_id: str, asset_ids: list[str]) -> dict[str, int]:
    """``{library file id: its Video N}``: each of the user's library videos in the chat, numbered now when it had no
    live number. An id that is no video of theirs is left out."""
    from app.services.loop_safe_locks import run_off_loop

    ids = list(dict.fromkeys(asset_ids))
    if wanted := [a for a in ids if _numbered(state, a, registry.VIDEO) is None]:
        _keep(state, await run_off_loop(_link, user_id, str(session_id), wanted, registry.VIDEO), registry.VIDEO)
    found = {a: _numbered(state, a, registry.VIDEO) for a in ids}
    return {a: int(e["n"]) for a, e in found.items() if e is not None}


async def number_outside(user_id: Any, session_id: str, file: dict) -> None:
    """:func:`number` for a file the user saved by a click, written to the chat itself. While a turn runs the chat is
    held: the file stays without a number."""
    from app.services.adk_session import get_session, update_session_state
    from app.services.loop_safe_locks import run_off_loop
    from app.services.session_edit_lease import async_session_edit_lease

    if file.get("media_type") != "audio":
        return
    try:
        async with async_session_edit_lease(user_id, session_id) as token:
            session = await get_session(user_id, session_id, with_events=False)
            state = dict(session.state or {}) if session is not None else None
            if state is None:
                return
            if wanted := _wanted(state, [file]):
                late = await run_off_loop(_late, user_id, session_id, state)
                rows = await run_off_loop(_link, user_id, session_id, wanted)
                state = {**state, **late}
                state[registry.REGISTRY_KEY] = _entries(state, rows)
                saved = await update_session_state(
                    user_id, session_id, {**late, registry.REGISTRY_KEY: state[registry.REGISTRY_KEY]},
                    with_events=False, edit_lease_token=token)
                if saved is None:
                    return
            _mark(state, [file])
    except Exception:  # noqa: BLE001 - a running turn holds the chat, or it is gone: the file is in Media either way
        logger.info("chat audio saved by a click not numbered", exc_info=True)


def said(files: Any) -> str:
    """What the agent is told of the numbers: ``"a.mp3" is Audio 3 of this chat.``; '' with none."""
    return " ".join(f"\"{f.get('name')}\" is Audio {f['audio_n']} of this chat." for f in files or []
                    if isinstance(f, dict) and f.get("audio_n"))


__all__ = ["number", "number_outside", "number_videos", "said"]
