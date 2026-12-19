"""update_session_state must survive ADK's optimistic-concurrency guard.

ADK's DatabaseSessionService.append_event compares the in-memory session's
storage revision marker against the DB and raises a "session has been modified
in storage" StaleSessionError when another writer (e.g. the agent running in a
separate Celery worker) advanced the session between load and append.

Two layers guard against this:
1. A Redis-backed busy flag + delta queue, so an inline edit hitting the
   FastAPI process while a run is active in a Celery worker queues its delta
   (applied after the run) instead of writing mid-run.
2. A reload-and-retry backstop on the specific stale-session error, for the
   residual case where two inline edits race each other.

The service singleton at the bottom belongs to the same contract: `get_session_service`
memoises a `DatabaseSessionService` whose asyncpg connections are bound to the loop that
opened them, so every Celery task resets it before running.

The three raw-SQL helpers on this module (`list_sessions_paginated`, `delete_session`,
`delete_all_user_sessions`) are covered in `tests/test_adk_session_queries.py` — they need
real rows in the ADK-owned tables, which is a different fixture stack.
"""
import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from google.adk.errors import StaleSessionError

from app.services import adk_session
from app.services.adk_session import _APPEND_MAX_ATTEMPTS, update_session_state
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

STALE_MSG = (
    "The session has been modified in storage since it was loaded. "
    "Please reload the session before appending more events."
)


class FakeSession:
    def __init__(self):
        self.state: dict = {}
        self.events: list = []


class FakeService:
    """Fake DatabaseSessionService whose append_event fails a set number of times."""

    def __init__(self, fail_times: int, error: Exception | None = None):
        self.fail_times = fail_times
        self.error = error or StaleSessionError(STALE_MSG)
        self.get_calls = 0
        self.append_calls = 0

    async def get_session(self, app_name, user_id, session_id, config=None):
        self.get_calls += 1
        return FakeSession()

    async def append_event(self, session, event):
        self.append_calls += 1
        if self.append_calls <= self.fail_times:
            raise self.error
        return None


@pytest.fixture(autouse=True)
def _no_sleep():
    """Skip the retry backoff so tests run instantly."""
    with patch.object(adk_session.asyncio, "sleep", new=AsyncMock()):
        yield


@pytest.mark.asyncio
async def test_retries_on_stale_session_then_succeeds(fake_redis):
    service = FakeService(fail_times=1)
    with patch.object(adk_session, "get_session_service", return_value=service):
        result = await update_session_state(
            user_id=uuid.uuid4(),
            session_id="sess-1",
            state_delta={"selected_post_id": "post-42"},
        )

    assert result is not None
    assert result.state["selected_post_id"] == "post-42"
    # Reloaded the session before the second attempt.
    assert service.get_calls == 2
    assert service.append_calls == 2


@pytest.mark.asyncio
async def test_appended_state_event_authored_by_live_root_workflow(fake_redis):
    """The manual state-delta event must be authored by the LIVE graph root
    ("postory_root"), not the deleted classic engine's "root_agent" — any
    consumer trusting event authors would mis-bucket these otherwise."""
    service = FakeService(fail_times=0)
    captured: dict = {}
    original_append = service.append_event

    async def capture(session, event):
        captured["event"] = event
        return await original_append(session, event)

    service.append_event = capture
    with patch.object(adk_session, "get_session_service", return_value=service), \
            patch.object(adk_session, "is_session_busy", return_value=False):
        await update_session_state(uuid.uuid4(), "sess-author", {"k": "v"})

    assert captured["event"].author == "postory_root"


@pytest.mark.asyncio
async def test_raises_after_exhausting_retries(fake_redis):
    service = FakeService(fail_times=_APPEND_MAX_ATTEMPTS + 5)
    with patch.object(adk_session, "get_session_service", return_value=service):
        with pytest.raises(StaleSessionError):
            await update_session_state(
                user_id=uuid.uuid4(),
                session_id="sess-2",
                state_delta={"selected_post_id": "post-1"},
            )

    assert service.append_calls == _APPEND_MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_unrelated_value_error_is_not_retried(fake_redis):
    service = FakeService(fail_times=99, error=ValueError("Session sess-3 not found."))
    with patch.object(adk_session, "get_session_service", return_value=service):
        with pytest.raises(ValueError, match="not found"):
            await update_session_state(
                user_id=uuid.uuid4(),
                session_id="sess-3",
                state_delta={"selected_post_id": "post-1"},
            )

    # A non-stale error fails fast without burning retries.
    assert service.append_calls == 1


