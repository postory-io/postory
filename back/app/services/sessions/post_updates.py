"""A staged edit applied to its board post — the one merge both callers share.

An edit branch stages ``_pending_update:<post_id>`` (``agents/tools/post_core.
persist_post_update``, plus the re-adapted network versions of
``pipeline/edit_versions``); after the run ``agent_runner`` merges it into
``state["posts"]``, and ``agent_run_rescue`` does the same for a run that died
before its merge. Both apply it through :func:`merge_post_update`, so a field an
edit stages reaches the board on either path.
"""

from __future__ import annotations

from typing import Any, Mapping

#: Fields an update carries that replace the post's own when present
#: (``saved_revision``: the turn wrote the edit onto the card's saved draft too,
#: ``pipeline/edit_drafts``; ``model``: the model that wrote the new text).
#: ``language`` / ``language_text``: an edit that changed the post's language restamps it.
#: ``own_versions``: the accounts whose own version the user made (:data:`OWN_VERSIONS_KEY`).
_COPIED = ("requested_char_limit", "content_platform", "per_connection_settings", "saved_revision", "model",
           "language", "language_text", "own_versions", "part_delays")

#: A board post's accounts whose own version the user made — the card's "Edit only for @handle",
#: an agent edit "just for @x", a dictated text: an edit of the shared text
#: never re-adapts them, as the card's All tab never rewrites an own version. A post-level key, not a
#: settings entry's, so a draft pull (which compares the settings) neither sees it nor drops it.
#: An id counts only while its account holds an own version (:func:`own_version_ids`).
OWN_VERSIONS_KEY = "own_versions"


def own_version_ids(post: Mapping[str, Any]) -> list[str]:
    """The accounts of ``post`` marked as holding the user's own version, that still hold one."""
    from app.services.post_variants import has_own_version

    settings = post.get("per_connection_settings") or {}
    return [str(i) for i in dict.fromkeys(post.get(OWN_VERSIONS_KEY) or [])
            if has_own_version(settings.get(str(i)))]


def own_text(entry: Mapping[str, Any] | None) -> tuple:
    """An account's own text as compared: its parts, else its text (None when it has none)."""
    from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY

    entry = entry or {}
    parts = entry.get(PARTS_OVERRIDE_KEY)
    return (tuple(parts) if isinstance(parts, list) and parts else None, entry.get(CONTENT_OVERRIDE_KEY))


def marked_own(post: Mapping[str, Any], add=(), drop=()) -> list[str]:
    """``post``'s own-version marks with ``add`` marked and ``drop`` unmarked (ids as strings)."""
    dropped = {str(i) for i in drop}
    marks = [i for i in own_version_ids(post) if i not in dropped]
    return list(dict.fromkeys([*marks, *(str(i) for i in add if str(i) not in dropped)]))


def thread_parts(parts: Any) -> list | None:
    """A board post's ``parts`` as every writer stores them: a thread's list, else None. A single post's text is
    its ``post`` alone — a one-entry list beside it was left old by the next text edit, and what reads parts first
    (a save, a version's base) took the old text."""
    return list(parts) if isinstance(parts, (list, tuple)) and len(parts) > 1 else None


def merge_post_update(current: Mapping[str, Any], update: Mapping[str, Any], now: str) -> dict:
    """``current`` with ``update`` applied: its text, its stamp, the fields it carries
    and, for a thread-structure update, the full parts list (:func:`thread_parts`: a
    single post keeps none)."""
    merged = {**current, "post": update["content"], "updated_at": update.get("updated_at") or now}
    for key in _COPIED:
        if key in update:
            merged[key] = update[key]
    if "parts" in update or current.get("parts"):
        merged["parts"] = thread_parts(update["parts"] if "parts" in update else current["parts"])
        merged["is_thread"] = merged["parts"] is not None
    return merged


__all__ = ["OWN_VERSIONS_KEY", "marked_own", "merge_post_update", "own_text", "own_version_ids", "thread_parts"]
