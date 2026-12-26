"""A comment added to a post that already went out: its mark on the delivery row.

``live_comment.add_comment`` puts one more part on a delivered row (``published`` /
``success``), a comment under part 1, with the time it goes on the row's part cursor,
and the ordinary scanner sends it (``tasks/publisher/continuation``). While it waits the
row stays delivered, for the post is live: every list, count and guard reads it as
before. It is ``publishing`` only from the scanner's claim to the comment's end. The
delivery itself was over and reported: its date, webhook event, Auto-plug, notification
and archive stay as they were. ``confirmed_settings["added_comment"]`` on the row says so:

* ``open`` — the comment is on its way; every end of the row (sent, stopped, failed)
  goes through :func:`settle`, which gives the row its delivered state back;
* ``settled_at`` — when the post itself went out, restored then;
* ``added_at`` — which comment it is: each one that fails is told once;
* ``grant_id`` / ``grant_version`` — the AI app or key that added it, checked again
  before it goes; none: the owner did, whoever published the post.

A row still on its way when the comment came (a thread between parts) is not
re-opened: ``pinned`` alone, so its worker sends the parts on the row, the added one
too, and not the draft's (``tasks/publisher/parts.resolve_scheduled_parts``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

KEY = "added_comment"
#: What the web app reads in place of the platform's code (``shown_code``); never stored.
COMMENT_NOT_SENT = "comment_not_sent"


def _entry(row) -> Optional[dict]:
    settings = getattr(row, "confirmed_settings", None)
    entry = settings.get(KEY) if isinstance(settings, dict) else None
    return entry if isinstance(entry, dict) else None


def is_open(row) -> bool:
    """The post went out and a comment added since is still on its way."""
    return bool((_entry(row) or {}).get("open"))


def delivered_status(row_or_model) -> str:
    """What a delivered row of this table reads."""
    return "published" if row_or_model.__tablename__ == "scheduled_posts" else "success"


def pinned(row) -> bool:
    """The row's own parts are what goes out, not the draft's."""
    return _entry(row) is not None


def was_reported(row) -> bool:
    """The row's post was reported as out before its comment was."""
    return bool((_entry(row) or {}).get("settled_at"))


def failed(row) -> bool:
    """The post is live and its last added comment did not go out (``row.failure_code`` says why)."""
    return bool(getattr(row, "failure_code", None)) and was_reported(row) and not is_open(row)


def shown_code(row) -> Optional[str]:
    """The row's ``failure_code`` as the web app reads it: a comment that failed is no thread stopped part-way."""
    return COMMENT_NOT_SENT if failed(row) else row.failure_code


def alert_key(row) -> Optional[str]:
    """The dedup key of a failed comment's alert, one per comment. None: the failure is the delivery's own."""
    if row is None or not was_reported(row):
        return None
    added_at = (_entry(row) or {}).get("added_at")
    return f"comment:{row.id}:{int(datetime.fromisoformat(added_at).timestamp() * 1000) if added_at else 0}"


def _mark(row, entry: dict) -> None:
    row.confirmed_settings = {**(row.confirmed_settings or {}), KEY: entry}


def mark_open(row, *, went_out_at: Optional[datetime], grant=None) -> None:
    """``grant``: ``(grant id, token version)`` of the app or key that adds it."""
    entry = {
        "open": True, "settled_at": went_out_at.isoformat() if went_out_at else None,
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    if grant is not None:
        entry.update(grant_id=str(grant[0]), grant_version=int(grant[1] or 0))
    _mark(row, entry)


def mark_pinned(row) -> None:
    if not pinned(row):
        _mark(row, {"pinned": True})


def denial(db, row) -> Optional[str]:
    """Why an open comment may not go (``mcp_authorization``'s ``DENIAL_*``), or None."""
    from app.services import cloud_copies
    from app.services.publish.mcp_authorization import DENIAL_DENIED, DENIAL_PAUSED, grant_denial, is_mcp_delivery

    entry = _entry(row) or {}
    if not entry.get("grant_id"):
        return None if is_mcp_delivery(row) else cloud_copies.delivery_denial(db, row)
    why = grant_denial(db, user_id=row.user_id, grant_id=entry["grant_id"], token_version=entry.get("grant_version"))
    return None if why is None else DENIAL_PAUSED if why == "paused" else DENIAL_DENIED


def settle(db, row, *, failure_code: Optional[str] = None, error: Optional[str] = None) -> None:
    """The comment's end, whatever it was: the row is the delivered post again, on its
    own date, and what X counted for the comment is charged or given back. A comment
    that failed leaves its reason on the row, as a stopped thread does
    (``chain.stop_chain``). The caller commits."""
    from app.models.scheduled_post import ScheduledPost
    from app.services import publish_credits

    entry = dict(_entry(row) or {})
    went_out_at = datetime.fromisoformat(entry["settled_at"]) if entry.get("settled_at") else None
    row.status = delivered_status(row)
    if isinstance(row, ScheduledPost):
        row.published_at = went_out_at or row.published_at
        row.next_retry_at = None
    else:
        row.completed_at = went_out_at or row.completed_at
    row.next_part_at = None
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    row.failure_code = failure_code
    row.last_error = error[:1000] if error else None
    row.media_reason = None
    _mark(row, {**entry, "open": False})
    publish_credits.settle_added_comments(db, row)


__all__ = [
    "COMMENT_NOT_SENT", "KEY", "alert_key", "delivered_status", "denial", "failed", "is_open", "mark_open",
    "mark_pinned", "pinned", "settle", "shown_code", "was_reported",
]
