"""ADK Session service for managing AI chat sessions with PostgreSQL persistence."""

import asyncio
import json
import logging
import time
from typing import Any, Optional
from uuid import UUID

from google.adk.errors import StaleSessionError
from google.adk.events import Event, EventActions
from google.adk.sessions import DatabaseSessionService, Session
from google.adk.sessions.base_session_service import GetSessionConfig

from app.config import settings
from app.database import _hide_parameters
from app.services.task_redis import get_redis

logger = logging.getLogger(__name__)

# Application name for ADK sessions
APP_NAME = "postory"

# Author stamped on manual state-delta events (update_session_state). Must be
# the live graph root's name (build_root_workflow); kept as a literal to avoid
# importing app.agents.graph here (circular via app.services). Cross-checked
# against the real workflow in test_graph_events.
STATE_EVENT_AUTHOR = "postory_root"
# ADK's author of a user turn (`Runner` writes the inbound message with it).
USER_AUTHOR = "user"

# Singleton session service instance
_session_service: Optional[DatabaseSessionService] = None
# The schema version ADK's service found when it prepared its tables (its first DB
# call: a schema-version read, create_all with checkfirst, an index check per index —
# 13 statements). That holds for the process's life, but a Celery task builds a fresh
# service on its own loop, so every chat turn re-ran it before its first read.
# A fresh service of the same database starts from it instead
# (_carry_prepared_schema). Keyed by the database URL.
_prepared_schema_versions: dict[str, str] = {}

# Cross-process coordination for active agent runs.
#
# The agent runs in a Celery worker while inline edits (e.g. POST
# /select-post) hit the FastAPI process. An in-process set cannot bridge the
# two, so the "a run is active" flag and the deltas queued during a run both
# live in Redis (already the Celery broker). While a run is active, inline
# edits are queued and applied after it finishes, so nothing advances the
# session mid-run and the runner's own internal append_event never goes stale.
_BUSY_KEY_PREFIX = "adk:session:busy:"
_DELTA_KEY_PREFIX = "adk:session:deltas:"
# Safety TTLs so a crashed worker can't pin a session busy (or strand queued
# deltas) forever. Real agent runs finish in well under this.
_BUSY_TTL_SECONDS = 900
_DELTA_TTL_SECONDS = 900

# Reload-and-retry settings for ADK's optimistic-concurrency guard. A
# defense-in-depth backstop for the residual race when two inline edits append
# while neither sees the session as busy.
_APPEND_MAX_ATTEMPTS = 5
_APPEND_RETRY_DELAY = 0.1  # seconds, multiplied by attempt number (linear backoff)

# State-only session read: ADK skips the events query entirely for
# num_recent_events=0 (google-adk >= 2.4), so a caller that only needs
# session.state never pays for loading (and parsing) the full event history of
# a long chat. append_event's staleness check reads the sessions row, not the
# events, so a state-only session is still safe to append to.
STATE_ONLY_SESSION = GetSessionConfig(num_recent_events=0)


def _busy_key(session_id: str) -> str:
    return f"{_BUSY_KEY_PREFIX}{session_id}"


def _delta_key(session_id: str) -> str:
    return f"{_DELTA_KEY_PREFIX}{session_id}"


# Release the busy flag only if this run still owns it. A cancelled run keeps
# unwinding after the user has sent a replacement message; without the compare
# its teardown cleared the NEW run's flag, and every inline config edit during
# that run then took the direct-append path it was written to avoid.
_RELEASE_BUSY_SCRIPT = """
if ARGV[1] ~= '' and redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
redis.call('DEL', KEYS[1])
return 1
"""


def mark_session_busy(session_id: str, token: str = "1") -> None:
    """Flag a session as having an active agent run, visible across processes.

    Stored in Redis so the FastAPI process can see a run happening in a Celery
    worker. A TTL guards against a crashed worker pinning the flag forever.
    ``token`` identifies the run that set it, so only that run can clear it.
    """
    try:
        get_redis().set(_busy_key(session_id), token or "1", ex=_BUSY_TTL_SECONDS)
    except Exception:
        logger.warning(
            f"[SESSION] Could not set busy flag for {session_id} in Redis",
            exc_info=True,
        )


def mark_session_idle(session_id: str, token: str | None = None) -> None:
    """Clear the active-run flag, only if ``token`` still owns it.

    Called without a token it clears unconditionally, as it always did — that is
    still right for teardown paths that have no run identity to check against.
    """
    try:
        get_redis().eval(_RELEASE_BUSY_SCRIPT, 1, _busy_key(session_id), token or "")
    except Exception:
        logger.warning(
            f"[SESSION] Could not clear busy flag for {session_id} in Redis",
            exc_info=True,
        )


