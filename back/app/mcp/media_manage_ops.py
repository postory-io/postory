"""What the media-library management operations DO:
everything the web Media page does by hand, through its own services.

* Folders: ``save_folder`` makes one (``media_library_folders.create_folder``)
  or renames one (``rename_folder``); ``delete_folder`` deletes it and the
  folders inside it, their files kept in General (``delete_folder``).
* Files: ``update_files`` moves them (``move_assets``), orders them around an
  anchor file (``reorder_assets``), sets keep-in-library
  (``media_retention.set_kept``), one file's name, its extension kept (``media_library.rename_asset``), and
  its alt (``media_library.set_asset_alt``).
* Settings: ``update_settings`` sets the default folder and the three
  auto-delete periods (``media_retention.save``); ``settings_body`` reads them
  (``list_media_library``'s first page).
* A file sent by its holder: ``upload`` / ``confirm`` (``media_library_uploads``), for ``/api/v1`` and the AI
  app with a shell (``tools_media_upload``).
* REST only: ``retention_preview`` and ``delete_preview`` (the app's impact
  previews), ``delete_one`` / ``delete_many`` (``media_library.delete_asset`` /
  ``delete_assets``).

a permanent delete of a library file is the user's own act; ``/api/v1`` may,
MCP and Postory's chat may not. Two settings delete files at the next sweep, so
on any caller but a REST one (:func:`may_delete`, the caller's transport, never
text) they are refused with ``media_delete_in_app`` and the app's Media
settings link, nothing of the call applied: a shorter auto-delete period, and
``keep_in_library: false`` on a file the periods would then delete at once
(``media_retention._deletes_at`` at or before now, the sweep's own date).

Every check of a call runs before its first write; another user's folder or
file is ``media_folder_not_found`` / ``media_not_found``, like an unknown one.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.mcp.media_library_ops import ROOT, asset_item, folder_item, folders_by_id, resolve_folder

#: Files one ``update_library_media`` or bulk delete takes (the app's bulk delete cap).
FILES_MAX = 100

#: The refusal of a call that would delete library files, on a caller that may not.
DELETE_IN_APP = "media_delete_in_app"


def may_delete(caller) -> bool:
    """Only a ``/api/v1`` call may delete library files (or set
    what deletes them); an AI app over MCP and Postory's own chat may not."""
    return getattr(caller, "transport", "mcp") == "rest" and not getattr(caller, "in_app", False)


def media_settings_url() -> str:
    from app.mcp import links

    return f"{links.media_library_url()}?settings=1"


def _in_app(message: str, **fields) -> McpFailure:
    return McpFailure(
        message, code=DELETE_IN_APP, media_settings_url=media_settings_url(),
        hint="Give the user media_settings_url; only they set this, in Postory's Media settings.",
        hint_id="media_delete_in_app", **fields,
    )


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _folder_or_root(db, user_id, folder: Optional[str]):
    """``folder`` resolved: a folder row, ``ROOT`` or None (not named)."""
    return resolve_folder(db, user_id, folder)


def _folder_id(target) -> Optional[UUID]:
    return None if target is None or target == ROOT else target.id


def _require_folder(db, user_id, folder: Optional[str], field: str):
    """A named folder (never ``root`` or none) for ``field``."""
    target = resolve_folder(db, user_id, folder)
    if target is None or target == ROOT:
        raise McpFailure(f"{field} must name one of the user's folders.", code="invalid_argument", field=field)
    return target


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def settings_body(db, user) -> dict:
    """``{default_folder: {id, name} | None (General), retention: {drafts, published, library}}``."""
    from app.models.media_folder import MediaFolder
    from app.services import media_library, media_retention

    folder_id = media_library.default_folder_id(db, user)
    folder = db.get(MediaFolder, folder_id) if folder_id is not None else None
    return {
        "default_folder": {"id": str(folder.id), "name": folder.name} if folder is not None else None,
        "retention": media_retention.Periods.of(user).days(),
    }


