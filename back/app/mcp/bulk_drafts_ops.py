"""What ``bulk_drafts`` DOES — archive or delete up to 10 drafts in one call.

Archive is the MCP tool ``bulk_drafts`` (and ``POST /api/v1/drafts/bulk``
action ``archive``); delete is REST-only — the route's action ``delete`` runs
the operation ``bulk_delete_drafts`` (no AI app deletes for
good). An archive batch answers ``archive_url`` and says the user deletes
there, by hand, the posts that never went out (one that went out is
listed under Published and the Archive's delete refuses it).

**One call, no confirmation**: drafts are
the user's to change through their AI app without being asked first; an
archive lands in Postory's Archive, where the user restores it.

Each item goes through ``removal_ops.archive`` / ``delete`` — the single
tools' own guards (visible, a draft, no queued or in-flight delivery, a
post that was ever published is never deleted) — and answers on its own
line; one refused item never stops the rest. The WRITE bucket (DELETE for
deletes) is charged once for the whole list before anything changes, so a cap
that refuses refuses the batch, never half of it.

``_refusals`` is the one tuple of "this item was refused" exceptions every
per-item loop on this surface catches (``bulk_delivery_ops``,
``multi_publish``, ``reply_plan_ops``, ``reply_send_ops``).
"""

from __future__ import annotations

from fastapi import HTTPException

from app.mcp.errors import McpFailure, error_body
from app.mcp.gates import require_writer
from app.mcp.ratelimit import RateClass, take

MAX_ITEMS = 10
ACTIONS = ("archive", "delete")

_ARCHIVED_NOTE = "Tell the user the posts marked ok were moved to archive."
#: (``removal_ops.ARCHIVE_DELETE_NOTE``); REST words by ``hint_id``.
#: True of every post in the batch: ``restore_draft`` and the Archive take only one that never went out.
_DELETE_IN_ARCHIVE = (
    "Those that never went out: restore_draft restores them, and only the user can delete them "
    "permanently, by hand in the Postory Archive: {url} Those that went out are not restored; "
    "duplicate_draft copies one into a new draft."
)
BULK_ARCHIVED_HINT_ID = "bulk_delete_in_archive"


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _refusals():
    from app.services.plan_limits import LimitExceeded

    return (McpFailure, HTTPException, ValueError, LimitExceeded)


def run(caller, params: dict) -> dict:
    from app.mcp import removal_ops

    action, post_ids = params["action"], params["post_ids"]
    if action not in ACTIONS:
        # Both callers validate; an unknown value must never fall through to
        # the permanent-delete branch below.
        raise McpFailure(
            f"action must be one of: {', '.join(ACTIONS)}.", code="invalid_argument"
        )
    db = _session()
    try:
        user = require_writer(db, caller)
    finally:
        db.close()
    take(user.id, RateClass.DELETE if action == "delete" else RateClass.WRITE, cost=len(post_ids))
    results = []
    for index, post_id in enumerate(post_ids):
        line = {"index": index, "post_id": str(post_id)}
        try:
            if action == "archive":
                done = removal_ops.archive(caller, post_id)
                line.update(status=done["status"], message=done["message"])
            else:
                removal_ops.delete(caller, post_id)
                line["deleted"] = True
        except _refusals() as exc:
            results.append({**line, "ok": False, "error": error_body(exc)})
            continue
        results.append({**line, "ok": True})
    applied = sum(1 for line in results if line["ok"])
    body = {"action": action, "results": results, "applied": applied,
            "refused": len(results) - applied}
    if action == "archive" and applied:
        from app.mcp import links

        url = links.archive_url()
        body["archive_url"] = url
        body["note"] = f"{_ARCHIVED_NOTE} {_DELETE_IN_ARCHIVE.format(url=url)}"
        body["hint_id"] = BULK_ARCHIVED_HINT_ID
    return body


__all__ = ["ACTIONS", "MAX_ITEMS", "run"]
