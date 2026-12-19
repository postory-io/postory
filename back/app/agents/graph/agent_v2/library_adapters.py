"""The media library from the chat: the ``library`` action onto the Media page's
operations' own bodies (``mcp/media_manage_ops``: ``save_folder``, ``delete_folder``, ``update_files``,
``update_settings``, ``settings_body``) as the user's own chat (``account_data.chat_caller``: in-app, never a
REST caller), never a second implementation. Each change is a ``settings_change`` card
(``services/media_setting_changes``: its line, its Undo), worded by ``manage_finalize`` as a settings op's.

* ``save_file`` — files a connector made or linked, by their refs (``library_save_file``).
* ``save_photos`` — chat photos into the library, no post: the chat's own Save to library
  (``chat_attachments.library.save_to_library``, kept in the library), then filed by ``update_files`` into the
  folder named, else a new file into the default folder (a photo already in the library stays where it is).
* A folder an earlier ``save_folder`` of the batch made is named ``"$N"`` (:data:`FOLDERS_KEY`).
* ("…"): the chat never deletes a
  library file nor sets what deletes one. ``media_manage_ops.may_delete`` is false for this caller, so a shorter
  period and a keep taken off a file then due are refused there, nothing changed; ``delete_files`` deletes
  nothing. Each such answer gives the Media settings link (``media_settings_url``): only the user does it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import LibraryAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

#: ``{"turn", "made": {"<action number>": folder id}}``: the folders this turn's ``save_folder`` actions made.
FOLDERS_KEY = "_v2_made_folders"
_REF = re.compile(r"^\$(\d{1,2})$")

DELETE_LINE = ("Only you can delete library files or shorten how long they're kept, in Media settings: {url} — "
               "nothing was changed.")
SHORTER_LINE = ("A shorter auto-delete period deletes files for good at the next cleanup, so only you can set it, "
                "in Media settings: {url} — nothing was changed.")
KEEP_OFF_LINE = ("Taking those files off keep would delete them at the next cleanup, so only you can do that, in "
                 "Media settings: {url} — nothing was changed.")
#: A refusal of the operations by its code, in the chat's words.
REFUSALS = {
    "media_folder_not_found": "That folder isn't in your media library.",
    "media_folder_ambiguous": "Two of your folders have that name: which one?",
    "media_folder_exists": "A folder with that name is there already.",
    "media_not_found": "That file isn't in your media library.",
    "media_move_file_not_found": "That file isn't in your media library.",
    "media_reorder_file_not_found": "That file isn't in your media library.",
}
PERIODS_LINE = ("Auto-delete periods take these values: files on drafts and files no post holds 7, 30 or 90 days, "
                "library files 30, 90, 180 or 365 days, or never.")
NO_FOLDER_LINE = "That folder wasn't made, so nothing was changed."
FAILED_LINE = "Your media library couldn't be changed just now."


async def _said(state: Any, text: str) -> str:
    from app.agents.graph.reply_language import localize_reply

    return await localize_reply(state, text) if text else ""


def _url() -> str:
    from app.mcp.media_manage_ops import media_settings_url

    return media_settings_url()


def refusal_line(exc: Any) -> str:
    """An operation's refusal (``McpFailure``) said to the user, by its code and field."""
    code, fields = getattr(exc, "code", ""), getattr(exc, "fields", None) or {}
    if code == "media_delete_in_app":
        return (SHORTER_LINE if fields.get("shortened") else KEEP_OFF_LINE).format(url=_url())
    if code == "invalid_argument" and fields.get("field") == "retention":
        return PERIODS_LINE
    return REFUSALS.get(code) or getattr(exc, "message", "") or FAILED_LINE


# --------------------------------------------------------------------------- #
# "$N": a folder an earlier save_folder of the batch made
# --------------------------------------------------------------------------- #
def _turn(ctx: Any) -> str:
    from app.agents.graph.agent_v2.apply_tool import turn_id

    return turn_id(ctx.state, getattr(ctx, "invocation_id", None))