# --- Cross-process busy flag + delta queue (Redis-backed) ---


def test_busy_flag_round_trips_through_redis(fake_redis):
    """mark_session_busy/idle toggle visibility for is_session_busy."""
    assert adk_session.is_session_busy("sess-busy") is False
    adk_session.mark_session_busy("sess-busy")
    assert adk_session.is_session_busy("sess-busy") is True
    adk_session.mark_session_idle("sess-busy")
    assert adk_session.is_session_busy("sess-busy") is False


def test_queued_deltas_peek_and_ack_round_trip(fake_redis):
    """Queued deltas come back in order and the queue is then drained."""
    adk_session.queue_state_delta("sess-q", {"a": 1})
    adk_session.queue_state_delta("sess-q", {"b": 2})

    assert adk_session.peek_pending_deltas("sess-q") == [{"a": 1}, {"b": 2}]
    assert adk_session.peek_pending_deltas("sess-q") == [{"a": 1}, {"b": 2}]
    adk_session.ack_pending_deltas("sess-q", 1)
    assert adk_session.peek_pending_deltas("sess-q") == [{"b": 2}]
    adk_session.ack_pending_deltas("sess-q", 1)
    assert adk_session.peek_pending_deltas("sess-q") == []


@pytest.mark.asyncio
async def test_edit_lease_writes_directly_and_never_queues(fake_redis):
    """A route-owned edit is durable before it returns its session state."""
    from app.services.task_redis import acquire_edit_lease

    assert acquire_edit_lease("sess-edit", "owner") == 1
    service = FakeService(fail_times=0)

    with patch.object(adk_session, "get_session_service", return_value=service):
        result = await update_session_state(
            user_id=uuid.uuid4(),
            session_id="sess-edit",
            state_delta={"selected_post_id": "saved"},
            edit_lease_token="owner",
        )

    assert service.append_calls == 1
    assert adk_session.peek_pending_deltas("sess-edit") == []
    assert result is not None
    assert result.state["selected_post_id"] == "saved"


@pytest.mark.asyncio
async def test_lapsed_edit_lease_refuses_before_append(fake_redis):
    """A route that lost its edit token cannot persist after a new run starts."""
    from app.services.task_redis import acquire_edit_lease

    assert acquire_edit_lease("sess-lapsed", "owner") == 1
    fake_redis.delete("task:edit:sess-lapsed")
    service = FakeService(fail_times=0)

    with patch.object(adk_session, "get_session_service", return_value=service):
        with pytest.raises(HTTPException) as exc:
            await update_session_state(
                user_id=uuid.uuid4(),
                session_id="sess-lapsed",
                state_delta={"selected_post_id": "lost"},
                edit_lease_token="owner",
            )

    assert exc.value.status_code == 503
    assert service.append_calls == 0


@pytest.mark.asyncio
async def test_redis_outage_fails_open_to_direct_append(fake_redis):
    """Owner-only writes still work when Redis is down; route leases fail closed."""
    service = FakeService(fail_times=0)

    # Break the entry point every Redis helper in adk_session goes through, so
    # each of them raises exactly as an unreachable server would.
    with patch.object(adk_session, "get_session_service", return_value=service), \
            patch.object(
                adk_session, "get_redis", side_effect=RuntimeError("redis unavailable")
            ):
        result = await update_session_state(
            user_id=uuid.uuid4(),
            session_id="sess-down",
            state_delta={"selected_post_id": "open"},
        )

    # A runner owner does not need an edit lease for its own ADK state event.
    assert service.append_calls == 1
    assert result is not None
    assert result.state["selected_post_id"] == "open"


# --------------------------------------------------------------------------- #
# The service singleton
# --------------------------------------------------------------------------- #
class _RecordingService:
    """Stands in for DatabaseSessionService so no engine or connection is created."""

    def __init__(self, url, **kwargs):
        self.url = url


@pytest.fixture()
def recorded_services(monkeypatch):
    """Every URL `get_session_service()` builds a service from, in order."""
    built: list[str] = []

    def factory(url, **kwargs):
        built.append(url)
        return _RecordingService(url, **kwargs)

    monkeypatch.setattr(adk_session, "DatabaseSessionService", factory)
    monkeypatch.setattr(adk_session, "_session_service", None)
    return built


