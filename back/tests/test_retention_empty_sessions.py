"""The empty-session sweep, against the real ADK tables.

`purge_empty_stale_sessions` is the retention half of A25: creating a chat wrote a
row into ADK's `sessions` table and nothing ever removed it. The sweep is scoped
hard on purpose — deleting a chat someone is mid-conversation in would be far worse
than the growth it fixes — so what actually needs proving is what it *keeps*.

That cannot be proved against a stand-in table. The rule turns on "has no events",
and `events` is ADK-shaped: hand-rolling a row there would pin our idea of ADK's
schema instead of ADK's. So this file drives the real service, like
`test_adk_session_queries.py` does, and pays that file's two prices: rows commit
outside the per-test rollback (the fixture deletes exactly the ids it made) and the
event loop `asyncio.run` clears has to be put back.

The `to_regclass` fallback — celery-beat on a database ADK has never touched — is
covered in `test_retention_purge.py` instead, where the tables are absent.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.tasks.retention import ADK_APP_NAME, EMPTY_SESSION_DAYS, purge_empty_stale_sessions
from tests.factories.adk_db_sessions import (
    adk_db_service,
    delete_adk_sessions,
    install_adk_db_service,
    make_db_adk_session,
)

pytestmark = pytest.mark.integration


def _parked_event_loop():
    """The loop currently installed as "the" event loop, without creating one."""
    local = getattr(asyncio.get_event_loop_policy(), "_local", None)
    return getattr(local, "_loop", None)


def _age(session_id: str, when: datetime) -> None:
    """Push both timestamps into the past — the sweep reads create_time AND
    update_time, and `create_session` stamps "now" on both."""
    from tests.support.concurrency import race_engine

    with race_engine().connect() as conn:
        conn.execute(
            text("UPDATE sessions SET create_time = :ts, update_time = :ts WHERE id = :sid"),
            {"ts": when.replace(tzinfo=None), "sid": session_id},
        )
        conn.commit()


@pytest.fixture()
def adk_db(monkeypatch, db):
    """Seeded ADK rows, torn down without deadlocking against the test's own locks.

    ``db`` is requested here for its *teardown ordering*, not its value. Every test
    in this file calls ``purge_empty_stale_sessions(db)``, which issues a DELETE
    inside the ``db`` fixture's never-committed transaction and therefore holds row
    locks on ``sessions`` until that transaction ends. Teardown runs in reverse
    setup order, so without this dependency ``delete_adk_sessions`` — on a separate
    connection — would try to delete those same rows while the locks were still
    held, and neither side could proceed: the DELETE waits on the lock, and the
    lock waits for a teardown that is blocked on the DELETE. That wedged a full
    suite run for 1h53m.

    Depending on ``db`` makes it set up first and torn down last, and the explicit
    rollback below releases the locks before anything else tries to take them.
    """
    parked = _parked_event_loop()
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    created: list[str] = []

    def seed(user_id, *, age_days: float | None = None, **kw) -> str:
        sid = make_db_adk_session(service, str(user_id), **kw)
        created.append(sid)
        if age_days is not None:
            _age(sid, datetime.now(timezone.utc) - timedelta(days=age_days))
        return sid

    try:
        yield SimpleNamespace(seed=seed, service=service)
    finally:
        db.rollback()
        delete_adk_sessions(created)
        asyncio.set_event_loop(parked)


def _surviving(db, ids: list[str]) -> set[str]:
    """Which of `ids` the sweep left behind. Read through the test's own session, so
    it sees the (uncommitted, and therefore reverted at teardown) deletes."""
    rows = db.execute(
        text("SELECT id FROM sessions WHERE app_name = :app"), {"app": ADK_APP_NAME}
    ).all()
    return {r[0] for r in rows} & set(ids)


def test_only_never_used_stale_sessions_are_swept(db, adk_db):
    """One row goes and three stay. Each survivor is a different reason to survive,
    and each is a way the sweep could destroy real chat history if it drifted."""
    uid = uuid.uuid4()
    old = EMPTY_SESSION_DAYS + 1

    abandoned = adk_db.seed(uid, age_days=old)
    talked = adk_db.seed(uid, age_days=old, messages=[("user", "hi"), ("model", "hello")])
    named = adk_db.seed(uid, age_days=old, state={"last_message": "hi"})
    fresh = adk_db.seed(uid, age_days=1)

    purge_empty_stale_sessions(db)

    assert _surviving(db, [abandoned, talked, named, fresh]) == {talked, named, fresh}
    assert db.execute(
        text("SELECT count(*) FROM studio_deletions WHERE user_id = :uid AND object_id = :sid"),
        {"uid": uid, "sid": abandoned},
    ).scalar() == 0


def test_a_session_on_the_cusp_of_the_window_is_kept(db, adk_db):
    """The window is a floor, not a rounding. A row one hour younger than the cutoff
    stays — otherwise "7 days" would quietly mean "about a week"."""
    uid = uuid.uuid4()
    borderline = adk_db.seed(uid, age_days=EMPTY_SESSION_DAYS - (1 / 24))

    purge_empty_stale_sessions(db)

    assert _surviving(db, [borderline]) == {borderline}


def test_sweep_stays_inside_our_app_name(db, adk_db):
    """ADK's tables are keyed by app_name; another app's rows are not ours to reap."""
    uid = uuid.uuid4()
    foreign = adk_db.seed(uid, age_days=EMPTY_SESSION_DAYS + 1)
    from tests.support.concurrency import race_engine

    with race_engine().connect() as conn:
        conn.execute(
            text("UPDATE sessions SET app_name = 'someone_else' WHERE id = :sid"),
            {"sid": foreign},
        )
        conn.commit()

    purge_empty_stale_sessions(db)

    rows = db.execute(
        text("SELECT count(*) FROM sessions WHERE id = :sid"), {"sid": foreign}
    ).scalar()
    assert rows == 1