def is_session_busy(session_id: str) -> bool:
    """Check if a session has an active agent run in any process.

    Fails open (returns False) if Redis is unreachable, so a Redis blip
    degrades to the direct append-with-retry path rather than a hard error.
    """
    try:
        return bool(get_redis().exists(_busy_key(session_id)))
    except Exception:
        logger.warning(
            f"[SESSION] Could not read busy flag for {session_id} from Redis; "
            "assuming idle",
            exc_info=True,
        )
        return False


def queue_state_delta(session_id: str, delta: dict[str, Any]) -> None:
    """Queue a state delta in Redis, applied after the agent run finishes.

    Raises on Redis failure so the caller can fall back to a direct write.
    """
    key = _delta_key(session_id)
    pipe = get_redis().pipeline()
    pipe.rpush(key, json.dumps(delta))
    pipe.expire(key, _DELTA_TTL_SECONDS)
    pipe.execute()


def peek_pending_deltas(session_id: str) -> list[dict[str, Any]]:
    """Read queued edits without taking away the only copy before the DB write."""
    return [json.loads(item) for item in get_redis().lrange(_delta_key(session_id), 0, -1)]


def ack_pending_deltas(session_id: str, count: int) -> None:
    """Trim only the written prefix; newer edits appended during the write survive."""
    if count:
        get_redis().ltrim(_delta_key(session_id), count, -1)


def discard_pending_deltas(session_id: str) -> None:
    """Terminal failure: prevent a stale snapshot from overwriting a later turn."""
    get_redis().delete(_delta_key(session_id))


def _session_db_url() -> str:
    # Use postgresql+asyncpg:// for async driver (google-adk requires async)
    db_url = settings.database_url
    if db_url.startswith("postgresql://"):
        db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return db_url


def _remember_prepared_schema(service: Optional[DatabaseSessionService]) -> None:
    if service is None or not getattr(service, "_tables_created", False):
        return
    version = getattr(service, "_db_schema_version", None)
    if version is not None:
        _prepared_schema_versions[_session_db_url()] = version


def _carry_prepared_schema(service: DatabaseSessionService, db_url: str) -> None:
    """Start ``service`` with its tables known prepared, as ADK's own
    ``prepare_tables()`` leaves it, when an earlier service of this process did it.

    ADK's private fields: ``test_adk_session`` fails if an ADK upgrade renames them,
    and without them the service just prepares its tables itself, as before.
    """
    version = _prepared_schema_versions.get(db_url)
    if version is None:
        return
    if hasattr(service, "_tables_created") and hasattr(service, "_db_schema_version"):
        service._db_schema_version = version
        service._tables_created = True


def reset_session_service() -> None:
    """Reset the singleton so the next call to get_session_service() creates a fresh instance.

    Must be called when running on a new event loop (e.g. inside a Celery task)
    to avoid 'Future attached to a different loop' errors.
    """
    global _session_service
    _remember_prepared_schema(_session_service)
    _session_service = None


async def close_session_service() -> None:
    """Dispose the singleton's asyncpg pool. Must be awaited on the loop that owns it.

    reset_session_service() only drops the reference; ADK's DatabaseSessionService
    owns the engine it built from a URL (_owns_db_engine=True) and nothing ever
    disposed it, so every Celery chat turn orphaned a live pool.
    """
    global _session_service
    service, _session_service = _session_service, None
    _remember_prepared_schema(service)
    if service is not None:
        await service.close()


def get_session_service() -> DatabaseSessionService:
    """
    Get or create the singleton DatabaseSessionService instance.

    Returns:
        DatabaseSessionService instance connected to PostgreSQL.
    """
    global _session_service

    if _session_service is None:
        db_url = _session_db_url()
        # Prod: a DB error never renders chat content (bound params) into stderr.
        # One service for the turn worker's life, shared by its 16 turns.
        pool = {"pool_size": 8, "max_overflow": 8} if settings.is_agent_worker else {}
        _session_service = DatabaseSessionService(
            db_url, hide_parameters=_hide_parameters(settings.environment), **pool
        )
        _carry_prepared_schema(_session_service, db_url)

    return _session_service


async def create_session(
    user_id: UUID,
    state: Optional[dict[str, Any]] = None,
    session_id: Optional[str] = None,
) -> Session:
    """
    Create a new ADK session for a user.

    Args:
        user_id: The user's UUID.
        state: Optional initial state for the session.
        session_id: Optional client-provided session ID.

    Returns:
        The newly created Session.
    """
    service = get_session_service()
    return await service.create_session(
        app_name=APP_NAME,
        user_id=str(user_id),
        state=state,
        session_id=session_id,
    )