def _shortened(current: dict, wanted: dict) -> dict:
    """The periods ``wanted`` makes shorter: a smaller non-zero value, or never (0) → N."""
    return {
        kind: {"from": current[kind], "to": days} for kind, days in wanted.items()
        if days and (not current[kind] or days < current[kind])
    }


def update_settings(caller, params: dict) -> dict:
    from app.services import media_library, media_retention
    from app.schemas.media_library import MediaRetentionUpdate

    db = _session()
    try:
        user = require_writer(db, caller)
        retention = {k: v for k, v in (params.get("retention") or {}).items() if v is not None}
        if retention:
            try:
                MediaRetentionUpdate.model_validate(retention)
            except Exception as exc:  # noqa: BLE001 — a period the app does not offer
                raise McpFailure(
                    "An auto-delete period takes the app's values only: drafts and published 0, 7, 30 or 90 days; "
                    "library 0, 30, 90, 180 or 365 (0 = never).",
                    code="invalid_argument", field="retention",
                ) from exc
        folder_named = params.get("default_folder") is not None
        target = _folder_or_root(db, user.id, params.get("default_folder")) if folder_named else None
        if not retention and not folder_named:
            raise McpFailure("Send default_folder or retention.", code="invalid_argument")
        media_library._lock_library(db, user.id)
        # The periods as they are under the lock: a save that waited on another must judge that one's values.
        db.refresh(user)
        current = media_retention.Periods.of(user).days()
        shorter = _shortened(current, retention)
        if shorter and not may_delete(caller):
            db.rollback()
            raise _in_app(
                "A shorter auto-delete period deletes files for good at the next cleanup, so only the user sets "
                "it, in Postory's Media settings. Nothing was changed.",
                shortened=shorter,
            )
        changed = []
        if folder_named:
            folder_id = _folder_id(target)
            if user.media_default_folder_id != folder_id:
                user.media_default_folder_id = folder_id
                changed.append("default_folder")
        moved = {k: v for k, v in retention.items() if current[k] != v}
        if moved:
            media_retention.save(user, **moved)
            changed.append("retention")
        db.commit()
        body = {**settings_body(db, user), "changed": changed}
        if shorter:
            body["note"] = "Files due under a shorter period are deleted at the next cleanup."
        return body
    finally:
        db.close()


def retention_preview(caller, kind: str, days: int) -> dict:
    """What setting one period to ``days`` deletes now (the app's preview)."""
    from app.mcp.drafts_ops import caller_user
    from app.schemas.media_library import MediaRetentionUpdate
    from app.services import media_retention

    try:
        MediaRetentionUpdate.model_validate({kind: days})
    except Exception as exc:  # noqa: BLE001
        raise McpFailure(
            "days takes the app's values: drafts and published 0, 7, 30 or 90; library 0, 30, 90, 180 or 365.",
            code="invalid_argument", field="days",
        ) from exc
    db = _session()
    try:
        user = caller_user(db, caller)
        return {"kind": kind, "days": days, **media_retention.preview(db, user, kind, days)}
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# folders
# --------------------------------------------------------------------------- #
def _folder_answer(db, user_id, folder, **extra) -> dict:
    return {"folder": folder_item(folder), **extra}


