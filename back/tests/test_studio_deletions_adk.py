"""Real ADK-session deletion tombstones on the same Postgres transaction."""

import asyncio
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import pytest
from sqlalchemy import text

from app.models.studio_deletion import StudioDeletion
from app.services.adk_session import delete_all_user_sessions, delete_session
from tests.support.concurrency import race_engine
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.test_adk_session_queries import adk_db  # noqa: F401

pytestmark = pytest.mark.integration


def _tombstones(user_id, session_id):
    with race_engine().connect() as conn:
        return conn.execute(
            text("SELECT kind, object_id, surface, user_turns, has_first_message, run_count "
                 "FROM studio_deletions WHERE user_id = CAST(:uid AS uuid) AND object_id = :sid"),
            {"uid": str(user_id), "sid": session_id},
        ).mappings().all()


def test_non_uuid_chat_id_without_user_row_records_content_free_tombstone(adk_db):
    user_id = uuid.uuid4()  # ADK permits a user id with no users row.
    session_id = adk_db.seed(
        user_id, session_id=f"e2e-{uuid.uuid4().hex[:8]}",
        state={"surface": "assistant", "last_message": "private first prompt"},
        messages=[("user", "private turn")],
    )
    with race_engine().begin() as conn:
        conn.execute(
            text("INSERT INTO agent_requests (id, user_id, session_id, status) "
                 "VALUES (:id, :uid, :sid, 'success')"),
            {"id": uuid.uuid4(), "uid": user_id, "sid": session_id},
        )

    assert asyncio.run(delete_session(user_id, session_id)) is True

    rows = _tombstones(user_id, session_id)
    assert len(rows) == 1
    assert dict(rows[0]) == {
        "kind": "ai", "object_id": session_id, "surface": "assistant",
        "user_turns": 1, "has_first_message": True, "run_count": 1,
    }
    assert "private" not in str(dict(rows[0]))


def test_studio_chat_delete_route_writes_tombstone_on_real_adk_tables(
    client, db, user, as_user, adk_db, fake_redis,
):
    sid = adk_db.seed(
        user.id,
        state={"surface": "posts", "last_message": "private first message"},
        messages=[("user", "private turn")],
    )

    response = client.delete(f"/api/sessions/{sid}", headers=as_user)

    assert response.status_code == 204
    rows = _tombstones(user.id, sid)
    assert len(rows) == 1
    assert rows[0]["surface"] == "posts"
    assert rows[0]["user_turns"] == 1
    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 404
    assert len(_tombstones(user.id, sid)) == 1


def test_local_studio_delete_is_counted(
    client, db, user, as_user, adk_db, fake_redis,
):
    sid = adk_db.seed(user.id, state={"surface": "posts"}, messages=[("user", "turn")])

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204

    facts = db.query(StudioDeletion).filter(StudioDeletion.user_id == user.id).all()
    assert sorted((row.kind, row.surface, row.user_turns) for row in facts) == [("ai", "posts", 1)]


def test_same_chat_id_for_two_users_gets_two_tombstones(adk_db):
    first_user, second_user = uuid.uuid4(), uuid.uuid4()
    shared_id = f"same-{uuid.uuid4().hex[:10]}"
    adk_db.seed(first_user, session_id=shared_id, messages=[("user", "first")])
    adk_db.seed(second_user, session_id=shared_id, messages=[("user", "second")])

    assert asyncio.run(delete_session(first_user, shared_id)) is True
    assert len(_tombstones(first_user, shared_id)) == 1
    assert len(_tombstones(second_user, shared_id)) == 0
    assert asyncio.run(delete_session(second_user, shared_id)) is True
    assert len(_tombstones(second_user, shared_id)) == 1


def test_created_but_unsent_chat_keeps_first_message_fact(adk_db):
    user_id = uuid.uuid4()
    sid = adk_db.seed(user_id, state={"surface": "posts", "last_message": "typed but refused"})

    assert asyncio.run(delete_session(user_id, sid)) is True

    row = _tombstones(user_id, sid)[0]
    assert row["user_turns"] == 0
    assert row["has_first_message"] is True


