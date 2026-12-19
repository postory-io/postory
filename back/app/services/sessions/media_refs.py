"""A chat reply's media refs resolved to what the chat shows.

The chat agent shows a file by a ref in its markdown, never by a URL it copied: a connector's file or link
``![name](<8 hex>:<n>)`` (the ref its result's refs line gave, ``broker_results.refs_line``), a Media-library
file ``![name](<file_id>)``. The chat resolves each here: a connector ref to the link kept whole in THIS
user's call rows of THIS chat (``library_save_file.find_link``), a file id to the user's own library file.
Each answer's URL came verbatim from the user's own connector result or library, never from the model, so
the chat may load it on its own (still holds for any other model-written URL,
``front/src/components/chat/chatMediaPolicy.ts``). Nothing is downloaded or stored here.

* :func:`resolve` — ``[{ref, url, kind, name?, host}]`` for the refs found; an unknown, another user's or
  another chat's ref is simply absent (``GET /api/sessions/{id}/media-refs``).
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional
from urllib.parse import urlsplit

#: The most refs one call resolves (a reply rarely shows more; the chat batches the rest).
MAX_REFS = 20
_CONNECTOR_REF = re.compile(r"^[0-9a-fA-F]{8}:\d{1,2}$")
_KINDS = ("image", "video", "audio")
#: By a URL path's extension when nothing else says (the chat's own list: ``chatMediaPolicy.ts`` ``mediaKindOf``).
_EXTENSIONS = {
    "image": ("png", "jpg", "jpeg", "gif", "webp", "avif"),
    "video": ("mp4", "webm", "mov", "m4v"),
    "audio": ("mp3", "m4a", "wav", "ogg", "oga", "opus", "aac", "flac"),
}


def parse_refs(raw: str) -> list[str]:
    """The distinct well-formed refs of a comma list, in order, at most :data:`MAX_REFS`."""
    out: list[str] = []
    for part in (raw or "").split(","):
        ref = part.strip()
        if ref and ref not in out and (_CONNECTOR_REF.match(ref) or _file_id(ref)):
            out.append(ref)
    return out[:MAX_REFS]


def _file_id(ref: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(ref) if len(ref) == 36 else None
    except ValueError:
        return None


def kind_of(url: str, media_type: Any = None, mime: Any = None) -> str:
    """``image``, ``video``, ``audio`` or ``link``: the file's own type, else its mime, else its extension."""
    if media_type in _KINDS:
        return media_type
    head = str(mime or "").split("/", 1)[0].strip().lower()
    if head in _KINDS:
        return head
    try:
        tail = urlsplit(url).path.rsplit("/", 1)[-1]
    except ValueError:
        return "link"
    ext = tail.rsplit(".", 1)[-1].lower() if "." in tail else ""
    return next((kind for kind, exts in _EXTENSIONS.items() if ext in exts), "link")


def _item(ref: str, url: str, kind: str, name: Any) -> dict:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    item = {"ref": ref, "url": url, "kind": kind, "host": host}
    if isinstance(name, str) and name.strip():
        item["name"] = " ".join(name.split())[:200]
    return item


def resolve(db: Any, user_id: uuid.UUID, session_id: str, refs: list[str]) -> list[dict]:
    """The refs found among this user's connector calls of this chat and their own library (module docstring).

    The caller has already proved the chat is the user's."""
    from app.agents.graph.agent_v2.library_save_file import find_link
    from app.models.media_asset import MediaAsset
    from app.services.tool_connectors.broker_files import uri_name

    found: list[dict] = []
    ids = {ref: fid for ref in refs if (fid := _file_id(ref))}
    assets = {}
    if ids:
        rows = (db.query(MediaAsset)
                .filter(MediaAsset.id.in_(list(ids.values())), MediaAsset.user_id == user_id,
                        MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded")
                .all())
        assets = {row.id: row for row in rows}
    for ref in refs:
        if ref in ids:
            asset = assets.get(ids[ref])
            if asset is not None and asset.public_url:
                found.append(_item(ref, asset.public_url, kind_of(asset.public_url, asset.media_type, asset.mime_type),
                                   asset.file_name))
            continue
        hit = find_link(db, user_id, session_id, ref)
        if hit is None:
            continue
        link = hit[0]
        url = link["url"]
        found.append(_item(ref, url, kind_of(url, mime=link.get("mime")), link.get("name") or uri_name(url)))
    return found


__all__ = ["MAX_REFS", "kind_of", "parse_refs", "resolve"]