def _settings(url: str):
    return SimpleNamespace(database_url=url, environment="development", is_agent_worker=False)


def test_database_url_is_rewritten_to_asyncpg_only_at_the_prefix(monkeypatch, recorded_services):
    """google-adk needs an async driver; `settings.database_url` is sync psycopg2.

    Two properties, both easy to lose: the swap is anchored at the *start* of the string,
    and it happens at most once. A blanket `.replace()` would corrupt any URL that
    mentions the scheme again (a `?options=` value, a password containing it), producing
    a connection string that fails at the first query rather than at startup.
    """
    monkeypatch.setattr(
        adk_session, "settings", _settings("postgresql://u:p@db:5432/x?opt=postgresql://y")
    )
    adk_session.get_session_service()
    assert recorded_services == ["postgresql+asyncpg://u:p@db:5432/x?opt=postgresql://y"]

    # An already-async URL must be left exactly as it is, not double-rewritten.
    adk_session.reset_session_service()
    monkeypatch.setattr(adk_session, "settings", _settings("postgresql+asyncpg://u@db/x"))
    adk_session.get_session_service()
    assert recorded_services[1] == "postgresql+asyncpg://u@db/x"


def test_reset_forces_a_fresh_service_on_the_next_call(monkeypatch, recorded_services):
    """The Celery loop-safety contract, in both directions.

    The service memoises an asyncpg engine whose connections are bound to the event loop
    that opened them. A Celery task runs on a fresh loop, so it calls
    `reset_session_service()` first; without a genuinely new instance the next await
    raises "attached to a different loop". The memoisation itself must stay real too — a
    service rebuilt per call would open a new pool on every session read.
    """
    monkeypatch.setattr(adk_session, "settings", _settings("postgresql://u@db/x"))

    first = adk_session.get_session_service()
    assert adk_session.get_session_service() is first
    assert len(recorded_services) == 1

    adk_session.reset_session_service()

    assert adk_session.get_session_service() is not first
    assert len(recorded_services) == 2


async def test_close_disposes_the_engine_and_drops_the_singleton(monkeypatch):
    """reset_ only forgets the service; close_ must actually dispose its pool.

    ADK builds the engine itself (`_owns_db_engine=True`), so a forgotten service
    leaves a live asyncpg pool — and a Postgres backend — behind on every Celery turn.
    """
    # The one external contract the fix rests on. A google-adk bump that renames
    # close(), or makes it sync, would otherwise leave both tests green while
    # production swallows an AttributeError into a warning and re-leaks the pool.
    from google.adk.sessions import DatabaseSessionService

    assert inspect.iscoroutinefunction(DatabaseSessionService.close)

    svc = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(adk_session, "_session_service", svc)

    await adk_session.close_session_service()

    svc.close.assert_awaited_once()
    assert adk_session._session_service is None

    # Idempotent: a second call (e.g. a task whose predecessor already disposed)
    # must not re-close or raise.
    await adk_session.close_session_service()
    svc.close.assert_awaited_once()


async def test_a_fresh_service_skips_the_table_preparation_this_process_already_did(monkeypatch, tmp_path):
    """Each Celery task builds a fresh service on its own loop, and
    ADK's first call on one prepares its tables (13 statements against Postgres)
    before the turn's first read. Once one service of this process has prepared the
    tables of a database, the next one of the same database starts prepared; another
    database still prepares its own.
    """
    # The ADK fields the carry rests on: an ADK upgrade that renames them must fail here,
    # not silently put the 13 statements back on every turn.
    from google.adk.sessions import DatabaseSessionService

    probe = DatabaseSessionService(f"sqlite+aiosqlite:///{tmp_path / 'probe.db'}")
    assert probe._tables_created is False and probe._db_schema_version is None
    await probe.close()

    monkeypatch.setattr(adk_session, "_session_service", None)
    monkeypatch.setattr(adk_session, "_prepared_schema_versions", {})
    first_url = f"sqlite+aiosqlite:///{tmp_path / 'a.db'}"
    monkeypatch.setattr(adk_session, "settings", _settings(first_url))

    first = adk_session.get_session_service()
    assert first._tables_created is False
    await first.prepare_tables()
    version = first._db_schema_version
    await adk_session.close_session_service()

    second = adk_session.get_session_service()
    assert second is not first
    assert (second._tables_created, second._db_schema_version) == (True, version)
    # It still works against the prepared database.
    created = await second.create_session(app_name="t057", user_id="u")
    assert (await second.get_session(app_name="t057", user_id="u", session_id=created.id)) is not None
    adk_session.reset_session_service()  # the reset path remembers too

    monkeypatch.setattr(adk_session, "settings", _settings(f"sqlite+aiosqlite:///{tmp_path / 'b.db'}"))
    other = adk_session.get_session_service()
    assert other._tables_created is False
    await adk_session.close_session_service()
    await second.close()