def save_folder(caller, params: dict) -> dict:
    """Make a folder (``name``, optional ``parent``) or rename ``folder`` to ``name``."""
    from sqlalchemy import func, select

    from app.models.media_folder import MediaFolder
    from app.schemas.media_library import CreateMediaFolderRequest
    from app.services import media_library_folders as folders

    try:
        name = CreateMediaFolderRequest(name=params["name"]).name
    except Exception as exc:  # noqa: BLE001
        raise McpFailure("name: 1-100 characters.", code="invalid_argument", field="name") from exc
    db = _session()
    try:
        user = require_writer(db, caller)
        if params.get("folder") is not None:
            if params.get("parent") is not None:
                raise McpFailure(
                    "A rename takes no parent; folders are not moved.", code="invalid_argument", field="parent",
                )
            folder = _require_folder(db, user.id, params["folder"], "folder")
            renamed = folders.rename_folder(db, user.id, folder.id, name)
            return _folder_answer(db, user.id, renamed, renamed=True)
        parent = _folder_or_root(db, user.id, params.get("parent"))
        parent_id = _folder_id(parent)
        twin = db.scalar(select(MediaFolder).where(
            MediaFolder.user_id == user.id,
            MediaFolder.parent_id.is_(None) if parent_id is None else MediaFolder.parent_id == parent_id,
            func.lower(MediaFolder.name) == name.lower(),
        ))
        if twin is not None:
            # A retry, or a folder the user already has: that folder, nothing made.
            return _folder_answer(db, user.id, twin, created=False, already_exists=True)
        made = folders.create_folder(db, user.id, parent_id, name)
        return _folder_answer(db, user.id, made, created=True)
    finally:
        db.close()


def delete_folder(caller, params: dict) -> dict:
    from app.services import media_library_folders as folders

    db = _session()
    try:
        user = require_writer(db, caller)
        folder = _require_folder(db, user.id, params["folder"], "folder")
        named = folders_by_id(db, user.id)
        inside, frontier = set(), {folder.id}
        while frontier:
            frontier = {f.id for f in named.values() if f.parent_id in frontier} - inside
            inside |= frontier
        moved = folders.delete_folder(db, user.id, folder.id)
        return {
            "deleted": folder_item(folder),
            "folders_deleted": 1 + len(inside),
            "files_moved": moved,
            "note": "Their files moved to General (no folder); no file was deleted.",
        }
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #
def _owned(db, user_id, asset_ids: list[UUID], *, lock: bool = False) -> list:
    """The caller's live library files, in the order asked; any other id refuses the call. ``lock``: their
    rows locked and read fresh (the caller holds the library's lock)."""
    from app.models.media_asset import MediaAsset

    query = db.query(MediaAsset).filter(
        MediaAsset.id.in_(asset_ids), MediaAsset.user_id == user_id,
        MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    )
    if lock:
        query = query.order_by(MediaAsset.id).with_for_update().populate_existing()
    found = {asset.id: asset for asset in query}
    missing = [str(i) for i in asset_ids if i not in found]
    if missing:
        raise McpFailure(
            "Not a file in this user's media library.", code="media_not_found", asset_ids=missing,
            hint="list_media_library lists the library's files and their ids.", hint_id="library_file_ids",
        )
    return [found[i] for i in asset_ids]


