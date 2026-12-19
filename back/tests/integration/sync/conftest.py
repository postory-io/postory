"""What the journal's tests share."""

import time

import pytest
from sqlalchemy import text

from app.services.sync import journal

#: Transactions other test processes hold in their own databases: the server counts them all together.
OTHERS = text(
    "SELECT pid, backend_xid::text FROM pg_stat_activity"
    " WHERE datname <> current_database() AND backend_xid IS NOT NULL"
)


@pytest.fixture(autouse=True)
def _only_this_database(monkeypatch):
    """A feed holds back what is newer than the oldest write still open on the server, other databases'
    too: the next sync reads it. A test reads once, so it waits for the writes its neighbours had open."""
    read = journal.read

    def patient(db, *args, **kwargs):
        before, until = set(map(tuple, db.execute(OTHERS))), time.monotonic() + 30
        while before and time.monotonic() < until:
            time.sleep(0.05)
            db.execute(text("SELECT pg_stat_clear_snapshot()"))
            before &= set(map(tuple, db.execute(OTHERS)))
        return read(db, *args, **kwargs)

    monkeypatch.setattr(journal, "read", patient)