async def get_session(
    user_id: UUID,
    session_id: str,
    *,
    with_events: bool = True,
) -> Optional[Session]:
    """
    Get an existing session by ID.

    Args:
        user_id: The user's UUID.
        session_id: The session ID.
        with_events: Load the conversation events too. Pass False when only
            ``session.state`` is needed — the event query is then skipped
            entirely, which matters on long chats.

    Returns:
        The Session if found, None otherwise.
    """
    service = get_session_service()
    session = await service.get_session(
        app_name=APP_NAME,
        user_id=str(user_id),
        session_id=session_id,
        config=None if with_events else STATE_ONLY_SESSION,
    )
    if session and session.state.get("chat_photos"):
        from app.services.chat_attachments.registry import refresh_stored_photos
        await refresh_stored_photos(session.state, getattr(service, "db_engine", None), user_id, session_id)
    return session


async def update_session_state(
    user_id: UUID,
    session_id: str,
    state_delta: dict[str, Any],
    *,
    with_events: bool = True,
    bypass_busy_queue: bool = False,
    edit_lease_token: str | None = None,
) -> Optional[Session]:
    """
    Update session state by appending an event with state_delta.

    This is the proper way to update ADK session state outside the runner,
    as it maintains event tracking and persistence.

    Studio route edits hold a task-scoped edit lease before calling this method.
    A live run cannot take its task slot while that lease exists, and the route
    cannot acquire the lease while a run or rescue owns the slot.

    Args:
        user_id: The user's UUID.
        session_id: The session ID.
        state_delta: Dictionary of state changes to apply.
        with_events: Whether the returned Session must carry the conversation
            events. Callers that render messages from the result (the chat
            routes) need them; callers that ignore the result or read only
            state (agent_runner, post cleanup) pass False and skip loading the
            whole event history just to append one state event.
        bypass_busy_queue: Kept for legacy owner calls during the deploy window.
        edit_lease_token: Route owner's token, rechecked before every ADK append.

    Returns:
        The updated Session if successful, None if session not found.
    """
    service = get_session_service()
    read_config = None if with_events else STATE_ONLY_SESSION

    session = await _append_event_with_retry(
        service,
        user_id,
        session_id,
        state_delta=state_delta,
        read_config=read_config,
        edit_lease_token=edit_lease_token,
    )
    if session is None:
        return None

    # Apply delta in-memory instead of re-fetching from DB.
    # ADK's append_event persists the delta, so the DB is up-to-date.
    # We just need the returned session object to reflect the new state.
    for key, value in state_delta.items():
        session.state[key] = value
    return session


