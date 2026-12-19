"""The elements card's payload (``elements``): the characters, places, props and
the rest the user saved, as pictures.

* ``list_elements`` → ``list`` (every one, in the user's order) or ``item``;
* ``save_element`` → ``item`` with ``saved`` (``created`` or ``updated``).

The allowlist rule of ``payloads.py``: only what the card draws. A file's URL is
kept only where ``_media_source_link`` keeps it (Postory's media origin, on the
card CSP); a deleted or refused one is drawn as the element's mark. No id goes to
the card (it calls no tool); its one link is ours (``links.elements_url``). Names,
texts and slugs are the user's text, written with ``textContent``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, get_args

from app.mcp import links
from app.mcp.widgets import payloads_media
from app.mcp.widgets.payload_common import PAYLOAD_VERSION, _int, _num, _str, _uuid
from app.schemas.element import (
    ELEMENT_FILES_MAX,
    ELEMENT_LOCATIONS_MAX,
    ELEMENT_NAME_MAX,
    ELEMENT_SLUG_MAX,
    ELEMENT_TEXT_MAX,
    Category,
)

#: Every key an elements payload and its rows may carry — the tests read these.
ELEMENTS_KEYS = ("v", "widget", "mode", "items", "item", "total", "saved", "link")
ELEMENT_KEYS = ("name", "slug", "category", "text", "files", "voice", "locations", "props", "characters")
FILE_KEYS = ("type", "src", "duration_seconds")
_CATEGORIES = frozenset(get_args(Category))
#: The most rows a card carries: the cap of one user's elements.
ITEMS_MAX = 100


def _link_names(rows: Any) -> list[str]:
    names = (_str(r.get("name"), ELEMENT_NAME_MAX) for r in (rows if isinstance(rows, list) else [])
             if isinstance(r, dict))
    return [n for n in names if n][:ELEMENT_LOCATIONS_MAX]


def _file(row: Any) -> Optional[dict]:
    if not isinstance(row, dict) or row.get("available") is not True:
        return None
    kind = row.get("media_type") if row.get("media_type") in ("video", "audio") else "image"
    src = payloads_media._image_src(row.get("url"))
    out = {"type": kind, "src": src, "duration_seconds": _num(row.get("duration_seconds"), 1)}
    return {k: v for k, v in out.items() if v is not None}


def _element(row: Any) -> Optional[dict]:
    if not isinstance(row, dict) or not _uuid(row.get("id")) or not _str(row.get("name")):
        return None
    voice = row.get("voice") if isinstance(row.get("voice"), dict) else {}
    files = row.get("images") if isinstance(row.get("images"), list) else []
    out = {
        "name": _str(row.get("name"), ELEMENT_NAME_MAX),
        "slug": _str(row.get("slug"), ELEMENT_SLUG_MAX),
        "category": row.get("category") if row.get("category") in _CATEGORIES else "other",
        "text": _str(row.get("text"), ELEMENT_TEXT_MAX),
        "files": [f for f in (_file(i) for i in files[:ELEMENT_FILES_MAX]) if f],
        "voice": _str(voice.get("name"), ELEMENT_NAME_MAX),
        "locations": _link_names(row.get("locations")),
        "props": _link_names(row.get("props")),
        "characters": _link_names(row.get("characters")),
    }
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def elements_payload(tool: str, body: dict, arguments: Optional[dict]) -> Optional[dict]:
    base = {"v": PAYLOAD_VERSION, "widget": "elements", "link": links.elements_url()}
    if isinstance(body.get("items"), list):
        items = [e for e in (_element(r) for r in body["items"][:ITEMS_MAX]) if e]
        total = _int(body.get("count"))
        return {**base, "mode": "list", "items": items, "total": total if total is not None else len(items)}
    item = _element(body.get("item"))
    if item is None:
        return None
    payload = {**base, "mode": "item", "item": item}
    if tool == "save_element":
        payload["saved"] = "created" if body.get("created") is True else "updated"
    return payload


BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], Optional[dict]]] = {
    "list_elements": elements_payload,
    "save_element": elements_payload,
}

__all__ = ["BUILDERS", "ELEMENTS_KEYS", "ELEMENT_KEYS", "FILE_KEYS", "elements_payload"]