def folder_ref(value: Any) -> Optional[int]:
    found = _REF.match(str(value or "").strip())
    return int(found.group(1)) if found else None


def _made(ctx: Any) -> dict:
    kept = ctx.state.get(FOLDERS_KEY)
    return dict(kept.get("made") or {}) if isinstance(kept, dict) and kept.get("turn") == _turn(ctx) else {}


def _keep_made(ctx: Any, folder_id: str) -> None:
    from app.agents.graph.agent_v2.choice_adapters import _action_number

    made = _made(ctx)
    if (n := _action_number(ctx.state)) is not None:
        made[n] = folder_id
    ctx.state[FOLDERS_KEY] = {"turn": _turn(ctx), "made": made}


def _folder(ctx: Any, value: str) -> tuple[Optional[str], bool]:
    """``(the folder an action field names, ok)``: an id or ``root`` as given, ``"$N"`` the folder that action
    made this turn (not ok when it made none); None for an empty field."""
    value = (value or "").strip()
    if not value:
        return None, True
    n = folder_ref(value)
    if n is None:
        return value, True
    made = _made(ctx).get(str(n))
    return made, made is not None


# --------------------------------------------------------------------------- #
# The operations, on one worker thread each
# --------------------------------------------------------------------------- #
def _folders(user_id: Any) -> dict:
    """``{folder id: {id, name, parent_id?}}`` of the user's folders."""
    from app.database import SessionLocal
    from app.mcp.media_library_ops import folder_item, folders_by_id

    db = SessionLocal()
    try:
        return {str(k): folder_item(f) for k, f in folders_by_id(db, uuid.UUID(str(user_id))).items()}
    finally:
        db.close()


def _uuids(values: list[str]) -> Optional[list[uuid.UUID]]:
    try:
        return [uuid.UUID(str(v).strip()) for v in values]
    except (TypeError, ValueError):
        return None


def save_folder(caller: Any, name: str, folder: Optional[str], parent: Optional[str]) -> tuple[Optional[dict], str]:
    """``(card setting, line)``: a folder made, or ``folder`` renamed to ``name``."""
    from app.mcp import media_manage_ops as ops
    from app.services import media_setting_changes as cards

    known = _folders(caller.user_id)
    if folder:
        before = known.get(folder, {}).get("name")
        answer = ops.save_folder(caller, {"name": name, "folder": folder})
        if before is not None and answer["folder"]["name"] == before:
            return None, f"The folder is called {before} already."
        return cards.folder_renamed(answer, before or ""), ""
    answer = ops.save_folder(caller, {"name": name, "parent": parent})
    if answer.get("already_exists"):
        return {"existing": answer["folder"]["id"]}, f"You have the folder {answer['folder']['name']} already."
    parent_name = known.get(str(answer["folder"].get("parent_id")), {}).get("name")
    return cards.folder_made(answer, parent_name), ""


def update_files(caller: Any, action: LibraryAction, folder: Optional[str]) -> tuple[Optional[dict], str]:
    from app.database import SessionLocal
    from app.mcp import media_manage_ops as ops
    from app.mcp.media_library_ops import asset_item, folders_by_id
    from app.models.media_asset import MediaAsset
    from app.services import media_setting_changes as cards

    ids = _uuids(action.files)
    anchor = _uuids([a for a in (action.before, action.after) if a.strip()])
    if not ids or anchor is None:
        return None, REFUSALS["media_not_found"]
    db = SessionLocal()
    try:  # the files as they are, for the card's Before and its Undo
        rows = {a.id: a for a in db.query(MediaAsset).filter(
            MediaAsset.id.in_(ids + anchor), MediaAsset.user_id == caller.user_id, MediaAsset.deleted_at.is_(None))}
        named = folders_by_id(db, caller.user_id)
        before = [asset_item(rows[i], 0, named) for i in ids if i in rows]
        anchor_name = rows[anchor[0]].file_name if anchor and anchor[0] in rows else ""
    finally:
        db.close()
    params: dict = {"asset_ids": ids, "folder": folder, "keep_in_library": action.keep_in_library,
                    "before": anchor[0] if action.before.strip() and anchor else None,
                    "after": anchor[0] if action.after.strip() and not action.before.strip() and anchor else None}
    if action.alt_text is not None:
        params["alt_text"] = action.alt_text
    if action.name.strip():
        params["file_name"] = action.name.strip()[:255]
    answer = ops.update_files(caller, params)
    if not answer["changed"]:  # a rename to the name it has
        return None, "Your library files are like that already."
    placement = "before" if params["before"] else "after" if params["after"] else ""
    return cards.files_changed(before, answer, placement, anchor_name), ""