async def _append_event_with_retry(
    service: DatabaseSessionService,
    user_id: UUID,
    session_id: str,
    *,
    state_delta: dict[str, Any],
    read_config: Optional[GetSessionConfig],
    text: Optional[str] = None,
    invocation_prefix: str = "inline-edit",
    edit_lease_token: str | None = None,
    author: str = STATE_EVENT_AUTHOR,
    timestamp: float | None = None,
    once: tuple[str, str] | None = None,
) -> Optional[Session]:
    """Append one out-of-band event, retrying ADK's optimistic-concurrency guard.

    ``once`` (``(state key, value)``): the event carries that marker in its delta, and a
    load that already holds it appends nothing — checked on every attempt, so a writer
    that landed the same marker between this read and its conflict (a second rescue of
    the same task) is never written twice.

    append_event compares the in-memory session's storage revision marker
    against the DB and raises a "modified in storage" ValueError if another
    writer advanced the session between get_session() and append_event(). The
    busy flag prevents that during an active run, but two concurrent inline
    edits can still race each other; reload the fresh session — which carries
    the new revision marker — and retry. The append runs in its own transaction
    that rolls back on conflict, so retrying is safe.

    ``text`` attaches user-visible content to the event. Without it the event is
    invisible to every parser (old sessions are unaffected — "root_agent"
    (classic) and "postory_root" are both in summaries.CONVERSATION_AUTHORS, and
    a content-less event surfaces nowhere).

    Returns the loaded session on success, None if the session no longer exists.
    """
    last_error: Optional[ValueError] = None
    if once is not None:
        state_delta = {**state_delta, once[0]: once[1]}
    for attempt in range(_APPEND_MAX_ATTEMPTS):
        session = await service.get_session(
            app_name=APP_NAME,
            user_id=str(user_id),
            session_id=session_id,
            config=read_config,
        )
        if not session:
            return None
        if once is not None and (session.state or {}).get(once[0]) == once[1]:
            logger.info(f"[SESSION] {once[0]}={once[1]} already written for {session_id}; nothing appended")
            return session

        event_kwargs: dict[str, Any] = {
            "invocation_id": f"{invocation_prefix}-{session_id}-{time.time()}",
            "author": author,
            "actions": EventActions(state_delta=state_delta),
            "timestamp": timestamp or time.time(),
        }
        if text and author == USER_AUTHOR:
            # The user's own turn, as ADK's runner writes it (role "user"), so
            # the parser renders it as the user's bubble and the model reads it
            # as the user's message on the next turn.
            from google.genai import types

            event_kwargs["content"] = types.Content(role="user", parts=[types.Part(text=text)])
        elif text:
            # ``message=`` is ADK's convenience kwarg for content. The sessions
            # API renders any non-internal author's text as a chat bubble, which
            # is exactly how the graph's own finalize messages already reach the
            # user — so this needs no new transport or FE change.
            event_kwargs["message"] = text
        event = Event(**event_kwargs)
        if edit_lease_token:
            from app.services.session_edit_lease import require_edit_lease

            require_edit_lease(session_id, edit_lease_token)
        try:
            await service.append_event(session, event)
            return session
        except StaleSessionError as exc:
            # ADK's own class for its optimistic-concurrency guard (
            # never its message).
            last_error = exc
            logger.warning(
                f"[SESSION] Stale session on append for {session_id} "
                f"(attempt {attempt + 1}/{_APPEND_MAX_ATTEMPTS}); reloading and retrying"
            )
            await asyncio.sleep(_APPEND_RETRY_DELAY * (attempt + 1))

    # Exhausted retries — surface so the caller (and product analytics) still sees it.
    logger.error(
        f"[SESSION] Failed to append event for {session_id} after "
        f"{_APPEND_MAX_ATTEMPTS} attempts due to concurrent modification"
    )
    raise last_error  # type: ignore[misc]


async def append_assistant_message(
    user_id: UUID,
    session_id: str,
    text: str,
    state_delta: Optional[dict[str, Any]] = None,
    *,
    once: tuple[str, str] | None = None,
    timestamp: float | None = None,
) -> bool:
    """Append ONE user-visible assistant message, optionally carrying a state delta.

    Used by paths that end a turn outside the graph (a cancelled/timed-out/
    failed run) and still owe the user a closing line — without it the
    transcript simply stops mid-turn, which is what R1 in the chat reliability
    audit is about.

    Deliberately does NOT honour the busy-session queue that
    ``update_session_state`` uses: a queued entry is a bare state dict and
    cannot carry the message text, so queueing would silently drop it. Callers
    must only use this once the run is genuinely over (``mark_session_idle``).

    Returns True when the message was appended (or ``once``'s marker shows it already
    was), False when the session is gone.
    """
    session = await _append_event_with_retry(
        get_session_service(),
        user_id,
        session_id,
        state_delta=state_delta or {},
        read_config=STATE_ONLY_SESSION,
        text=text,
        invocation_prefix="run-rescue",
        timestamp=timestamp,
        once=once,
    )
    return session is not None



async def append_user_message(
    user_id: UUID, session_id: str, text: str, state_delta: Optional[dict[str, Any]] = None,
    timestamp: float | None = None, *, once: tuple[str, str] | None = None,
) -> bool:
    """Append the user's turn to the transcript outside the runner.

    Only for a turn that ended before ADK's runner wrote it — a run stopped or
    killed while the worker was still starting (``agent_run_rescue``). Like
    ``append_assistant_message`` it bypasses the busy queue, so callers use it
    only once the run is over. True when appended, False when the session is gone.
    ``state_delta`` rides on the event (``sessions.messages.user_event_delta``);
    ``timestamp`` dates it when the user sent it, not when the rescue wrote it.
    """
    session = await _append_event_with_retry(
        get_session_service(),
        user_id,
        session_id,
        state_delta=state_delta or {},
        read_config=STATE_ONLY_SESSION,
        text=text,
        invocation_prefix="run-rescue-user",
        author=USER_AUTHOR,
        timestamp=timestamp,
        once=once,
    )
    return session is not None


from app.services.adk_session_queries import (  # noqa: E402 — loaded after APP_NAME
    session_exists as session_exists,
    count_user_sessions as count_user_sessions,
    list_sessions as list_sessions,
    list_sessions_paginated as list_sessions_paginated,
    delete_session as delete_session,
    delete_all_user_sessions as delete_all_user_sessions,
)