def test_a_dead_runs_teardown_cannot_clear_its_replacements_busy_flag(fake_redis):
    """A cancelled run keeps unwinding after the user has sent again. Clearing the
    flag unconditionally dropped the NEW run's, and every inline config edit
    during that run then took the direct-append path the flag exists to prevent.
    """
    adk_session.mark_session_busy("sess-owned", "run-cancelled")
    adk_session.mark_session_busy("sess-owned", "run-replacement")

    adk_session.mark_session_idle("sess-owned", "run-cancelled")
    assert adk_session.is_session_busy("sess-owned") is True

    adk_session.mark_session_idle("sess-owned", "run-replacement")
    assert adk_session.is_session_busy("sess-owned") is False


def test_an_untokened_clear_is_still_unconditional(fake_redis):
    """Teardown paths with no run identity keep their old behaviour."""
    adk_session.mark_session_busy("sess-legacy", "whoever")
    adk_session.mark_session_idle("sess-legacy")
    assert adk_session.is_session_busy("sess-legacy") is False


@pytest.mark.asyncio
async def test_the_run_that_owns_the_busy_flag_writes_through_it(fake_redis):
    """The runner's own post-run merge must NOT be queued behind its own flag.

    The queue exists to stop OTHER writers advancing the session under a live
    runner. The runner's post-run merge is not another writer — it is the flag's
    owner, finishing the turn. Queueing it hands the turn's finished posts to a
    queue only a LATER run drains, so `posts` stays empty, the drafts sit in
    `_pending_post:*` forever, and the next turn's edit fails with a raw post id
    the user never saw. That is exactly what happened once the flag started being
    held across the merge.
    """
    adk_session.mark_session_busy("sess-owner", "run-1")
    service = FakeService(fail_times=0)

    with patch.object(adk_session, "get_session_service", return_value=service):
        result = await update_session_state(
            user_id=uuid.uuid4(),
            session_id="sess-owner",
            state_delta={"posts": [{"id": "p1"}]},
            bypass_busy_queue=True,
        )

    assert service.append_calls == 1                      # written, not parked
    assert adk_session.peek_pending_deltas("sess-owner") == []
    assert result is not None
    assert result.state["posts"] == [{"id": "p1"}]
    # And the flag is untouched — the run is still running.
    assert adk_session.is_session_busy("sess-owner") is True


@pytest.mark.asyncio
async def test_a_once_marker_another_writer_landed_meanwhile_is_never_written_twice(fake_redis):
    """Two rescues of one task read no marker; the second's append conflicts, its
    reload shows the first's marker, and it appends nothing."""
    class Racing(FakeService):
        async def get_session(self, app_name, user_id, session_id, config=None):
            self.get_calls += 1
            session = FakeSession()
            if self.get_calls > 1:
                session.state["_rescued_turn"] = "t1"  # the other rescue's closing line landed
            return session

    service = Racing(fail_times=1)
    with patch.object(adk_session, "get_session_service", return_value=service):
        assert await adk_session.append_assistant_message(
            uuid.uuid4(), "s", "Stopped.", {"posts": []}, once=("_rescued_turn", "t1")) is True
    assert service.append_calls == 1  # the attempt that conflicted, and no second


@pytest.mark.asyncio
async def test_a_once_marker_rides_on_the_event(fake_redis):
    service = FakeService(fail_times=0)
    captured = {}

    async def capture(session, event):
        captured["delta"] = event.actions.state_delta

    service.append_event = capture
    with patch.object(adk_session, "get_session_service", return_value=service):
        await adk_session.append_user_message(uuid.uuid4(), "s", "hi", {"k": 1}, once=("_restored_turn", "t1"))
    assert captured["delta"] == {"k": 1, "_restored_turn": "t1"}