def update_settings(caller: Any, action: LibraryAction, folder: Optional[str]) -> tuple[Optional[dict], str]:
    from app.database import SessionLocal
    from app.mcp import media_manage_ops as ops
    from app.mcp.drafts_ops import caller_user
    from app.services import media_setting_changes as cards

    db = SessionLocal()
    try:
        before = ops.settings_body(db, caller_user(db, caller))
    finally:
        db.close()
    retention = {k: v for k, v in (("drafts", action.drafts_days), ("published", action.published_days),
                                   ("library", action.library_days)) if v is not None}
    answer = ops.update_settings(caller, {"default_folder": folder, "retention": retention or None})
    if not answer.get("changed"):
        return None, "Your Media settings are like that already."
    return cards.settings_changed(before, answer), ""


def save_photos(caller: Any, state: dict, numbers: list[int], folder: Optional[str]) -> tuple[Optional[dict], str]:
    """Chat photos into the library (module docstring): ``(card setting, the lines of what could not)``."""
    from fastapi import HTTPException

    from app.agents.graph.pipeline.post_photos import chosen_photos
    from app.database import SessionLocal
    from app.mcp import media_manage_ops as ops
    from app.mcp.media_library_ops import asset_item, folders_by_id, resolve_folder
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.user import User
    from app.services import media_library, media_setting_changes as cards
    from app.services.chat_attachments.library import save_to_library
    from app.services.plan_limits._core import LimitExceeded

    chosen, missing = chosen_photos(state, numbers)
    lines = [f"There is no photo {n} in this chat (deleted, expired or never sent)." for n in missing]
    put: list[tuple[int, uuid.UUID, bool, Optional[str]]] = []  # (photo number, file, kept before, folder to file it in)
    db = SessionLocal()
    try:
        user = db.get(User, caller.user_id)
        if folder:  # checked before the first save: a folder that is not theirs saves nothing
            resolve_folder(db, user.id, folder)
        # A pasted photo is linked to a library file at upload, not kept (``link_chat_file``): save_to_library's
        # ``duplicate`` is true for it too. "In the library already" is a file the user kept before this save.
        unkept = {i for (i,) in db.query(MediaAsset.id).filter(
            MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None), MediaAsset.keep_in_library.is_(False))}
        for n, photo_id in chosen:
            row = db.query(ChatAttachment).filter(
                ChatAttachment.id == uuid.UUID(photo_id), ChatAttachment.user_id == user.id,
                ChatAttachment.status == "uploaded").first()
            if row is None:
                lines.append(f"There is no photo {n} in this chat (deleted, expired or never sent).")
                continue
            if str(row.mime_type).startswith("video/"):
                lines.append(f"Photo {n} is a video: put it on a post and save it from there.")
                continue
            try:
                asset, duplicate = save_to_library(db, user, row.id)
            except (LimitExceeded, HTTPException) as exc:
                db.rollback()
                if isinstance(exc, HTTPException) and exc.status_code == 404:
                    lines.append(f"There is no photo {n} in this chat (deleted, expired or never sent).")
                    continue
                lines.append("Your media library is full: free room on the Media page to save more.")
                break
            already = duplicate and asset.id not in unkept
            target = folder
            if target is None and not already:
                default = media_library.default_folder_id(db, user)
                target = str(default) if default is not None else None
            put.append((n, asset.id, already, target))
    finally:
        db.close()  # nothing held open across the operations' own sessions below
    filed = {asset_id: ops.update_files(caller, {"asset_ids": [asset_id], "folder": target})["assets"][0]
             for _, asset_id, _, target in put if target is not None}
    db = SessionLocal()
    try:
        named = folders_by_id(db, caller.user_id)
        saved = [{"n": n, "already": already,
                  "asset": filed.get(asset_id) or asset_item(db.get(MediaAsset, asset_id), 0, named)}
                 for n, asset_id, already, _ in put]
    finally:
        db.close()
    return (cards.photos_saved(saved) if saved else None), " ".join(lines)


