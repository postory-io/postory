"""A file from outside, straight into the user's media library — no post ("…").

A user's own photo, clip or voice is what an AI image or video is made from (``generate_video``'s ``start_image`` and
``reference_images``, ``generate_image``'s ``images``, ``save_element``, ``upscale_video``), and each of those takes a
library file's ``asset_id``. Until now a chat's file could only be put on a draft. Three ways in, one save
(:func:`save_one` → ``media_library_uploads.save_file``: the upload's own type, size, quota, room and duplicate rules):

* ``attach_media_from_url`` with no ``post_id``;
* ``attach_media_from_chat`` with no ``post_id``: ChatGPT's file links (:func:`save_chat_files`), or the upload card,
  whose token then names the library, not a draft (``upload_tokens.mint(library=True)``, :func:`card_upload`).

The card holds no Remove here: MCP deletes no library file.
"""

from __future__ import annotations

import time
from typing import Any, IO, Optional

from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

#: What the library takes, whatever network a post of it is for later.
RULES = "Images: JPEG, PNG, GIF or WEBP up to 8 MB. Video: MP4 or MOV. Audio: MP3, M4A, WAV or OGG up to 50 MB."


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def file_body(asset, duplicate: bool = False) -> dict:
    """One saved file as the agent reads it: its ``asset_id`` first, what it is, where it is."""
    out = {
        "asset_id": str(asset.id), "type": asset.media_type, "mime_type": asset.mime_type,
        "size_bytes": int(asset.file_size or 0), "file_name": asset.file_name, "url": asset.public_url,
    }
    for key in ("width", "height", "duration_seconds"):
        if getattr(asset, key) is not None:
            out[key] = getattr(asset, key)
    if duplicate:
        out["duplicate"] = True
    return out


def _target(db, user_id, folder: Optional[str]) -> tuple[Optional[Any], bool]:
    """``(folder id, to the root)`` of a named ``folder`` (``media_library_ops.resolve_folder``); none named: where
    new files land (Media settings)."""
    from app.mcp.media_library_ops import ROOT, resolve_folder

    found = resolve_folder(db, user_id, folder)
    if found is None or found == ROOT:
        return None, found == ROOT
    return found.id, False


def check(caller, folder: Optional[str]) -> None:
    """Refuse before a card or a download: a writer, and a folder of theirs."""
    db = _session()
    try:
        _target(db, require_writer(db, caller).id, folder)
    finally:
        db.close()


def save_one(caller, *, url: str, file_name: Optional[str], folder: Optional[str], fetch=None,
             alt_text: Optional[str] = None) -> tuple[dict, str]:
    """Fetch one file and save it: ``(file_body, sha256)``. ``fetch``: the upload card's bytes instead of a download
    (``upload_card_ops.card_fetch``). Nothing of the database is held across the download. Worker thread."""
    from app.mcp import media_fetch
    from app.services import media_library, plan_limits
    from app.services.media_library_uploads import save_file
    from app.services.media_types import MAX_AUDIO_SIZE
    from app.services.posts.media_from_url import _safe_file_name

    db = _session()
    try:
        user = require_writer(db, caller)
        folder_id, to_root = _target(db, user.id, folder)
        video_cap = plan_limits.video_size_limit(user) or 1024 * 1024 * 1024
        db.rollback()
        got = (fetch or media_fetch.fetch_media)(url, video_max_bytes=video_cap, audio_max_bytes=MAX_AUDIO_SIZE)
        try:
            name = _safe_file_name(file_name, url, got.ext, got.media_type)
            asset, duplicate = save_file(
                db, user, getattr(got, "data", None) or got.file, file_name=name, mime_type=got.mime,
                source="api", folder_id=folder_id,
            )
            if to_root and not duplicate and asset.folder_id is not None:
                asset.folder_id = None
            # ``save_file`` reads a spooled audio's length after the upload closed it: the download's is kept.
            if asset.media_type == "audio" and asset.duration_seconds is None:
                asset.duration_seconds = getattr(got, "duration_seconds", None)
            if alt_text is not None and asset.media_type == "image":
                asset.alt_text = media_library.clean_alt(alt_text)
            db.commit()
            db.refresh(asset)
            return file_body(asset, duplicate), got.sha256
        finally:
            close = getattr(got, "close", None)
            if close is not None:
                close()
    finally:
        db.close()


def from_url(caller, params: dict) -> dict:
    """``attach_media_from_url`` with no ``post_id``."""
    from app.mcp.media_fetch import refuse_non_web_url

    refuse_non_web_url(params["url"])
    body, sha = save_one(caller, url=params["url"], file_name=params.get("file_name"), folder=params.get("folder"),
                         alt_text=params.get("alt_text"))
    return {"status": "saved", "asset": body, "library_url": _library_url(), "content_sha": sha}


