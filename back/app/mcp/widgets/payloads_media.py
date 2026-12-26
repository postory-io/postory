"""The media card's payload (``media``): the library grid, a library file just
saved, and a saved post's image (the widget half of S4). An AI image
or video is the generation card's (``payloads_generation``).

One card, four tools, one ``mode`` each answer draws:

* ``list_media_library`` → ``library``: the page's files as tiles (at most
  ``TILES_MAX``), the folders, the folder or search the call named, how many
  match and how many more there are;
* ``save_media_to_library`` / ``save_video_frame`` / ``edit_audio`` → ``saved``: the one file, where it is filed;
* ``get_post_media`` → ``post_image``: the verified source image exactly as
  before (``_media_source_link``: the URL only on an origin the CSP allows,
  its host, no bytes).

The allowlist rule of ``payloads.py``: only what the card draws. No id goes
to the card (it calls no tool and builds no link from one) except through
``links.*``, composed from a UUID-validated id. An image URL is kept only when
``_media_source_link`` keeps it (https, no userinfo / port / backslash, its
origin on the card CSP — Postory's media origin from settings); a refused one
leaves ``preview: "blocked"`` so the card draws a labelled placeholder, never
a gap. File names, alt text and folder names are the user's text:
display only, written with ``textContent``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from app.mcp import links
from app.mcp.widgets.payload_common import (
    PAYLOAD_VERSION,
    _int,
    _media_source_link,
    _num,
    _str,
    _uuid,
)

#: The most tiles a library card draws (``list_media_library``'s own page cap).
TILES_MAX = 60
#: The most folder chips a library card names.
FOLDERS_MAX = 40
#: ``media_folders.name`` is at most 100 characters; a file name the card shows
#: is cut at 120, alt text at 300 (display only).
NAME_CAP, FILE_CAP, TEXT_CAP = 100, 120, 300

#: Every key a media payload may carry, per mode — the tests read these.
TILE_KEYS = (
    "name", "type", "mime_type", "size_bytes", "width", "height", "duration_seconds",
    "alt", "used_in_posts", "folder", "src", "preview",
)
LIBRARY_KEYS = (
    "v", "widget", "mode", "files", "folders", "folder", "q", "total", "has_more", "more",
    "over_limit", "link", "generate",
)
SAVED_KEYS = ("v", "widget", "mode", "file", "duplicate", "link", "temporary")
MEDIA_KEYS = ("v", "widget", "mode", "source_url", "source_host", "media_index")


def _base(mode: str) -> dict:
    return {"v": PAYLOAD_VERSION, "widget": "media", "mode": mode}


def _compact(row: dict) -> dict:
    return {k: v for k, v in row.items() if v is not None}


def _image_src(url: Any) -> Optional[str]:
    """An image URL the card may load: ``_media_source_link``'s rules (the
    harness swaps this for its gallery's inline pictures)."""
    return _media_source_link(url)


def _folder(value: Any) -> Optional[dict]:
    """``{name}`` of a ``{id, name}`` folder whose id is a UUID — display only."""
    if not isinstance(value, dict) or not _uuid(value.get("id")):
        return None
    name = _str(value.get("name"), NAME_CAP)
    return {"name": name} if name else None


def _tile(item: Any) -> Optional[dict]:
    """One library file as a tile, or None for a row that is not one."""
    if not isinstance(item, dict) or not _uuid(item.get("id")):
        return None
    kind = item.get("type") if item.get("type") in ("video", "audio") else "image"
    row: dict = {
        "name": _str(item.get("file_name"), FILE_CAP),
        "type": kind,
        "mime_type": _str(item.get("mime_type"), 40),
        "size_bytes": _int(item.get("size_bytes")),
        "width": _int(item.get("width")),
        "height": _int(item.get("height")),
        "duration_seconds": _num(item.get("duration_seconds"), 1),
        "alt": _str(item.get("alt_text"), TEXT_CAP),
        "used_in_posts": _int(item.get("used_in_posts")),
        "folder": _folder(item.get("folder")),
    }
    # A video has no poster in the library: its tile shows the file's own first frame.
    src = _image_src(item.get("url")) if kind != "audio" else None
    row["src"] = src
    if src is None and kind == "image":
        row["preview"] = "blocked"
    return _compact(row)