def update_files(caller, params: dict) -> dict:
    """Move, order, keep, name and alt, as the Media page does; all checked before the first write."""
    from app.services import media_library, media_retention
    from app.services import media_library_folders as folders
    from app.services.media_types import renamed_file

    ids = list(dict.fromkeys(params["asset_ids"]))
    if not ids or len(ids) > FILES_MAX:
        raise McpFailure(f"asset_ids: 1 to {FILES_MAX} files.", code="invalid_argument", field="asset_ids")
    before, after = params.get("before"), params.get("after")
    if before is not None and after is not None:
        raise McpFailure("Send before or after, not both.", code="invalid_argument", field="after")
    anchor_id = before or after
    alt_given = "alt_text" in params
    keep = params.get("keep_in_library")
    if alt_given and len(ids) != 1:
        raise McpFailure("alt_text is one file's: send one asset_id.", code="invalid_argument", field="alt_text")
    new_name = params.get("file_name")
    if new_name is not None and len(ids) != 1:
        raise McpFailure("file_name is one file's: send one asset_id.", code="invalid_argument", field="file_name")
    if params.get("folder") is None and anchor_id is None and keep is None and not alt_given and new_name is None:
        raise McpFailure("Send folder, before/after, keep_in_library, file_name or alt_text.", code="invalid_argument")

    db = _session()
    try:
        user = require_writer(db, caller)
        if keep is not None:
            # A keep serialises with a cleanup's delete decision (generation_media._drop_asset); "deleted at
            # once" is judged on the periods and files as they are under the library lock.
            media_library._lock_library(db, user.id)
            db.refresh(user)
        assets = _owned(db, user.id, ids, lock=keep is not None)
        if new_name is not None:
            try:
                renames = renamed_file(assets[0].file_name, new_name) != assets[0].file_name
            except ValueError as exc:
                raise McpFailure("file_name: give the file a name.", code="invalid_argument", field="file_name") from exc
        target = _folder_or_root(db, user.id, params.get("folder"))
        place = None
        if anchor_id is not None:
            if anchor_id in ids:
                raise McpFailure(
                    "The anchor file must not be one of asset_ids.", code="invalid_argument",
                    field="before" if before else "after",
                )
            (anchor,) = _owned(db, user.id, [anchor_id])
            place = anchor.folder_id if target is None else _folder_id(target)
            if anchor.folder_id != place:
                raise McpFailure(
                    "The anchor file is in another folder: order files beside one in the folder they go to.",
                    code="invalid_argument", field="before" if before else "after",
                )
            strays = [str(a.id) for a in assets if target is None and a.folder_id != place]
            if strays:
                raise McpFailure(
                    "These files are not in the anchor's folder; send folder to move them there too.",
                    code="invalid_argument", field="folder", asset_ids=strays,
                )
        changed = []
        if keep is not None:
            for asset in assets:
                media_retention.set_kept(asset, keep)
            db.flush()
            if keep is False and not may_delete(caller):
                now = datetime.now(timezone.utc)
                dates = media_retention.auto_delete_dates(db, user, ids, now)
                due = [str(i) for i in ids if i in dates and dates[i] <= now]
                if due:
                    db.rollback()
                    raise _in_app(
                        "Under the user's auto-delete periods these files would be deleted at the next cleanup, "
                        "so only the user takes them out of the library, in Postory. Nothing was changed.",
                        asset_ids=due,
                    )
            changed.append("keep_in_library")
        if target is not None:
            folders.move_assets(db, user.id, ids, _folder_id(target))
            changed.append("folder")
        if anchor_id is not None:
            folders.reorder_assets(db, user.id, place, ids, anchor_id, "before" if before else "after")
            changed.append("order")
        if new_name is not None and renames:
            media_library.rename_asset(db, user.id, ids[0], new_name)
            changed.append("file_name")
        if alt_given:
            media_library.set_asset_alt(db, user.id, ids[0], params.get("alt_text"))
            changed.append("alt_text")
        db.commit()
        db.expire_all()
        fresh = _owned(db, user.id, ids)
        used = media_library.usage_counts(db, ids)
        deletes = media_retention.auto_delete_dates(db, user, ids)
        named = folders_by_id(db, user.id)
        body = {
            "assets": [asset_item(a, used.get(a.id, 0), named, deletes.get(a.id)) for a in fresh],
            "changed": changed,
        }
        if alt_given:
            body["note"] = "New attachments take this alt; posts already holding a copy keep theirs."
        return body
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# deletes (REST only)
# --------------------------------------------------------------------------- #
def _refuse_unless_rest(caller) -> None:
    if not may_delete(caller):
        raise _in_app("Library files are deleted only by the user, in Postory's Media page.")


def delete_preview(caller, asset_ids: list[UUID]) -> dict:
    """What deleting these files takes from posts and chats (the app's preview)."""
    from app.mcp.drafts_ops import caller_user
    from app.services import media_library, media_retention
    from app.models.media_asset import MediaAsset

    db = _session()
    try:
        user = caller_user(db, caller)
        ids = list(dict.fromkeys(asset_ids))
        assets = media_library._live(db, user.id).filter(MediaAsset.id.in_(ids)).all()
        found = {a.id for a in assets}
        return {**media_retention.impact(db, user.id, assets), "not_found": [str(i) for i in ids if i not in found]}
    finally:
        db.close()


