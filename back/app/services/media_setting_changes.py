"""The media-library changes the chat makes: each one a ``settings_change``
card (``what: "media"``, ``schemas.session.SettingChange``) built from the Media page's operations' own
answers (``mcp/media_manage_ops``), its reply line (:func:`media_line`, worded by ``manage_finalize``) and its
Undo (:func:`undo_media`, from ``settings_changes.undo``).

``media_op`` names the change: ``folder_made`` · ``folder_renamed`` · ``folder_deleted`` · ``files`` (moved,
ordered, kept, renamed, alt) · ``settings`` (default folder, auto-delete periods) · ``photos_saved`` (chat photos put in
the library). An Undo puts back exactly what was there, only while the library still holds what the change
wrote (``changed`` otherwise):

* a new folder is deleted again while it is still empty (as a new skill's Undo deletes it);
* a rename is renamed back; files go back to their folders, their names, keep and alt as they were — a keep taken
  off again runs ``update_files``' own check, so it is refused where the cleanup would then delete the file
  at once;
* the default folder and the periods are set back; a period set back shorter only while it deletes nothing
  now (``media_retention.eligible``), else the user sets it in Media settings, where they see what goes.

A before-state deleted since (the folder, a file, a folder files go back to, the earlier default folder) is
``gone``: a 409 naming the Media page or Media settings, checked before any write, nothing half-applied.

No Undo (``undoable: false``): a folder deleted (its files' folders are not kept), files only ordered, and
photos saved (taking a file out of the library is a delete, the user's own act).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.user import User

GENERAL = "General"
#: Days said plainly.
_PERIOD_NAMES = {"drafts": "files on drafts", "published": "files no post holds", "library": "library files"}
_CHANGED = "It was changed since — edit it on the Media page."


def _page_url() -> str:
    from app.mcp import links

    return links.media_library_url()


def _settings_url() -> str:
    from app.mcp.media_manage_ops import media_settings_url

    return media_settings_url()


def _gone(what: str, then: str, url: str):
    """An Undo whose before-state is gone (a folder or file deleted since): a 409 in plain words with the page
    where the user does it, nothing changed."""
    return _refused("gone", f"{what} was deleted since, so nothing was changed — {then}: {url}")


def _refused(code: str, message: str):
    from app.services.settings_changes import SettingRefused

    return SettingRefused(code, message)


def days_text(days: int) -> str:
    return "never" if not days else f"after {days} days"


def folder_name(folder: Optional[dict]) -> str:
    return str((folder or {}).get("name") or GENERAL)


# --------------------------------------------------------------------------- #
# The cards
# --------------------------------------------------------------------------- #
def folder_made(answer: dict, parent: Optional[str] = None) -> dict:
    folder = answer["folder"]
    return {"what": "media", "media_op": "folder_made", "name": folder["name"], "undoable": True,
            "folder_id": folder["id"], "after_name": folder["name"],
            "after_text": f"{parent} / {folder['name']}" if parent else folder["name"]}


def folder_renamed(answer: dict, before_name: str) -> dict:
    folder = answer["folder"]
    return {"what": "media", "media_op": "folder_renamed", "name": folder["name"], "undoable": True,
            "folder_id": folder["id"], "before_name": before_name, "after_name": folder["name"],
            "before_text": before_name, "after_text": folder["name"]}


def folder_deleted(answer: dict) -> dict:
    moved, inside = int(answer.get("files_moved") or 0), int(answer.get("folders_deleted") or 1) - 1
    text = f"{moved} file{'s' if moved != 1 else ''} moved to {GENERAL}"
    if inside:
        text += f"; {inside} folder{'s' if inside != 1 else ''} inside it deleted too"
    return {"what": "media", "media_op": "folder_deleted", "name": answer["deleted"]["name"], "undoable": False,
            "files_moved": moved, "folders_inside": inside, "after_text": text}


def _file_view(item: dict) -> dict:
    return {"id": item["id"], "file_name": item.get("file_name") or "", "folder_id": (item.get("folder") or {}).get("id"),
            "folder": folder_name(item.get("folder")), "keep": bool(item.get("keep_in_library")),
            "alt": item.get("alt_text") or ""}


#: What a file's card keeps of it before and after, for its line and its Undo.
_FILE_KEYS = ("file_name", "folder_id", "folder", "keep", "alt")


def files_changed(before: list[dict], answer: dict, placement: str = "", anchor_name: str = "") -> dict:
    """``before``: the files as ``list_media_library`` listed them before; ``answer``: ``update_files``'."""
    changed = list(answer.get("changed") or [])
    old = {item["id"]: _file_view(item) for item in before}
    new = [_file_view(item) for item in answer.get("assets") or []]
    before_lines, after_lines = [], []
    if "file_name" in changed and new:
        before_lines.append(f"Name: {old.get(new[0]['id'], {}).get('file_name') or ''}")
        after_lines.append(f"Name: {new[0]['file_name']}")
    if "folder" in changed:
        before_lines.append("Folder: " + ", ".join(dict.fromkeys(old[f["id"]]["folder"] for f in new if f["id"] in old)))
        after_lines.append(f"Folder: {new[0]['folder']}" if new else "")
    if "order" in changed:
        after_lines.append(f"Placed {placement} {anchor_name or 'the file you named'}")
    if "keep_in_library" in changed:
        was = {old[f["id"]]["keep"] for f in new if f["id"] in old}
        before_lines.append("Kept in library: " + ("yes" if was == {True} else "no" if was == {False} else "some"))
        after_lines.append("Kept in library: " + ("yes" if new and new[0]["keep"] else "no"))
    if "alt_text" in changed and new:
        before_lines.append(f"Alt text: {old.get(new[0]['id'], {}).get('alt') or '(none)'}")
        after_lines.append(f"Alt text: {new[0]['alt'] or '(none)'}")
    name = new[0]["file_name"] if len(new) == 1 else f"{len(new)} files"
    return {"what": "media", "media_op": "files", "name": name, "undoable": "order" not in changed,
            "changed": changed, "placement": placement, "anchor_name": anchor_name,
            "files": [{"id": f["id"], "file_name": f["file_name"],
                       "before": {k: old.get(f["id"], {}).get(k) for k in _FILE_KEYS},
                       "after": {k: f[k] for k in _FILE_KEYS}} for f in new],
            "before_text": "\n".join(before_lines), "after_text": "\n".join(line for line in after_lines if line)}