def _named_folder(arguments: Optional[dict], folders: list, items: list) -> Optional[dict]:
    """The folder the call filtered by, by name: ``{"root": True}`` for files
    in none, ``{"name"}`` for one of the user's folders (matched by id or
    name in this answer), None for no filter or one this answer cannot name."""
    wanted = (arguments or {}).get("folder")
    if not isinstance(wanted, str) or not wanted.strip():
        return None
    wanted = wanted.strip()
    if wanted.lower() == "root":
        return {"root": True}
    pool = [f for f in folders if isinstance(f, dict)]
    pool += [i.get("folder") for i in items if isinstance(i, dict) and isinstance(i.get("folder"), dict)]
    for folder in pool:
        if _uuid(folder.get("id")) and (
            str(folder.get("id")).lower() == wanted.lower()
            or str(folder.get("name") or "").strip().lower() == wanted.lower()
        ):
            return _folder(folder)
    return None


def library_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``list_media_library`` → the grid."""
    items = body.get("items") if isinstance(body.get("items"), list) else []
    folders = body.get("folders") if isinstance(body.get("folders"), list) else []
    tiles = [t for t in (_tile(i) for i in items[:TILES_MAX]) if t is not None]
    total = _int(body.get("total"))
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    q = (arguments or {}).get("q")
    payload = {
        **_base("library"),
        "files": tiles,
        "folders": [f for f in (_folder(x) for x in folders[:FOLDERS_MAX]) if f is not None],
        "folder": _named_folder(arguments, folders, items),
        "q": q.strip()[:120] if isinstance(q, str) and q.strip() else None,
        "total": total,
        "has_more": body.get("has_more") is True,
        "more": max(0, total - len(tiles)) if total is not None else None,
        "over_limit": True if usage.get("over_limit") is True else None,
        "link": links.media_library_url(),
        # The empty grid may offer an AI image; Claude's connector drops it
        # (``widgets.widget_result`` ``image_generation``).
        "generate": True,
    }
    return _compact(payload)


def _destination(value: Any) -> Optional[dict]:
    """Where the image goes: a draft part (and its Postory link) or the
    library (its folder's name, the library link)."""
    if not isinstance(value, dict):
        return None
    if value.get("type") == "draft":
        post_id = _uuid(value.get("post_id"))
        if post_id is None:
            return None
        return _compact({"type": "draft", "part": _int(value.get("part")),
                         "link": links.draft_url(post_id)})
    if value.get("type") == "library":
        return _compact({"type": "library", "folder": _folder(value.get("folder")),
                         "link": links.media_library_url()})
    return None


def saved_payload(tool: str, body: dict, arguments: Optional[dict]) -> Optional[dict]:
    """``save_media_to_library`` → the one file, where it is filed; a video's still nobody kept is in no library
    (``temporary``: no link there)."""
    tile = _tile(body.get("asset"))
    if tile is None:
        return None
    if body["asset"].get("temporary") is True:
        return {**_base("saved"), "file": tile, "duplicate": False, "temporary": True}
    return {**_base("saved"), "file": tile, "duplicate": body.get("duplicate") is True,
            "link": links.media_library_url()}


def post_image_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``get_post_media`` → the verified source image, no bytes or model hint.

    The source URL is retained only on an image origin the card's CSP permits.
    An unlisted origin gets a truthful fallback; the model still has its link.
    """
    source = _image_src(body.get("media_url"))
    return {
        **_base("post_image"),
        "source_url": source,
        "media_index": body.get("media_index") if type(body.get("media_index")) is int else None,
        "source_host": urlsplit(source).hostname if source else None,
    }


#: tool name → payload builder (``payloads.BUILDERS`` takes these).
BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], Optional[dict]]] = {
    "get_post_media": post_image_payload,
    "list_media_library": library_payload,
    "save_media_to_library": saved_payload,
    "save_video_frame": saved_payload,
    "edit_audio": saved_payload,
    "put_image_on_background": saved_payload,
}

__all__ = [
    "BUILDERS", "LIBRARY_KEYS", "MEDIA_KEYS", "SAVED_KEYS",
    "TILES_MAX", "TILE_KEYS",
]