def delete_one(caller, asset_id: UUID, force: bool) -> dict:
    from app.services import media_library

    _refuse_unless_rest(caller)
    db = _session()
    try:
        user = require_writer(db, caller)
        try:
            media_library.delete_asset(db, user.id, asset_id, force=force)
        except HTTPException as exc:
            db.rollback()
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            if exc.status_code == 404:
                raise McpFailure("Not a file in this user's media library.", code="media_not_found") from exc
            if detail.get("code") == "asset_in_use":
                raise McpFailure(
                    "Posts, elements or skills hold this file; deleting it removes it from them. "
                    "Send force=true to delete it anyway.",
                    code="asset_in_use", post_ids=[str(p) for p in detail.get("post_ids") or []],
                    elements=detail.get("elements") or [], skills=detail.get("skills") or [],
                ) from exc
            raise
        return {"deleted": str(asset_id)}
    finally:
        db.close()


def delete_many(caller, asset_ids: list[UUID], force: bool) -> dict:
    from app.services import media_library

    _refuse_unless_rest(caller)
    ids = list(dict.fromkeys(asset_ids))
    if not ids or len(ids) > FILES_MAX:
        raise McpFailure(f"asset_ids: 1 to {FILES_MAX} files.", code="invalid_argument", field="asset_ids")
    db = _session()
    try:
        user = require_writer(db, caller)
        result = media_library.delete_assets(db, user.id, ids, force=force)
        return {
            "deleted": [str(i) for i in result["deleted"]],
            "in_use": [{"id": str(row["id"]), "post_ids": [str(p) for p in row["post_ids"]],
                        "elements": row["elements"], "skills": row["skills"]}
                       for row in result["in_use"]],
            "failed": [str(i) for i in result["failed"]],
            "not_found": [str(i) for i in result["not_found"]],
        }
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# direct upload (`upload_media` / `confirm_media_upload`, and /api/v1's two routes)
# --------------------------------------------------------------------------- #
#: How long the PUT link stays valid (``r2_storage.generate_presigned_upload_url``'s own default).
UPLOAD_URL_TTL_S = 3600


def refusal(exc: BaseException) -> BaseException:
    """``exc`` as the upload events name it: our own ``McpFailure`` carries no HTTP
    status, so it is named by the status and code the API answers with."""
    from app.api.v1_invoke import status_for
    from app.services import media_upload_events as upload_events

    if not isinstance(exc, McpFailure):
        return exc
    return upload_events.tag_refusal(HTTPException(status_for(exc, exc.code)), exc.code)


def _surface(caller) -> str:
    from app.services import media_upload_events as upload_events

    return upload_events.SURFACE_API if caller.transport == "rest" else upload_events.SURFACE_MCP


def _send_words(url: str, mime_type: str) -> str:
    """What an AI app does with the link: the one command, the confirm, and the way out when its
    sandbox may not reach the store (claude.ai and Cowork allow only the sites the user lists)."""
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    return (
        f'Now send the file: curl -sS -f -X PUT -H "Content-Type: {mime_type}" -T "<path to the file>" "<upload.url>" '
        "(the whole url, in quotes), then call confirm_media_upload with asset_id. Never show the link. If your "
        f"network refuses {host} (a proxy's 403, no connection), do not retry: tell the user you could not send the "
        f"file because this app's network settings do not allow {host} (they can add it there), and call "
        "attach_media_from_chat so they add the file themselves."
    )


def _asset_answer(db, user, asset, **extra) -> dict:
    from app.services import media_library, media_retention

    used = media_library.usage_counts(db, [asset.id]).get(asset.id, 0)
    deletes = media_retention.auto_delete_dates(db, user, [asset.id]).get(asset.id)
    return {"asset": asset_item(asset, used, folders_by_id(db, user.id), deletes), **extra}


