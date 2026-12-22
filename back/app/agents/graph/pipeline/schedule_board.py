"""What a SCHEDULE turn's results do to the board (``state["posts"]``).

A board post saved as a draft is that draft from then on (``saved_draft_id``), so
the board follows it:

* its card shows where the draft stands — ``placement`` on the board post
  (``{"state", "at", "connection_ids", "post_id"}``: ``draft_saved`` ·
  ``scheduled`` · ``queued`` · ``publishing``), written from this turn's ok
  results and read by every session response (``sessions/detail.py``); the
  session's GET refreshes it from the calendar (``sessions/board_view.py``);
* a draft this turn archived (the archive offer's click, ``archive_offer``) leaves the
  board: the board post moves to the session's archive (``archived_posts``, as MANAGE's
  archive moves it, so its shadow is still purged with the session). It keeps its link and
  the deliveries its archive cancelled (``cancelled_delivery_ids``): a restore brings the
  draft itself back and re-arms them (``manage_archive.restore_saved``; it came back a loose
  copy before, tester1).

Matched by the result's ``session_post_id`` (a board op) or by the draft it names
(``post_id`` == the board post's ``saved_draft_id``, a calendar op). Results only,
never words.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.shared.selection import drop_from_selection

#: Board post key of its draft's standing (module docstring).
PLACEMENT_KEY = "placement"

#: Ok result codes → the placement they leave.
_PLACED = {
    "draft_saved": "draft_saved",
    "scheduled": "scheduled",
    "queued": "queued",
    "moved": "scheduled",
    "cancelled": "draft_saved",
    "publishing": "publishing",
}


def _match(posts: list[dict], result: dict) -> Optional[int]:
    session_post_id = result.get("session_post_id")
    post_id = result.get("post_id")
    for index, post in enumerate(posts):
        if session_post_id and str(post.get("id")) == str(session_post_id):
            return index
        if post_id and str(post.get("saved_draft_id") or "") == str(post_id):
            return index
    return None


def _placement(result: dict, previous: Optional[dict]) -> dict:
    # A draft given another day is a draft still (``studio_post_ops.move_draft``), never "scheduled" on its card.
    moved_draft = result["code"] == "moved" and (result.get("params") or {}).get("draft")
    state = "draft_saved" if moved_draft else _PLACED[result["code"]]
    keep = previous if isinstance(previous, dict) else {}
    at = result.get("at") if state in ("scheduled", "queued") else None
    ids = [str(i) for i in result.get("connection_ids") or [] if i]
    if result["code"] == "moved":
        # A move re-times one delivery: the post keeps its accounts.
        ids = list(keep.get("connection_ids") or ids)
    return {
        "state": state,
        "at": at,
        "connection_ids": ids,
        "post_id": result.get("post_id") or keep.get("post_id"),
    }


def _archived(results: list[dict]) -> dict[str, dict]:
    """The drafts this turn archived: ``{post_id: its result}``."""
    return {str(r["post_id"]): r for r in results if r.get("ok") and r.get("op") == "delete"
            and r.get("code") == "archived" and r.get("post_id")}


def settle_board(state: Any, results: list[dict]) -> None:
    """Apply this turn's results to the board (module docstring)."""
    from app.services.post_restore_order import remember_restore_position

    posts = [dict(p) for p in state.get("posts") or [] if isinstance(p, dict)]
    if not posts or not results:
        return
    changed = False
    for result in results:
        if not result.get("ok") or result.get("code") not in _PLACED:
            continue
        index = _match(posts, result)
        if index is None:
            continue
        posts[index][PLACEMENT_KEY] = _placement(result, posts[index].get(PLACEMENT_KEY))
        changed = True
    archived_by = _archived(results)
    leaving = [
        p for p in posts
        if str(p.get("saved_draft_id") or "") in archived_by
        or any(
            r.get("op") == "delete" and r.get("ok") and r.get("code") == "archived"
            and r.get("session_post_id") and str(r["session_post_id"]) == str(p.get("id"))
            for r in results
        )
    ]
    if leaving:
        archived = list(state.get("archived_posts") or [])
        now = datetime.now(timezone.utc).isoformat()
        # Every place read off the board before any card leaves, as ``archive_posts_core`` does: read after
        # earlier removals, each card past the first was one number off.
        board = list(posts)
        for post in leaving:
            remember_restore_position(board, post)
            posts = [p for p in posts if p.get("id") != post.get("id")]
            archive = archived_by.get(str(post.get("saved_draft_id") or ""))
            kept = {k: v for k, v in post.items() if k != PLACEMENT_KEY}
            if archive:  # still its draft, archived: a restore takes it back (module docstring)
                kept["cancelled_delivery_ids"] = [q.get("scheduled_post_id") for q in
                                                  (archive.get("params") or {}).get("cancelled") or []]
                if posts_on := (archive.get("params") or {}).get("cancelled_post_ids"):
                    kept["cancelled_delivery_post_ids"] = posts_on  # its shadow's too
            archived.append({**kept, "archived_at": now, "parent_id": post.get("parent_id") or post.get("id")})
            drop_from_selection(state, [post.get("id")], replace=False)
        state["archived_posts"] = archived
        changed = True
    if changed:
        state["posts"] = posts


__all__ = ["PLACEMENT_KEY", "settle_board"]