def _library_url() -> str:
    from app.mcp.links import media_library_url

    return media_library_url()


#: What the model reads when the card collects the files.
SAY_CARD = (
    "The upload card is shown; a file added there lands in the user's media library. A file your own shell can open: "
    "send it yourself with upload_media instead. Else tell the user in one sentence "
    "to add the file in the card above and end your turn. When they write next, list_media_library names what they "
    "added in just_added, with its asset_id."
)
SAY_NO_CARD = (
    "A file your own shell can open: send it yourself with upload_media. Else tell the user in one sentence to upload the file on their Media page (library_url), then find it with "
    "list_media_library (newest first)."
)


def save_chat_files(caller, folder: Optional[str], raw_files: Any) -> dict:
    """``attach_media_from_chat`` with no ``post_id``: each chat file into the library, or the upload card."""
    from app.mcp import media_chat_ops as chat

    check(caller, folder)
    items = chat.normalize_files(raw_files)
    started = time.monotonic()
    saved, failed, shas = [], [], []
    for index, item in enumerate(items):
        refusal = chat.refuse_item(index, item, started)
        if refusal is not None:
            failed.append(refusal)
            continue
        try:
            body, sha = save_one(caller, url=chat._download_url(item), file_name=chat._file_name(item), folder=folder)
        except Exception as exc:  # noqa: BLE001 — one file never undoes the rest
            failed.append(chat._failed(index, exc))
            continue
        saved.append(body)
        shas.append(sha)
    card = chat.needs_card(bool(items), failed)
    body: dict = {
        "status": "awaiting_upload" if card else "partial" if saved and failed else "attached" if saved else "failed",
        "destination": "library", "library_url": _library_url(),
    }
    if folder:
        body["folder"] = folder
    if saved:
        body["attached"] = saved
    if failed:
        body["failed"] = failed
    if card:
        body.update(upload_card=True, rule_lines=[RULES], rules=RULES, message=SAY_CARD)
    elif not saved:
        body["message"] = "Nothing was saved; each file's reason is in failed."
    body["content_shas"] = shas
    return body


# --------------------------------------------------------------------------- the upload card

def card_item(body: dict) -> dict:
    """A saved file as the upload card draws it (``payloads_media_upload.attached_item``)."""
    from app.mcp.widgets.payloads_media_upload import attached_item

    return attached_item({**body, "id": body["asset_id"]})


def card_upload(access, fileobj: IO[bytes], file_name: Optional[str], fetch) -> tuple[dict, dict]:
    """One file of the card into the library: ``(its body, the card's state)``."""
    from app.mcp import upload_tokens

    body, sha = save_one(access.caller, url="upload://card", file_name=(file_name or "")[:120] or None,
                         folder=access.folder, fetch=fetch)
    upload_tokens.remember_saved(access.card_id, body["asset_id"])
    upload_tokens.remember_added(access.caller.grant_id, body["asset_id"], (file_name or "")[:120])
    return {**body, "content_sha": sha}, card_state(access)


def card_state(access) -> dict:
    """What this card saved so far, with the library's size caps."""
    from app.mcp import upload_tokens
    from app.mcp.upload_card_ops import CARD_VIDEO_MAX
    from app.models.media_asset import MediaAsset
    from app.models.user import User
    from app.services import plan_limits
    from app.services.media import MAX_IMAGE_SIZE
    from app.services.media_types import MAX_AUDIO_SIZE
    from uuid import UUID

    ids = [UUID(i) for i in upload_tokens.saved_files(access.card_id)]
    db = _session()
    try:
        user = db.get(User, access.caller.user_id)
        if user is None:
            raise McpFailure("This Postory account no longer exists.", code="account_gone")
        rows = {a.id: a for a in db.query(MediaAsset).filter(
            MediaAsset.user_id == user.id, MediaAsset.id.in_(ids), MediaAsset.status == "uploaded")} if ids else {}
        return {
            "destination": "library", "editable": True, "rules": RULES, "rule_lines": [RULES],
            "media": [card_item(file_body(rows[i])) for i in ids if i in rows],
            "limits": {"image_bytes": MAX_IMAGE_SIZE, "audio_bytes": MAX_AUDIO_SIZE,
                       "video_bytes": min(plan_limits.video_size_limit(user) or CARD_VIDEO_MAX, CARD_VIDEO_MAX)},
        }
    finally:
        db.close()


__all__ = ["RULES", "SAY_CARD", "SAY_NO_CARD", "card_item", "card_state", "card_upload", "check", "file_body",
           "from_url", "save_chat_files", "save_one"]
