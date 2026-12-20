"""The sources a chat read and still holds: the last :data:`MAX_KEPT`, so a page or video the chat
comes back to is taken from here, never fetched or charged again.

The chat's current source stays in its own slot (``_parsed_content`` / ``_parsed_url`` /
``_parsed_meta``); a kept one moves back into it when its link is used again (:func:`restore`).
Keyed by URL, a YouTube video by its id, one entry a key, so parallel reads' state deltas merge.
A selection shared from the browser and a feed item's own words are no read page: never kept.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from app.agents.shared.browser_capture import SELECTION_SOURCE_TYPE
from app.agents.tools.link_tools.extract import PARSED_META_KEY, parsed_source_current
from app.utils.youtube_url import youtube_video_id

KEPT_SOURCES_KEY = "_kept_sources"
MAX_KEPT = 5
_NOT_PAGES = (SELECTION_SOURCE_TYPE, "feed_item", "postory_post", None)


def source_key(url: str) -> str:
    video_id = youtube_video_id(url)
    return f"youtube:{video_id}" if video_id else url


def _kept(state: Any) -> dict[str, dict]:
    kept = state.get(KEPT_SOURCES_KEY)
    return {k: v for k, v in kept.items() if isinstance(v, dict)} if isinstance(kept, dict) else {}


def _slot(state: Any) -> Optional[dict]:
    """The chat's current source as an entry, when it is a read page or video."""
    url, text, meta = state.get("_parsed_url"), state.get("_parsed_content"), state.get(PARSED_META_KEY)
    if not (url and text and isinstance(meta, dict)) or meta.get("source_type") in _NOT_PAGES:
        return None
    return {"url": url, "text": text, "meta": dict(meta)}


def remember(state: Any, entry: Optional[dict] = None) -> None:
    """Keep ``entry`` (the current source when None) as the newest, dropping the oldest past the limit."""
    entry = entry or _slot(state)
    if entry is None:
        return
    kept = {**_kept(state), source_key(entry["url"]): {**entry, "at": time.time()}}
    newest = sorted(kept.items(), key=lambda item: float(item[1].get("at") or 0))[-MAX_KEPT:]
    state[KEPT_SOURCES_KEY] = dict(newest)


def current_source(state: Any) -> Optional[dict]:
    """The current source before a new one takes its slot (a chat from before this list keeps it too)."""
    return _slot(state)


def find(state: Any, url: str) -> Optional[dict]:
    """The source the chat holds for ``url``, read by the current reader; None when it must be read."""
    key, slot = source_key(url), _slot(state)
    entry = slot if slot is not None and source_key(slot["url"]) == key else _kept(state).get(key)
    if entry is None or not entry.get("text") or not parsed_source_current({PARSED_META_KEY: entry.get("meta")}):
        return None
    return entry


def restore(state: Any, url: str) -> bool:
    """Make the source kept for ``url`` the chat's current one; False when none is kept."""
    entry = find(state, url)
    if entry is None:
        return False
    before = _slot(state)
    if before is not None and source_key(before["url"]) not in _kept(state):
        remember(state, before)
    state["_parsed_content"], state["_parsed_url"], state[PARSED_META_KEY] = entry["text"], url, entry["meta"]
    remember(state, {"url": url, "text": entry["text"], "meta": entry["meta"]})
    return True


__all__ = ["KEPT_SOURCES_KEY", "MAX_KEPT", "current_source", "find", "remember", "restore", "source_key"]