# --------------------------------------------------------------------------- #
# The action
# --------------------------------------------------------------------------- #
def _run(caller: Any, state: dict, action: LibraryAction, refs: dict) -> tuple[Optional[dict], str]:
    from app.mcp import media_manage_ops as ops
    from app.mcp.errors import McpFailure
    from app.services import media_setting_changes as cards

    try:
        if action.op == "save_folder":
            return save_folder(caller, action.name.strip(), refs["folder"], refs["parent"])
        if action.op == "delete_folder":
            return cards.folder_deleted(ops.delete_folder(caller, {"folder": refs["folder"] or ""})), ""
        if action.op == "update_files":
            return update_files(caller, action, refs["folder"])
        if action.op == "settings":
            return update_settings(caller, action, refs["default_folder"])
        return save_photos(caller, state, list(action.photos), refs["folder"])
    except McpFailure as exc:
        logger.info("[GRAPH:v2] library %s refused: %s", action.op, exc.code)
        return None, refusal_line(exc)


async def run_library(ctx: Any, action: LibraryAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.agent_v2.account_settings_adapters import _card_reply
    from app.agents.tools.account_data import chat_caller

    state = ctx.state
    if action.op == "delete_files":
        yield ActionResult(ok=False, noop=True, text=await _said(state, DELETE_LINE.format(url=_url())),
                           code="delete_in_app")
        return
    caller = chat_caller(state)
    if caller is None:
        yield ActionResult(ok=False, noop=True, text=await _said(state, FAILED_LINE), code="no_user")
        return
    refs = {}
    for field in ("folder", "parent", "default_folder"):
        refs[field], ok = _folder(ctx, getattr(action, field))
        if not ok:
            yield ActionResult(ok=False, noop=True, text=await _said(state, NO_FOLDER_LINE), code="no_folder")
            return
    if action.op == "save_file":
        from app.agents.graph.agent_v2.library_save_file import run_save_file

        async for item in run_save_file(ctx, action, refs["folder"]):
            yield item
        return
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    try:
        setting, line = await asyncio.to_thread(_run, caller, snapshot, action, refs)
    except Exception:
        logger.exception("[GRAPH:v2] library %s failed", action.op)
        yield ActionResult(ok=False, noop=True, text=await _said(state, FAILED_LINE), code="failed")
        return
    if setting and setting.get("existing"):  # a folder of that name already there: it is the one made
        _keep_made(ctx, setting["existing"])
        yield ActionResult(ok=True, noop=True, text=await _said(state, line))
        return
    if setting and setting.get("media_op") == "folder_made":
        _keep_made(ctx, setting["folder_id"])
    logger.info("[GRAPH:v2] library %s: %s", action.op, setting.get("media_op") if setting else line[:80])
    if not setting:
        yield ActionResult(ok=False, noop=True, text=await _said(state, line), code="refused")
        return
    async for item in _card_reply(ctx, setting, failure=line):
        if isinstance(item, ActionResult):
            item.ok, item.code = True, ""
        yield item


__all__ = ["DELETE_LINE", "FOLDERS_KEY", "KEEP_OFF_LINE", "SHORTER_LINE", "folder_ref", "refusal_line",
           "run_library", "save_folder", "save_photos", "update_files", "update_settings"]