def test_repeated_and_concurrent_chat_delete_write_one_tombstone(adk_db):
    user_id = uuid.uuid4()
    session_id = adk_db.seed(user_id, messages=[("user", "one")])
    gate = Barrier(2)

    def delete_together():
        gate.wait(timeout=5)
        return asyncio.run(delete_session(user_id, session_id))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: delete_together(), range(2)))
    assert sorted(results) == [False, True]
    assert asyncio.run(delete_session(user_id, session_id)) is False
    assert len(_tombstones(user_id, session_id)) == 1


@pytest.mark.serial
@pytest.mark.xdist_group("serial")
@pytest.mark.slow
def test_delete_waits_for_appended_turn_then_counts_it(adk_db):
    """The append owns the session lock before its user event commits."""
    user_id = uuid.uuid4()
    session_id = adk_db.seed(user_id)
    params = {"uid": str(user_id), "sid": session_id}
    with race_engine().connect() as holder:
        transaction = holder.begin()
        holder_pid = holder.execute(text("SELECT pg_backend_pid()")).scalar_one()
        holder.execute(
            text("SELECT id FROM sessions WHERE app_name='postory' AND user_id=:uid "
                 "AND id=:sid FOR UPDATE"), params,
        ).one()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(lambda: asyncio.run(delete_session(user_id, session_id)))
            deadline = time.monotonic() + 5
            blocked = False
            while time.monotonic() < deadline:
                with race_engine().connect() as probe:
                    blocked = probe.execute(
                        text("SELECT EXISTS (SELECT 1 FROM pg_stat_activity a "
                             "WHERE :pid = ANY(pg_blocking_pids(a.pid)))"),
                        {"pid": holder_pid},
                    ).scalar_one()
                if blocked:
                    break
                if future.done():
                    future.result()
                    break
                time.sleep(0.05)
            assert blocked, "delete never waited on the session row lock"
            try:
                holder.execute(
                    text("INSERT INTO events (id, app_name, user_id, session_id, invocation_id, "
                         "timestamp, event_data) VALUES (:id, 'postory', :uid, :sid, :inv, "
                         "CURRENT_TIMESTAMP, CAST(:data AS jsonb))"),
                    {**params, "id": f"t001-{uuid.uuid4().hex}", "inv": "t001-probe",
                     "data": '{"author":"user"}'},
                )
                transaction.commit()
            finally:
                if transaction.is_active:
                    transaction.rollback()
            assert future.result(timeout=5) is True
    rows = _tombstones(user_id, session_id)
    assert len(rows) == 1 and rows[0]["user_turns"] == 1


def test_failed_tombstone_insert_rolls_back_session_and_events(adk_db):
    user_id = uuid.uuid4()
    session_id = adk_db.seed(user_id, messages=[("user", "kept")])

    with patch("app.services.adk_session_queries.uuid4", side_effect=RuntimeError("injected")):
        with pytest.raises(RuntimeError, match="injected"):
            asyncio.run(delete_session(user_id, session_id))

    with race_engine().connect() as conn:
        params = {"uid": str(user_id), "sid": session_id}
        assert conn.execute(text("SELECT count(*) FROM sessions WHERE user_id=:uid AND id=:sid"), params).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM events WHERE user_id=:uid AND session_id=:sid"), params).scalar() == 1
    assert _tombstones(user_id, session_id) == []


def test_account_adk_purge_removes_late_tombstone_without_user_row(adk_db):
    user_id = uuid.uuid4()
    session_id = adk_db.seed(user_id, messages=[("user", "turn")])
    assert asyncio.run(delete_session(user_id, session_id)) is True
    assert len(_tombstones(user_id, session_id)) == 1

    assert asyncio.run(delete_all_user_sessions(user_id)) == 0

    assert _tombstones(user_id, session_id) == []
