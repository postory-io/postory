"""What code did to fit a new post to its hard cap, kept on its board post.

A post the writer could not fit is saved cut at the end (``post_runs.trimmed_to_fit``),
or a thread is given more parts or split where it breaks (``thread_fit.fit_note``). The
chat's reply says so from the run's result (``turn_notes.soft_accept_notes``); an AI app's
``generate_post`` answer reads it from the session post row (``mcp/generation_ops``), so the row keeps it
under :data:`FIT_KEY` — the note, a cut's numbers, the writer's ``shortfall`` (asked items the post
does not hold), and a digest of the text it was made on. A later
edit of that text (a chat turn, ``update_draft``, the composer) leaves the digest behind, and the
reader drops the fact (:func:`still_fits`).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

#: The board post's fit fact: ``{"digest", "note"?, "cut"?: {limit, kept_chars, dropped_chars}, "shortfall"?}``.
FIT_KEY = "fit"
#: A run result's cut numbers, staged onto the post by :func:`keep_fit` (not a reply line).
CUT_KEY = "cut"


def text_digest(parts: list[str]) -> str:
    """A short digest of a post's shared parts as saved (each stripped)."""
    raw = json.dumps([(part or "").strip() for part in parts], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def cut_fact(limit: int, platform: Optional[str], kept: str, whole: str) -> dict[str, int]:
    """How much a cut post kept and dropped, counted as its network counts (``services/post_length``)."""
    from app.agents.tools.post_limits import counting_platform
    from app.services.post_length import post_length

    counting = counting_platform(platform)
    kept_chars = post_length(counting, kept)
    return {"limit": int(limit), "kept_chars": kept_chars,
            "dropped_chars": max(post_length(counting, whole) - kept_chars, 0)}


def keep_fit(state: Any, result: dict[str, Any]) -> None:
    """Stage a saved post's fit facts (its result's ``fit_note``, ``cut`` and ``shortfall``) on its new board post."""
    cut = result.pop(CUT_KEY, None)
    note = result.get("fit_note")
    shortfall = (result.get("shortfall") or "").strip()
    post_id = result.get("post_id")
    if not result.get("success") or not post_id or not (note or cut or shortfall):
        return
    key = f"_pending_post:{post_id}"
    row = state.get(key)
    if not isinstance(row, dict):
        return
    fact: dict[str, Any] = {"digest": text_digest(row.get("parts") or [row.get("post") or ""])}
    if note:
        fact["note"] = note
    if isinstance(cut, dict):
        fact["cut"] = cut
    if shortfall:
        fact["shortfall"] = shortfall
    state[key] = {**row, FIT_KEY: fact}


def still_fits(fact: Any, parts: list[str]) -> Optional[dict[str, Any]]:
    """``fact`` when it was made on these parts (the post's shared text now), else None."""
    if not isinstance(fact, dict) or fact.get("digest") != text_digest(parts):
        return None
    return fact


__all__ = ["CUT_KEY", "FIT_KEY", "cut_fact", "keep_fit", "still_fits", "text_digest"]