def upload(caller, params: dict) -> dict:
    """Reserve a library file and its PUT link (``media_library_uploads.request_upload``);
    a known ``content_md5`` answers that file (``duplicate``), nothing to send. What to do next is said
    as each surface does it: the confirm's route on ``/api/v1``, words for the model over MCP."""
    from app.services import media_library
    from app.services import media_library_uploads as uploads
    from app.services import media_upload_events as upload_events

    db = _session()
    try:
        user = require_writer(db, caller)
        attempt = dict(
            user_id=user.id, surface=_surface(caller), mime_type=params["mime_type"],
            size_bytes=params["file_size"],
        )
        try:
            target = _folder_or_root(db, user.id, params.get("folder"))
            # No folder named: the user's default folder, where every API file lands.
            folder_id = media_library.default_folder_id(db, user) if target is None else _folder_id(target)
            started = uploads.request_upload(
                db, user, params["file_name"], params["mime_type"], params["file_size"], folder_id=folder_id,
                content_md5=params.get("content_md5"), keep=True, source="api",
            )
        except Exception as exc:
            upload_events.requested(**attempt, outcome=upload_events.OUTCOME_REFUSED, refusal=refusal(exc))
            raise
        twin = started.get("duplicate")
        if twin is not None:
            upload_events.requested(**attempt, outcome=upload_events.OUTCOME_DUPLICATE)
            found = _asset_answer(db, user, twin, duplicate=True)
            return found if caller.transport == "rest" else {"status": "saved", "asset_id": str(twin.id), **found}
        upload_events.requested(
            **attempt, outcome=upload_events.OUTCOME_PRESIGNED, upload_id=started["asset_id"],
        )
        asset_id = str(started["asset_id"])
        out = {
            "asset_id": asset_id,
            "duplicate": False,
            "upload": {
                "method": "PUT", "url": started["upload_url"], "headers": {"Content-Type": params["mime_type"]},
                "expires_in": UPLOAD_URL_TTL_S,
            },
        }
        if caller.transport == "rest":
            return {**out, "confirm": {"method": "POST", "path": f"/api/v1/media-library/{asset_id}/confirm"}}
        return {"status": "awaiting_file", **out, "message": _send_words(started["upload_url"], params["mime_type"])}
    finally:
        db.close()


def confirm(caller, asset_id: UUID) -> dict:
    """Make the PUT file a library file (``media_library_uploads.confirm_upload``)."""
    from app.models.media_asset import MediaAsset
    from app.services import media_library_uploads as uploads
    from app.services import media_upload_events as upload_events

    db = _session()
    try:
        user = require_writer(db, caller)
        try:
            asset, duplicate = uploads.confirm_upload(db, user, asset_id)
        except Exception as exc:
            db.rollback()
            upload_events.confirmed(
                user_id=user.id, surface=_surface(caller), upload_id=asset_id,
                outcome=upload_events.OUTCOME_FAILED, failure=refusal(exc),
                row=upload_events.attempt_row(db, MediaAsset, asset_id, user.id),
            )
            if isinstance(exc, HTTPException) and exc.status_code == 404 and not getattr(exc, "code", None):
                raise McpFailure(
                    "That upload was not found; start again with "
                    + ("POST /api/v1/media-library/upload." if caller.transport == "rest" else "upload_media."),
                    code="media_not_found",
                ) from exc
            raise
        row = asset
        if duplicate:
            row = db.get(MediaAsset, asset_id) or asset
        upload_events.confirmed(
            user_id=user.id, surface=_surface(caller), upload_id=asset_id,
            outcome=upload_events.OUTCOME_OK, row=row, duplicate=duplicate,
        )
        answer = _asset_answer(db, user, asset, duplicate=duplicate)
        if caller.transport == "rest":
            return answer
        saved = {"status": "saved", "asset_id": str(asset.id), **answer}
        if asset.media_type == "video" and asset.width is None:
            saved["message"] = (
                "Saved, but Postory could not read a video in this file: it may be damaged or not a video. Check that "
                "it plays and tell the user before you put it in a post."
            )
        return saved
    finally:
        db.close()
