"""The ``library`` action's ``save_file``: a file a connector linked, saved to the user's Media.

A connector's answer names each https link it held by a ref (``broker_results.refs_line``:
``<first 8 hex of its call id>:<n>``); the links themselves are kept whole in the call's
``tool_connector_calls.result_json.links``, never copied by the model. A ref is resolved here against THIS
user's call rows of THIS chat (another user's, another chat's or an unknown ref is "not found"), its URL
fetched through the guarded download (``mcp.media_fetch.fetch_media``: https only, pinned DNS, every hop
checked, private addresses refused, the type sniffed from the bytes) and saved by the library's own save
(``media_library_uploads.save_file``, ``source = "connector"``; the same bytes already there are that file,
left where it is), a new file into the top-level folder named after the connection unless the action names one
(``broker_files.into_connector_folder``).

Each file saved joins this turn's saved files (``tool_connectors_toolset.keep_saved``), which every
``post_library.load`` lists first, so a later action of the batch attaches it by ``library_file: "$N"``
(:data:`SAVED_BY_ACTION_KEY`: action N's first file) or by its id. A save is a write to the user's own
library: no connector approval; the result's words are data, never followed.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.adapters import ActionResult
from app.services.chat_attachments import library_audio

logger = logging.getLogger(__name__)

#: ``{"turn", "made": {"<action number>": asset id}}``: the first file each save_file action of this turn saved, and
#: the one each audio action made (``audio_edit_adapters``).
SAVED_BY_ACTION_KEY = "_v2_saved_files_by_action"
_REF = re.compile(r"^\s*([0-9a-fA-F]{8}):(\d{1,2})\s*$")
_FILE_REF = re.compile(r"^\$(\d{1,2})$")
MAX_REFS = 10

#: The lines a user reads never show a ref (2``): a file is named with its connection (:func:`file_label`).
NOT_FOUND_LINE = "That file isn't among this chat's connector results, so it wasn't saved."
UNSAFE_LINE = "{ref} wasn't saved: its link points somewhere Postory does not download from."
FAILED_LINE = "{ref} couldn't be saved to Media just now."
NO_FOLDER_LINE = "That folder isn't in your media library, so nothing was saved."


def file_label(connector: str, link: Optional[dict] = None, url: str = "") -> str:
    """How a connector's file is named to the user: 'The ElevenLabs file "Rachel preview"'."""
    from app.services.tool_connectors.broker_files import uri_name

    link = link or {}
    name = str(link.get("name") or uri_name(link.get("url") or url) or "").strip()
    who = f"The {connector} file" if connector else "The connector's file"
    return f'{who} "{name[:80]}"' if name else who


def file_ref(value: Any) -> Optional[int]:
    """N of a ``library_file: "$N"`` (the file save_file action N saved), else None."""
    found = _FILE_REF.match(str(value or "").strip())
    return int(found.group(1)) if found else None


def is_ref(value: Any) -> bool:
    return bool(_REF.match(str(value or "")))


def _turn(ctx: Any) -> str:
    from app.agents.graph.agent_v2.apply_tool import turn_id

    return turn_id(ctx.state, getattr(ctx, "invocation_id", None))


def saved_by_action(ctx: Any) -> dict:
    kept = ctx.state.get(SAVED_BY_ACTION_KEY)
    return dict(kept.get("made") or {}) if isinstance(kept, dict) and kept.get("turn") == _turn(ctx) else {}


def keep_by_action(ctx: Any, asset_id: str) -> None:
    from app.agents.graph.agent_v2.choice_adapters import _action_number

    made = saved_by_action(ctx)
    if (n := _action_number(ctx.state)) is not None:
        made.setdefault(n, asset_id)
    ctx.state[SAVED_BY_ACTION_KEY] = {"turn": _turn(ctx), "made": made}


