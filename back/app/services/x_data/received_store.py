"""Writing received replies: one upsert per page, counted from RETURNING.

``ingest.py``'s two rules carry over, because they are what makes the bill
honest:

* **"new" is ``xmax = 0``** — genuinely inserted, never merely touched by the
  ``DO UPDATE``. The received-replies stream bills exactly that count
  (``pricing.billable_units``), so a reply seen again costs nothing;
* **every write is fenced** — ``write_fence.lock_connection`` then
  ``require_active_run``, so a cancelled or reaped run cannot write a row after
  it landed. The one run-less writer is the chat's live read of a single post
  (``received_live``): the connection lock alone (``run_id`` None). A new row
  pages ``reply.received`` on either path (``webhooks.events.replies_received``).

Unlike the archive, a sighting DOES update a stored row: its metrics and
``last_seen_at`` move, and a reply that renders again is available again. What a
later page cannot do is lose what an earlier one learned — ``context``,
``parent_text`` and the answer are COALESCEd, and ``import_run_id`` keeps the
run that first saw the row.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import and_, bindparam, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.x_received_reply import XReceivedReply

from .write_fence import lock_connection, require_active_run

_CONSTRAINT = "uq_x_received_replies_connection_post"

#: Columns a later sighting refreshes outright.
_FRESH = (
    "text", "lang", "likes", "reposts", "replies", "quotes", "views", "media_type",
    "media_urls", "is_quote_post", "permalink", "section", "author_username",
    "author_display_name", "author_avatar_url", "author_followers", "author_verified",
    "last_seen_at",
)
#: Columns a later sighting may fill but never blank.
_KEEP = ("context", "parent_text", "parent_posted_at", "conversation_id", "author_id")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fence(db: Session, connection, run_id) -> None:
    """The connection's lock, and the run's when there is one: ``run_id`` None is
    the chat's live read of ONE post (``received_live``), which belongs to no run —
    it writes under the connection lock alone, as a sighting a run would make."""
    lock_connection(db, connection)
    if run_id is not None:
        require_active_run(db, run_id, connection_id=connection.id)


def upsert_received(db: Session, connection, run_id, rows: list[dict]) -> set[str]:
    """Upsert one page's received rows. Returns the ids genuinely INSERTED."""
    unique: dict[str, dict] = {}
    for row in rows or []:
        unique.setdefault(row["platform_post_id"], row)
    if not unique:
        return set()
    _fence(db, connection, run_id)
    now = _now()
    payload = [
        {
            "user_id": connection.user_id,
            "social_connection_id": connection.id,
            "import_run_id": run_id,
            **row,
            "first_seen_at": now,
            "last_seen_at": now,
            "unavailable_at": None,
        }
        for row in unique.values()
    ]
    stmt = pg_insert(XReceivedReply).values(payload)
    table = XReceivedReply.__table__.c
    set_ = {key: stmt.excluded[key] for key in _FRESH}
    set_.update({key: func.coalesce(stmt.excluded[key], table[key]) for key in _KEEP})
    set_["answered_reply_id"] = func.coalesce(table.answered_reply_id, stmt.excluded.answered_reply_id)
    set_["answered_at"] = func.coalesce(table.answered_at, stmt.excluded.answered_at)
    set_["root_is_mine"] = table.root_is_mine | stmt.excluded.root_is_mine
    # It rendered, so it is available again.
    set_["unavailable_at"] = None
    stmt = stmt.on_conflict_do_update(constraint=_CONSTRAINT, set_=set_)
    returned = db.execute(
        stmt.returning(
            XReceivedReply.platform_post_id, literal_column("(xmax = 0)").label("inserted")
        )
    ).fetchall()
    inserted = {str(pid) for pid, was_inserted in returned if was_inserted}
    if inserted:  # the user's webhooks, same commit; a live read (run_id None) too
        from app.services.webhooks import events as webhook_events

        webhook_events.replies_received(db, connection, run_id, [r for k, r in unique.items() if str(k) in inserted])
    db.commit()
    return inserted


def mark_answered(
    db: Session, connection, run_id, answers: dict[str, tuple[str, Optional[datetime]]]
) -> int:
    """Stamp the user's answer on stored rows that do not carry one yet."""
    if not answers:
        return 0
    _fence(db, connection, run_id)
    table = XReceivedReply.__table__
    # Core, executemany: one statement for the page's answers, no ORM identity map.
    stmt = (
        update(table)
        .where(
            table.c.social_connection_id == connection.id,
            table.c.platform_post_id == bindparam("b_pid"),
            table.c.answered_reply_id.is_(None),
        )
        .values(answered_reply_id=bindparam("b_aid"), answered_at=bindparam("b_at"))
    )
    params = [
        {"b_pid": pid, "b_aid": answer_id, "b_at": answered_at}
        for pid, (answer_id, answered_at) in answers.items()
    ]
    result = db.connection().execute(stmt, params)
    db.commit()
    return max(0, int(result.rowcount or 0))


def mark_unavailable(db: Session, connection, run_id, ids: Iterable[str]) -> int:
    """X tombstoned these ("This Post is unavailable") — keep the row, say so."""
    wanted = sorted({str(i) for i in ids or () if i})
    if not wanted:
        return 0
    _fence(db, connection, run_id)
    result = db.execute(
        update(XReceivedReply)
        .where(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.platform_post_id.in_(wanted),
            XReceivedReply.unavailable_at.is_(None),
        )
        .values(unavailable_at=_now())
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return int(result.rowcount or 0)


def stored_ids(db: Session, connection_id, ids: Iterable[str]) -> set[str]:
    wanted = sorted({str(i) for i in ids or () if i})
    if not wanted:
        return set()
    rows = db.execute(
        select(XReceivedReply.platform_post_id).where(
            and_(
                XReceivedReply.social_connection_id == connection_id,
                XReceivedReply.platform_post_id.in_(wanted),
            )
        )
    ).scalars()
    return {str(r) for r in rows}


def newest_received_id(db: Session, connection_id) -> Optional[int]:
    """The highest stored X id — the ``since_id`` a search hint starts after."""
    rows = db.execute(
        select(XReceivedReply.platform_post_id)
        .where(XReceivedReply.social_connection_id == connection_id)
        .order_by(XReceivedReply.posted_at.desc())
        .limit(50)
    ).scalars()
    ids = [int(r) for r in rows if str(r).isdigit()]
    return max(ids) if ids else None
