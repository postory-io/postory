"""Where each of a Studio card's accounts already stands, for its version tabs.

A board card goes out as its shadow (``db_post_id``, its own "Post to …") or as its
saved draft (``saved_draft_id``), and one account at a time: a post published on X
can still be queued on Bluesky. The card's placement names one state for the card
(``board_view._placement``); :func:`sent_accounts` adds, per account, what the
claims refuse a new copy for (``publish/claims.refusal_for_copy``) — ``publishing``
(a Publish now still out, a thread waiting on its next part too), ``published``
(it went out), ``partial`` (a thread that failed after some parts went live) — so
that account's tab reads it and only the others offer a Queue. Read from the rows
``read_board`` already loaded: no query of its own.
"""

from __future__ import annotations

#: The stronger standing wins when an account has several deliveries.
_RANK = {"partial": 1, "publishing": 2, "published": 3}


def _task_kind(task) -> str | None:
    if task.status in ("pending", "publishing"):
        return "publishing"
    if task.status == "success":
        return "published"
    if task.status == "failed" and int(getattr(task, "published_part_count", 0) or 0) > 0:
        return "partial"
    return None


def _row_kind(row) -> str | None:
    if row.status == "published":
        return "published"
    if row.status in ("failed", "cancelled", "skipped") and int(getattr(row, "published_part_count", 0) or 0) > 0:
        return "partial"
    return None


def sent_accounts(tasks: list, rows: list) -> dict[str, str]:
    """``{connection_id: "publishing" | "published" | "partial"}`` from a card's
    Publish now deliveries (``PublishTask``, settled reads too) and its saved draft's
    scheduled ones (``ScheduledPost``)."""
    out: dict[str, str] = {}
    for item, kind in [(t, _task_kind(t)) for t in tasks] + [(r, _row_kind(r)) for r in rows]:
        cid = str(item.social_connection_id) if getattr(item, "social_connection_id", None) else None
        if cid and kind and _RANK[kind] > _RANK.get(out.get(cid, ""), 0):
            out[cid] = kind
    return out


__all__ = ["sent_accounts"]