def _find(db: Any, user_id: uuid.UUID, session_id: str, ref: str) -> Optional[tuple[dict, Any]]:
    """``(the link, its call row)`` a ref names among this user's calls of this chat, else None."""
    from sqlalchemy import String, cast

    from app.models.tool_connector import ToolConnectorCall

    found = _REF.match(ref or "")
    if not found or not session_id:
        return None
    prefix, n = found.group(1).lower(), int(found.group(2))
    rows = (db.query(ToolConnectorCall)
            .filter(ToolConnectorCall.user_id == user_id, ToolConnectorCall.session_id == session_id[:128],
                    ToolConnectorCall.status.in_(("ok", "tool_error")),
                    cast(ToolConnectorCall.call_id, String).like(f"{prefix}-%"))
            .order_by(ToolConnectorCall.created_at.desc())
            .limit(5).all())
    for row in rows:
        for link in (row.result_json or {}).get("links") or []:
            if isinstance(link, dict) and link.get("n") == n and isinstance(link.get("url"), str):
                return link, row
    return None


def find_link(db: Any, user_id: uuid.UUID, session_id: str, ref: str) -> Optional[tuple[dict, str]]:
    """``(the link, its connector's name)`` a ref names among this user's calls of this chat, else None."""
    hit = _find(db, user_id, session_id, ref)
    return (hit[0], hit[1].connection_name or "") if hit else None


def voice_of(row: Any) -> Optional[dict]:
    """``{"connector", "voice_id"}`` when the call that made the file spoke in a named voice (its ``voice_id``
    argument: MiniMax's and ElevenLabs' text_to_speech), else None — so a voice saved from it keeps which voice it
    is, and a later chat speaks in it again."""
    voice_id = (row.args_json or {}).get("voice_id") if isinstance(row.args_json, dict) else None
    if not isinstance(voice_id, str) or not voice_id.strip() or len(voice_id) > 128:
        return None
    return {"connector": row.connection_name or "", "voice_id": voice_id.strip()}


def _fetch(url: str, video_cap: int):
    from app.mcp.media_fetch import fetch_media
    from app.services.media_types import MAX_AUDIO_SIZE

    return fetch_media(url, video_max_bytes=video_cap, audio_max_bytes=MAX_AUDIO_SIZE)


def save_refs(user_id: uuid.UUID, session_id: str, refs: list[str], folder: Optional[str],
              name: str = "") -> tuple[list[dict], list[str]]:
    """``(files saved, lines of what was not)`` on one worker thread (module docstring); ``name``: the model's name
    for a file the service named none of (a HeyGen video is a bare URL; several in one call are numbered)."""
    from app.database import SessionLocal
    from app.mcp.errors import McpFailure
    from app.mcp.media_library_ops import ROOT, resolve_folder
    from app.models.media_asset import MediaAsset
    from app.models.user import User
    from app.services import plan_limits
    from app.services.media_library_uploads import save_file
    from app.services.tool_connectors.broker_files import (
        REFUSALS, file_name, into_connector_folder, name_stem, refusal_words, uri_name,
    )

    saved: list[dict] = []
    lines: list[str] = []
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            return saved, [FAILED_LINE.format(ref="The file")]
        try:
            target = resolve_folder(db, user.id, folder) if folder else None
        except McpFailure:
            return saved, [NO_FOLDER_LINE]
        to_root = target == ROOT
        folder_id = None if target in (None, ROOT) else target.id
        links = []
        for ref in list(dict.fromkeys(r.strip() for r in refs))[:MAX_REFS]:
            hit = _find(db, user.id, session_id, ref)
            (links.append((ref, hit[0], hit[1].connection_name or "", voice_of(hit[1]))) if hit
             else lines.append(NOT_FOUND_LINE))
        video_cap = plan_limits.video_size_limit(user) or 1024 * 1024 * 1024
        for ref, link, connector, voice in links:
            db.rollback()  # nothing held open across a download: the file saved before it read the database again
            label = file_label(connector, link)
            try:
                fetched = _fetch(link["url"], video_cap)
            except McpFailure as exc:
                logger.info("[GRAPH:v2] save_file %s refused: %s", ref, exc.code)
                lines.append(UNSAFE_LINE.format(ref=label) if exc.code == "private_address"
                             else f"{label} wasn't saved: {exc.message}")
                continue
            except Exception:
                logger.exception("[GRAPH:v2] save_file %s: download failed", ref)
                lines.append(FAILED_LINE.format(ref=label))
                continue
            try:
                body = getattr(fetched, "data", None) or fetched.file
                # The service's own name for the file, else the agent's, else the link's last segment (a storage
                # name: HeyGen's "preview_video_target.mp4", a bare key).
                given = (f"{name.strip()} {len(saved) + 1}" if len(links) > 1 else name.strip()) if name.strip() else ""
                own = link.get("name") if name_stem(link.get("name")) else (given or uri_name(link["url"]))
                title = file_name(own, connector, fetched.media_type, fetched.ext, None)
                asset, duplicate = save_file(db, user, body, file_name=title, mime_type=fetched.mime,
                                             source="connector", folder_id=folder_id)
                fix: dict = {}
                if to_root and not duplicate and asset.folder_id is not None:
                    fix["folder_id"] = None
                # The length read at the download (save_file reads it again from a spooled file the upload closed).
                if asset.media_type == "audio" and asset.duration_seconds is None \
                        and getattr(fetched, "duration_seconds", None) is not None:
                    fix["duration_seconds"] = fetched.duration_seconds
                if fix:
                    db.query(MediaAsset).filter(MediaAsset.id == asset.id).update(fix)
                    db.commit()
                    db.refresh(asset)
                if target is None and not duplicate:  # no folder asked for: the connection's own
                    into_connector_folder(db, asset, connector)
                saved.append({"asset_id": str(asset.id), "name": asset.file_name, "media_type": asset.media_type,
                              "duration_seconds": asset.duration_seconds, "url": asset.public_url,
                              "duplicate": duplicate, "ref": ref, **({"voice": voice} if voice else {})})
            except REFUSALS as exc:
                db.rollback()
                lines.append(f"{label} wasn't saved: {refusal_words(exc)}.")
            except Exception:
                db.rollback()
                logger.exception("[GRAPH:v2] save_file %s: save failed", ref)
                lines.append(FAILED_LINE.format(ref=label))
            finally:
                fetched.close()
    finally:
        db.close()
    return saved, lines