def _settings_value(body: dict) -> dict:
    folder = body.get("default_folder")
    return {"default_folder_id": (folder or {}).get("id"), "default_folder": folder_name(folder),
            "retention": dict(body.get("retention") or {})}


def _settings_text(value: dict, changed: list[str]) -> str:
    lines = []
    if "default_folder" in changed:
        lines.append(f"New files land in: {value['default_folder']}")
    for kind, days in (value.get("retention") or {}).items():
        if "retention" in changed:
            lines.append(f"Delete {_PERIOD_NAMES[kind]}: {days_text(days)}")
    return "\n".join(lines)


def settings_changed(before: dict, answer: dict) -> dict:
    """``before``: ``settings_body`` before; ``answer``: ``update_settings``'."""
    old, new, changed = _settings_value(before), _settings_value(answer), list(answer.get("changed") or [])
    return {"what": "media", "media_op": "settings", "name": "", "undoable": True, "changed": changed,
            "before_value": old, "after_value": new,
            "before_text": _settings_text(old, changed), "after_text": _settings_text(new, changed)}


def photos_saved(saved: list[dict]) -> dict:
    """``saved``: ``[{n, asset (list item), already}]``, each chat photo put in the library (``already``: a file
    the user had kept there before)."""
    lines = [f"Photo {row['n']}: {folder_name(row['asset'].get('folder'))}" for row in saved]
    name = f"photo {saved[0]['n']}" if len(saved) == 1 else f"{len(saved)} photos"
    return {"what": "media", "media_op": "photos_saved", "name": name, "undoable": False,
            "photos": [{"n": row["n"], "asset_id": row["asset"]["id"], "already": bool(row["already"]),
                        "folder": folder_name(row["asset"].get("folder"))} for row in saved],
            "after_text": "\n".join(lines)}


# --------------------------------------------------------------------------- #
# The reply line
# --------------------------------------------------------------------------- #
def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'s' if n != 1 else ''}"


def media_line(setting: dict, slot: Callable[[Any], str]) -> str:
    """What the change did, plainly; the user's names (folders, files) are ``slot``s kept verbatim."""
    op = setting.get("media_op")
    if op == "folder_made":
        return f"Made the folder {slot(setting.get('name'))} in your media library."
    if op == "folder_renamed":
        return f"Renamed the folder {slot(setting.get('before_name'))} to {slot(setting.get('name'))}."
    if op == "folder_deleted":
        inside = int(setting.get("folders_inside") or 0)
        also = f" and {_count(inside, 'folder')} inside it" if inside else ""
        return (f"Deleted the folder {slot(setting.get('name'))}{also}. Its "
                f"{_count(int(setting.get('files_moved') or 0), 'file')} moved to {GENERAL}; no file was deleted.")
    if op == "files":
        return _files_line(setting, slot)
    if op == "settings":
        return _settings_line(setting, slot)
    if op == "photos_saved":
        parts = []
        for row in setting.get("photos") or []:
            where = slot(row.get("folder"))
            parts.append(f"photo {row['n']} was in your library already; it's kept there, in {where}"
                         if row.get("already") else f"saved photo {row['n']} to your media library, in {where}")
        text = "; ".join(parts)
        return text[:1].upper() + text[1:] + "." if text else ""
    return ""


