"""The feed of what changed for one user since a cursor.

Database triggers keep one row per record in ``sync_changes``, for users in
``sync_journals`` alone. A feed says only WHICH records to look at; what they hold now is read from
their own tables, so reading one twice costs a read and never an error.

A cursor is ``"<xid>.<seq>"``. Reads stop below the oldest transaction still open: sequence numbers
are given before commit, and a cursor past an open one would miss its change for good.
"""

import logging
import time
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

#: A record's own save takes a moment; a link does not wait longer for a stuck one.
WRITERS_WAIT = 5.0

POST, LABEL, FOLDER, MEDIA, SKILL = "post", "label", "folder", "media", "skill"
KINDS = (LABEL, FOLDER, MEDIA, SKILL, POST)

_TABLES = {POST: "posts", LABEL: "post_labels", FOLDER: "media_folders", MEDIA: "media_assets", SKILL: "skills"}


@dataclass(frozen=True)
class Change:
    kind: str
    id: UUID
    #: Seconds since the change: the two servers' clocks need not agree.
    age: float
    deleted: bool
    swept: bool


@dataclass(frozen=True)
class Page:
    changes: list[Change]
    cursor: str
    more: bool


def sweeping(db: Session) -> None:
    """What this transaction deletes frees room here; the other side keeps its own."""
    db.execute(text("SELECT set_config('postory.sweep', 'on', true)"))


def start(db: Session, user_id) -> None:
    """Note this user's changes from now on, and everything they have already. Commits.

    The journal row is committed before the records are read: one written in between is noted by its
    trigger. One whose trigger ran before that commit is noted by neither, so those writers are waited
    for. Run again, it adds only what is not noted yet.
    """
    begun = db.execute(
        text("INSERT INTO sync_journals (user_id) VALUES (:u) ON CONFLICT DO NOTHING"), {"u": str(user_id)}
    ).rowcount
    db.commit()
    if begun:
        _wait_for_writers(db)
    for kind, table in _TABLES.items():
        db.execute(
            text(
                f"INSERT INTO sync_changes (user_id, kind, row_id, xid, seq, changed_at)"
                f" SELECT user_id, :kind, id, pg_current_xact_id(), nextval('sync_changes_seq'),"
                f" {'updated_at' if table in ('posts', 'skills') else 'now()'} FROM {table} WHERE user_id = :u"
                f" ON CONFLICT DO NOTHING"
            ),
            {"u": str(user_id), "kind": kind},
        )
        db.commit()


def _wait_for_writers(db: Session) -> None:
    """Until every transaction writing these records now has ended, ``WRITERS_WAIT`` seconds at most."""
    writers = text(
        "SELECT virtualtransaction FROM pg_locks WHERE locktype = 'relation' AND mode = 'RowExclusiveLock'"
        " AND granted AND pid <> pg_backend_pid()"
        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        " AND relation = ANY(CAST(:tables AS regclass[]))"
    )
    until = time.monotonic() + WRITERS_WAIT
    waited = None
    while True:
        now = set(db.execute(writers, {"tables": list(_TABLES.values())}).scalars())
        db.commit()  # no transaction is held while waiting
        waited = now if waited is None else waited & now
        if not waited:
            return
        if time.monotonic() > until:
            logger.warning("A journal began beside a writer still open after %s s", WRITERS_WAIT)
            return
        time.sleep(0.05)


def stop(db: Session, user_id) -> None:
    """Forget the user's journal (its rows go with it). No commit."""
    db.execute(text("DELETE FROM sync_journals WHERE user_id = :u"), {"u": str(user_id)})


def _parse(cursor: Optional[str]) -> tuple[int, int]:
    """A cursor, or the beginning for none and for one nobody here wrote."""
    xid, _, seq = (cursor or "").partition(".")
    if xid.isdecimal() and seq.isdecimal() and len(xid) < 20 and len(seq) < 19:
        return int(xid), int(seq)
    return 0, 0


def read(db: Session, user_id, cursor: Optional[str], limit: int = 100) -> Page:
    """What changed after ``cursor``, oldest first. Starts over when the cursor is from a later life of
    this database (it was restored from a backup)."""
    floor, ceiling = (
        int(value) for value in db.execute(
            text("SELECT pg_snapshot_xmin(s)::text, pg_snapshot_xmax(s)::text FROM pg_current_snapshot() s")
        ).one()
    )
    xid, seq = _parse(cursor)
    if xid > ceiling:
        xid, seq = 0, 0
    if xid == 0:
        # Rows a restored backup brought carry numbers this server has not reached yet.
        db.execute(
            text(
                "UPDATE sync_changes SET xid = pg_current_xact_id(), seq = nextval('sync_changes_seq')"
                " WHERE user_id = :u AND xid >= CAST(:ceiling AS text)::xid8 AND xid <> pg_current_xact_id()"
            ),
            {"u": str(user_id), "ceiling": str(ceiling)},
        )
    rows = db.execute(
        text(
            "SELECT kind, row_id, xid::text AS xid, seq, deleted, swept,"
            " greatest(0, extract(epoch FROM clock_timestamp() - changed_at)) AS age"
            " FROM sync_changes WHERE user_id = :u"
            " AND (xid, seq) > (CAST(:xid AS text)::xid8, CAST(:seq AS bigint))"
            " AND xid < CAST(:floor AS text)::xid8"
            " ORDER BY sync_changes.xid, sync_changes.seq LIMIT :limit"
        ),
        {"u": str(user_id), "xid": str(xid), "seq": seq, "floor": str(floor), "limit": limit},
    ).all()
    changes = [Change(r.kind, r.row_id, float(r.age), r.deleted, r.swept) for r in rows]
    if len(rows) == limit:
        return Page(changes, f"{rows[-1].xid}.{rows[-1].seq}", True)
    return Page(changes, f"{max(floor, xid)}.{seq if xid >= floor else 0}", False)


def change_of(db: Session, user_id, kind: str, row_id) -> Optional[Change]:
    """The last change of one record, if it is noted."""
    r = db.execute(
        text(
            "SELECT deleted, swept, greatest(0, extract(epoch FROM clock_timestamp() - changed_at)) AS age"
            " FROM sync_changes WHERE user_id = :u AND kind = :k AND row_id = :r"
        ),
        {"u": str(user_id), "k": kind, "r": str(row_id)},
    ).one_or_none()
    return Change(kind, row_id, float(r.age), r.deleted, r.swept) if r else None