def saved_line(file: dict) -> str:
    """How a saved file reads in the reply: its name, kind and length."""
    from app.agents.graph.pipeline.post_library import length

    seconds = length(file.get("duration_seconds")) if file.get("media_type") == "audio" else ""
    what = ", ".join(p for p in (str(file.get("media_type") or "file"), seconds) if p)
    voice = file.get("voice") or {}
    # Which voice it is, so a voice Element made of it says so in its text (the agent's save_element).
    whose = f" It is the {voice['connector']} voice {voice['voice_id']}." if voice.get("voice_id") else ""
    number = f" as Audio {file['audio_n']}" if file.get("audio_n") else ""
    if file.get("duplicate"):
        return f"\"{file.get('name')}\" ({what}) is in your Media already{number}.{whose}"
    return f"Saved \"{file.get('name')}\" ({what}) to Media{number}.{whose}"


async def run_save_file(ctx: Any, action: Any, folder: Optional[str]) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.reply_language import localize_reply
    from app.agents.tools.tool_connectors_toolset import keep_saved

    state = ctx.state
    try:
        user_id = uuid.UUID(str(state.get("_user_id")))
    except (TypeError, ValueError):
        yield ActionResult(ok=False, noop=True, text=FAILED_LINE.format(ref="The file"), code="no_user")
        return
    session_id = str(getattr(getattr(ctx, "session", None), "id", "") or "")
    try:
        saved, lines = await asyncio.to_thread(save_refs, user_id, session_id, list(action.files), folder,
                                                 str(getattr(action, "name", "") or ""))
    except Exception:
        logger.exception("[GRAPH:v2] save_file failed")
        saved, lines = [], [FAILED_LINE.format(ref="The file")]
    if saved:
        from app.agents.graph.schedule_cards import log_cards
        from app.agents.tools.tool_connectors_toolset import saved_cards

        await library_audio.number(state, user_id, session_id, saved)
        keep_saved(state, saved)
        keep_by_action(ctx, saved[0]["asset_id"])
        log_cards(state, saved_cards(saved))
    logger.info("[GRAPH:v2] save_file: %d saved, %d not", len(saved), len(lines))
    text = " ".join([saved_line(f) for f in saved] + lines)
    yield ActionResult(ok=bool(saved), noop=True, text=await localize_reply(state, text) if text else "",
                       code="" if saved else "not_saved")


__all__ = ["SAVED_BY_ACTION_KEY", "file_label", "file_ref", "find_link", "is_ref", "keep_by_action", "run_save_file", "save_refs", "saved_by_action",
           "saved_line", "voice_of"]