def _files_line(setting: dict, slot: Callable[[Any], str]) -> str:
    files, changed = setting.get("files") or [], setting.get("changed") or []
    what = slot(files[0].get("file_name")) if len(files) == 1 else _count(len(files), "file")
    parts: list[str] = []
    pronoun = "them" if len(files) > 1 else "it"
    if "file_name" in changed and files:
        parts.append(f"renamed {slot(files[0]['before'].get('file_name'))} to {what}")
    if "folder" in changed and files:
        parts.append(f"moved {pronoun if parts else what} to {slot(files[0]['after'].get('folder'))}")
    if "order" in changed:
        anchor = slot(setting.get("anchor_name")) if setting.get("anchor_name") else "the file you named"
        parts.append(f"placed {pronoun if parts else what} {setting.get('placement') or 'beside'} {anchor}")
    if "keep_in_library" in changed and files:
        them = pronoun if parts else what
        parts.append(f"kept {them} in your library" if files[0]["after"].get("keep")
                     else f"took {them} off keep, so your auto-delete periods apply again")
    if "alt_text" in changed and files:
        alt = files[0]["after"].get("alt")
        parts.append(f"set the alt text of {what} to {slot(alt)}" if alt else f"cleared the alt text of {what}")
    text = ", ".join(parts[:-1]) + (f" and {parts[-1]}" if len(parts) > 1 else parts[-1]) if parts else ""
    return (text[:1].upper() + text[1:] + ".") if text else "Your library files are like that already."


def _settings_line(setting: dict, slot: Callable[[Any], str]) -> str:
    old, new = setting.get("before_value") or {}, setting.get("after_value") or {}
    parts = []
    if "default_folder" in (setting.get("changed") or []):
        parts.append(f"new files land in {slot(new.get('default_folder'))} now")
    for kind, days in (new.get("retention") or {}).items():
        if days != (old.get("retention") or {}).get(kind):
            parts.append(f"{_PERIOD_NAMES[kind]} are deleted {days_text(days)}")
    text = "; ".join(parts)
    return (text[:1].upper() + text[1:] + ".") if text else "Your Media settings are like that already."


# --------------------------------------------------------------------------- #
# Undo
# --------------------------------------------------------------------------- #
def _caller(user: User):
    from app.agents.tools.account_data import chat_caller

    return chat_caller({"_user_id": str(user.id)})


def _ops(fn, *args):
    """A ``media_manage_ops`` call; its refusal (``media_delete_in_app`` too) as the card's."""
    from app.mcp.errors import McpFailure

    try:
        return fn(*args)
    except McpFailure as exc:
        if exc.code == "media_delete_in_app":
            raise _refused(exc.code, "Taking it off keep now would delete it at the next cleanup — change it on "
                                     "the Media page.") from exc
        raise _refused(exc.code or "refused", exc.message) from exc


def _own_folders(db: Session, user: User, ids: set) -> set:
    """The ids of ``ids`` that are still the user's folders."""
    from sqlalchemy import select

    from app.models.media_folder import MediaFolder

    return set(db.scalars(select(MediaFolder.id).where(MediaFolder.user_id == user.id, MediaFolder.id.in_(ids))))


def _undo_folder(db: Session, user: User, setting: dict) -> None:
    from sqlalchemy import select

    from app.models.media_asset import MediaAsset
    from app.models.media_folder import MediaFolder
    from app.services import media_library_folders as folders
    from app.services.coded_http_error import CodedHTTPException

    folder_id = UUID(str(setting.get("folder_id")))
    folder = db.scalar(select(MediaFolder).where(MediaFolder.id == folder_id, MediaFolder.user_id == user.id)
                       .execution_options(populate_existing=True))
    if folder is None:
        raise _gone("That folder", "see your folders on the Media page", _page_url())
    if folder.name != setting.get("after_name"):
        raise _refused("changed", _CHANGED)
    if setting["media_op"] == "folder_made":
        holds = db.scalar(select(MediaAsset.id).where(MediaAsset.user_id == user.id, MediaAsset.folder_id == folder_id,
                                                      MediaAsset.deleted_at.is_(None)).limit(1))
        inner = db.scalar(select(MediaFolder.id).where(MediaFolder.parent_id == folder_id).limit(1))
        if holds or inner:
            raise _refused("changed", "Files or folders went into it since — delete it on the Media page.")
        folders.delete_folder(db, user.id, folder_id)
        return
    try:
        folders.rename_folder(db, user.id, folder_id, str(setting.get("before_name") or ""))
    except CodedHTTPException as exc:
        db.rollback()
        raise _refused("folder_exists", "Another folder has that name now — rename it on the Media page.") from exc


