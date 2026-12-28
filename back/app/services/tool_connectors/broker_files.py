"""Files a connector answers with, saved straight to the user's Media (``back`` role).

A ``tools/call`` result's ``audio`` or ``image`` item (base64 ``data``), or an
embedded ``resource`` whose ``blob`` is declared an image, video or audio type the
library takes, is decoded and saved by the library's own save
(``media_library_uploads.save_file``: its type, size, quota and room rules, the
folder new files land in, the same bytes already there answered as that file),
``source = "connector"``. What the file is comes from its bytes
(``mcp.media_bodies.sniff_format``), never from the declared type alone. Its size
is bounded by the broker's response cap (``outbound``, 2 MB).

:func:`save_native` answers the line that stands for each item in the model's
text — ``[audio saved to Media: "<name>", file <asset_id>]``, or ``[audio not
saved: <the refusal's words>]`` — and the files saved, for the chat
(``saved_files``). It never raises: a failure here never fails the tool call.
A save is a write to the user's own library, so it needs no connector approval.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException

from app import database
from app.mcp.media_bodies import MIME_BY_FORMAT, audio_mime, sniff_format, video_mime
from app.models.user import User
from app.services.media_types import ALLOWED_AUDIO_TYPES, ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES
from app.services.plan_limits._core import FeatureLocked, LimitExceeded

logger = logging.getLogger(__name__)

#: Files saved from one answer at most (the response cap bounds their bytes).
MAX_FILES = 10
_TAKEN = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES | ALLOWED_AUDIO_TYPES
_NAME_CHARS = 120


def _candidates(result: dict) -> list[tuple[int, str, str | None, str | None]]:
    """``(index, base64 data, declared mime, name source)`` of each native file item."""
    out = []
    content = result.get("content")
    for index, item in enumerate(content if isinstance(content, list) else []):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind in ("audio", "image") and isinstance(item.get("data"), str):
            out.append((index, item["data"], item.get("mimeType"), None))
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            resource = item["resource"]
            mime = str(resource.get("mimeType") or "").split(";")[0].strip().lower()
            if isinstance(resource.get("blob"), str) and mime in _TAKEN:
                name = resource.get("name") or resource.get("title") or uri_name(resource.get("uri"))
                out.append((index, resource["blob"], mime, name if isinstance(name, str) else None))
    return out


def uri_name(uri) -> str | None:
    if not isinstance(uri, str) or not uri:
        return None
    try:
        tail = unquote(urlsplit(uri).path or "").rsplit("/", 1)[-1]
    except ValueError:
        return None
    return tail or None


def _decode(data: str) -> bytes | None:
    try:
        return base64.b64decode("".join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        return None


def what_bytes(raw: bytes) -> tuple[str, str, str] | None:
    """``(media_type, mime, ext)`` the bytes really are, or None."""
    sniffed = sniff_format(raw[:64])
    if sniffed in MIME_BY_FORMAT:
        return ("image", *MIME_BY_FORMAT[sniffed])
    if sniffed == "VIDEO":
        return ("video", *video_mime(raw[:64]))
    if sniffed == "AUDIO":
        return ("audio", *audio_mime(raw[:64]))
    return None


#: A UUID or a long hex hash: a stored file's key, not its name.
_BARE_ID = re.compile(r"[0-9a-fA-F]{8}(-?[0-9a-fA-F]{4}){3}-?[0-9a-fA-F]{12}|[0-9a-fA-F]{16,}")


def name_stem(name: str | None) -> str:
    """``name`` with no extension, "" when it names nothing to the user (none, or a storage key "-….mp3")."""
    name = " ".join((name or "").split())
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return "" if _BARE_ID.fullmatch(stem) else stem


def file_name(name: str | None, connector: str, kind: str, ext: str, nth: int | None) -> str:
    """The resource's own name with the extension its bytes have, else
    ``<Connector> <kind> <date>.<ext>`` (``nth`` tells several of one answer apart)."""
    stem = name_stem(name)
    if not stem:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        stem = " ".join(p for p in (" ".join((connector or "").split())[:60], kind, day) if p)
        if nth is not None:
            stem += f" {nth}"
    return f"{stem[:_NAME_CHARS]}.{ext}"


def into_connector_folder(db: Any, asset: Any, connector: str) -> None:
    """A NEW file from a connector goes into the top-level folder named after the connection (made on its first
    save, one per service per user); a file the user already had stays where it is, so
    callers pass only new ones. Commits."""
    from app.services.media_library_folders import ensure_top_folder

    try:
        asset.folder_id, asset.sort_rank = ensure_top_folder(db, asset.user_id, connector or "Connector"), None
        db.commit()
    except Exception:  # noqa: BLE001 - the file is saved all the same, at the library root
        db.rollback()
        logger.exception("Connector file not filed in its folder: asset=%s", asset.id)


def _save(user_id: uuid.UUID, raw: bytes, file_name: str, mime: str, connector: str = ""):
    from app.services.media_library_uploads import save_file

    db = database.SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            return None
        asset, duplicate = save_file(db, user, raw, file_name=file_name, mime_type=mime, source="connector")
        if not duplicate:
            into_connector_folder(db, asset, connector)
        return {"asset_id": str(asset.id), "name": asset.file_name, "media_type": asset.media_type,
                "duration_seconds": asset.duration_seconds, "url": asset.public_url, "duplicate": duplicate}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


#: The refusals a library save answers in its own words (the upload's rules, the plan's limits).
REFUSALS = (HTTPException, LimitExceeded, FeatureLocked)


def refusal_words(exc: Exception) -> str:
    """A save's refusal in the code's own words (one line, no final period)."""
    detail = getattr(exc, "upgrade_message", None) or getattr(exc, "detail", None)
    if isinstance(detail, dict):
        detail = detail.get("detail") or detail.get("message")
    return " ".join(str(detail or "Media did not take this file.").split())[:200].rstrip(".")


def save_native(result: dict, user_id: uuid.UUID, connector: str, *,
                images: bool = True) -> tuple[dict[int, str], list[dict]]:
    """``(line per content index, files saved)`` for a result's native files (module docstring); ``images`` False:
    its ``image`` items are only what the tool looked at (``catalog.saves_images``) and are left out."""
    notes: dict[int, str] = {}
    saved: list[dict] = []
    try:
        found = _candidates(result)
    except Exception:  # noqa: BLE001 - a result we cannot read keeps its plain lines
        logger.exception("Connector files unreadable")
        return notes, saved
    if not images:
        found = [f for f in found if result["content"][f[0]].get("type") != "image"]
    several = len(found) > 1
    for nth, (index, data, _declared, name) in enumerate(found[:MAX_FILES], start=1):
        item = result["content"][index]
        said = "file" if item.get("type") == "resource" else item.get("type")
        raw = _decode(data)
        what = what_bytes(raw) if raw else None
        if what is None:
            notes[index] = f"[{said} not saved: not a file Media takes]"
            continue
        kind, mime, ext = what
        try:
            file = _save(user_id, raw, file_name(name, connector, kind, ext, nth if several else None), mime, connector)
        except REFUSALS as exc:
            notes[index] = f"[{kind} not saved: {refusal_words(exc)}]"
            continue
        except Exception:  # noqa: BLE001 - never fails the call
            logger.exception("Connector file not saved: user=%s", user_id)
            notes[index] = f"[{kind} not saved: Media is not available right now]"
            continue
        if file is None:
            notes[index] = f"[{kind} not saved: no such user]"
            continue
        saved.append(file)
        notes[index] = f'[{kind} saved to Media: "{file["name"]}", file {file["asset_id"]}]'
    for index, *_ in found[MAX_FILES:]:
        notes[index] = f"[file not saved: at most {MAX_FILES} files are saved from one answer]"
    return notes, saved