def _undo_files(db: Session, user: User, setting: dict) -> None:
    from app.mcp import media_manage_ops as ops
    from app.models.media_asset import MediaAsset

    files, changed = setting.get("files") or [], setting.get("changed") or []
    for row in files:
        asset = db.get(MediaAsset, UUID(row["id"]), populate_existing=True)
        if asset is None or asset.user_id != user.id or asset.deleted_at is not None:
            raise _gone("A file of that change", "see your files on the Media page", _page_url())
        now = {"folder_id": str(asset.folder_id) if asset.folder_id else None, "keep": bool(asset.keep_in_library),
               "alt": asset.alt_text or "", "file_name": asset.file_name}
        after = row["after"]
        if any(now[key] != after.get(key) for key in ("folder_id", "keep", "alt", "file_name")
               if {"folder_id": "folder", "keep": "keep_in_library", "alt": "alt_text"}.get(key, key) in changed):
            raise _refused("changed", _CHANGED)
    if "folder" in changed:  # every folder they go back to is still there, before anything moves
        wanted = {UUID(r["before"]["folder_id"]) for r in files if r["before"].get("folder_id")}
        if wanted and len(_own_folders(db, user, wanted)) != len(wanted):
            db.rollback()
            raise _gone("A folder those files were in", "move them on the Media page", _page_url())
    db.rollback()  # nothing read here is held across the operations' own sessions
    caller = _caller(user)
    if "keep_in_library" in changed:  # first: the one update_files may refuse
        for keep in (True, False):
            ids = [UUID(r["id"]) for r in files if bool(r["before"].get("keep")) is keep]
            if ids:
                _ops(ops.update_files, caller, {"asset_ids": ids, "keep_in_library": keep})
    if "file_name" in changed and files:
        _ops(ops.update_files, caller, {"asset_ids": [UUID(files[0]["id"])],
                                         "file_name": files[0]["before"]["file_name"]})
    if "alt_text" in changed and files:
        _ops(ops.update_files, caller, {"asset_ids": [UUID(files[0]["id"])],
                                         "alt_text": files[0]["before"].get("alt") or ""})
    if "folder" in changed:
        by_folder: dict[Optional[str], list[UUID]] = {}
        for row in files:
            by_folder.setdefault(row["before"].get("folder_id"), []).append(UUID(row["id"]))
        for folder_id, ids in by_folder.items():
            _ops(ops.update_files, caller, {"asset_ids": ids, "folder": folder_id or "root"})


def _undo_settings(db: Session, user: User, setting: dict) -> None:
    from app.mcp.media_manage_ops import settings_body
    from app.services import media_library, media_retention

    old, new = setting.get("before_value") or {}, setting.get("after_value") or {}
    media_library._lock_library(db, user.id)
    db.refresh(user)
    if _settings_value(settings_body(db, user)) != new:
        raise _refused("changed", _CHANGED)
    before = {k: int(v) for k, v in (old.get("retention") or {}).items()}
    shorter = any(days and (not new["retention"].get(kind) or days < new["retention"][kind])
                  for kind, days in before.items())
    if shorter and media_retention.eligible(db, user, datetime.now(timezone.utc),
                                            media_retention.Periods.of(user, **before)).count():
        db.rollback()
        raise _refused("would_delete", "Setting it back would delete files at the next cleanup: change it in "
                                       "Media settings, where you see which ones first.")
    folder_id = old.get("default_folder_id")
    if folder_id and not _own_folders(db, user, {UUID(folder_id)}):
        db.rollback()
        raise _gone(f"The folder new files landed in, {old.get('default_folder') or 'that folder'},",
                    "choose where they land in Media settings", _settings_url())
    user.media_default_folder_id = UUID(folder_id) if folder_id else None
    media_retention.save(user, **before)
    db.commit()


def undo_media(db: Session, user: User, setting: dict) -> None:
    """Put back what a media card changed (module docstring)."""
    if not setting.get("undoable"):
        raise _refused("no_undo", "That change can't be undone here — change it on the Media page.")
    op = setting.get("media_op")
    if op in ("folder_made", "folder_renamed"):
        _undo_folder(db, user, setting)
    elif op == "files":
        _undo_files(db, user, setting)
    elif op == "settings":
        _undo_settings(db, user, setting)
    else:
        raise _refused("no_undo", "That change can't be undone here — change it on the Media page.")


__all__ = ["GENERAL", "files_changed", "folder_deleted", "folder_made", "folder_renamed", "media_line",
           "photos_saved", "settings_changed", "undo_media"]
