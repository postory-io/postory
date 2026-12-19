"""Direct SQL session queries, pagination and deletion for ADK chat sessions.

Public names are re-exported by adk_session; resolve its service factory at call
time so existing singleton overrides and test fixtures still apply.
"""

from typing import Any, Optional
from uuid import UUID, uuid4

from google.adk.sessions import Session
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session as SyncSession

from app.services.adk_session import APP_NAME


def get_session_service():
    from app.services.adk_session import get_session_service as factory
    return factory()


async def get_session(user_id: UUID, session_id: str, *, with_events: bool = True):
    from app.services.adk_session import get_session as read_session
    return await read_session(user_id, session_id, with_events=with_events)


async def session_exists(user_id: UUID, session_id: str) -> bool:
    """Ownership probe only: does this session belong to this user?

    ``get_session`` is the wrong tool for a caller that throws the result away —
    even with ``with_events=False`` it still loads and parses the state blob. The
    task-status poll runs on a timer for the whole length of a run, so it gets
    this instead. Falls back to the state-only read when the ADK tables are not
    in this database yet (fresh env, tests) — see ``count_user_sessions``.
    """
    service = get_session_service()
    engine = getattr(service, "db_engine", None)
    if engine is None:  # pragma: no cover - only a stubbed service lacks it
        return await get_session(user_id, session_id, with_events=False) is not None

    db_session = async_sessionmaker(engine, expire_on_commit=False)
    async with db_session() as db:
        row = await db.execute(
            text(
                "SELECT 1 FROM sessions "
                "WHERE app_name = :app_name AND user_id = :user_id AND id = :session_id"
            ),
            {"app_name": APP_NAME, "user_id": str(user_id), "session_id": session_id},
        )
        return row.first() is not None


async def has_user_message(user_id: UUID, session_id: str, service: Any = None) -> bool:
    """Whether the session holds a user event already — an earlier turn's message (the runner's turn
    index, ``agent_runner.agent_v2_turn``): one indexed probe, never the chat's events loaded.
    ``service``: the caller's session service (the runner's), else the app's."""
    service = service or get_session_service()
    engine = getattr(service, "db_engine", None)
    if engine is None:  # a stubbed or in-memory service: its events read
        session = await service.get_session(app_name=APP_NAME, user_id=str(user_id), session_id=session_id)
        return any(getattr(e, "author", None) == "user" for e in getattr(session, "events", None) or [])

    db_session = async_sessionmaker(engine, expire_on_commit=False)
    async with db_session() as db:
        row = await db.execute(
            text(
                "SELECT 1 FROM events WHERE app_name = :app_name AND user_id = :user_id "
                "AND session_id = :session_id AND event_data->>'author' = 'user' LIMIT 1"
            ),
            {"app_name": APP_NAME, "user_id": str(user_id), "session_id": session_id},
        )
        return row.first() is not None


def count_user_sessions(db: SyncSession, user_id: UUID) -> int:
    """How many chat sessions this user already owns.

    Deliberately synchronous and on the *caller's* session: the ADK tables live in
    the same database as everything else, and the routes that need this number
    already hold a request-scoped session, so there is no reason to spin up the
    async engine for one indexed count.

    ADK creates its own tables (no Alembic migration covers them), so a database
    that has never served a chat has no ``sessions`` table at all. Returning 0
    there is right: nothing to count, and the caller's cap must not fail a
    creation on a fresh environment. Same ``to_regclass`` guard as
    ``app/tasks/retention.py``.
    """
    if not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        return 0
    return int(
        db.execute(
            text(
                "SELECT count(*) FROM sessions "
                "WHERE app_name = :app_name AND user_id = :user_id"
            ),
            {"app_name": APP_NAME, "user_id": str(user_id)},
        ).scalar()
        or 0
    )


async def list_sessions(user_id: UUID) -> list[Session]:
    """
    List all sessions for a user.

    Args:
        user_id: The user's UUID.

    Returns:
        List of sessions for the user.
    """
    service = get_session_service()
    response = await service.list_sessions(
        app_name=APP_NAME,
        user_id=str(user_id),
    )
    return response.sessions



async def list_sessions_paginated(
    user_id: UUID,
    limit: int = 20,
    cursor: Optional[str] = None,
) -> tuple[list[dict], Optional[str], bool]:
    """
    List sessions with cursor-based pagination using a direct DB query.

    Queries only the sessions table, extracts only the sidebar fields from the
    JSON state column, sorts by update_time DESC, and paginates server-side —
    all in a single query. Avoids loading events or full session state.

    Args:
        user_id: The user's UUID.
        limit: Maximum number of sessions to return.
        cursor: Session ID of the last seen session (for pagination).

    Returns:
        Tuple of (list of session dicts, next_cursor, has_more).
    """
    service = get_session_service()
    db_session = async_sessionmaker(service.db_engine, expire_on_commit=False)

    params: dict[str, Any] = {
        "app_name": APP_NAME,
        "user_id": str(user_id),
        "limit": limit + 1,
    }

    if cursor:
        # Paginate after the cursor row using (update_time, id) composite key
        query = text("""
            WITH cursor_row AS (
                SELECT update_time
                FROM sessions
                WHERE app_name = :app_name AND user_id = :user_id AND id = :cursor
            )
            SELECT
                id,
                create_time,
                state->>'session_name'  AS name,
                state->>'last_message'  AS last_message,
                state->'mode'           AS mode,
                state->'models'         AS models,
                state->>'social_connection_id'         AS social_connection_id,
                state->>'social_connection_platform'    AS social_connection_platform,
                state->>'social_connection_username'    AS social_connection_username,
                state->>'social_connection_avatar_url'  AS social_connection_avatar_url,
                state->>'studio_source'                 AS studio_source,
                COALESCE(state->>'surface', 'posts')     AS surface
            FROM sessions
            WHERE app_name = :app_name AND user_id = :user_id
              AND (
                update_time < (SELECT update_time FROM cursor_row)
                OR (update_time = (SELECT update_time FROM cursor_row) AND id > :cursor)
              )
            ORDER BY update_time DESC, id ASC
            LIMIT :limit
        """)
        params["cursor"] = cursor
    else:
        query = text("""
            SELECT
                id,
                create_time,
                state->>'session_name'  AS name,
                state->>'last_message'  AS last_message,
                state->'mode'           AS mode,
                state->'models'         AS models,
                state->>'social_connection_id'         AS social_connection_id,
                state->>'social_connection_platform'    AS social_connection_platform,
                state->>'social_connection_username'    AS social_connection_username,
                state->>'social_connection_avatar_url'  AS social_connection_avatar_url,
                state->>'studio_source'                 AS studio_source,
                COALESCE(state->>'surface', 'posts')     AS surface
            FROM sessions
            WHERE app_name = :app_name AND user_id = :user_id
            ORDER BY update_time DESC, id ASC
            LIMIT :limit
        """)

    async with db_session() as db:
        result = await db.execute(query, params)
        rows = result.mappings().all()

    has_more = len(rows) > limit
    rows = list(rows[:limit])
    next_cursor = rows[-1]["id"] if has_more and rows else None

    return rows, next_cursor, has_more


async def delete_session(user_id: UUID, session_id: str) -> bool:
    """
    Delete a session by ID.

    Args:
        user_id: The user's UUID.
        session_id: The session ID to delete.

    Returns:
        True if deletion was successful.
    """
    service = get_session_service()
    db_session = async_sessionmaker(service.db_engine, expire_on_commit=False)

    params = {"app_name": APP_NAME, "user_id": str(user_id), "session_id": session_id}
    async with db_session() as db:
        # ADK append_event also locks this parent row before adding an event.
        # Counting only after this lock makes the tombstone's turn count exact.
        locked = await db.execute(
            text("SELECT id FROM sessions WHERE app_name = :app_name AND user_id = :user_id "
                 "AND id = :session_id FOR UPDATE"),
            params,
        )
        if locked.first() is None:
            await db.rollback()
            return False
        await db.execute(
            text("""UPDATE assistant_edit_logs SET instruction = NULL,
                 selected_text = NULL, post_before = NULL, reply = NULL,
                 post_after = NULL, content_state = 'deleted'
                 WHERE user_id = CAST(:user_id AS uuid)
                   AND ref_kind = 'studio_session' AND ref_id = :session_id
                   AND content_state = 'held'"""),
            params,
        )
        # What an AI app asked for in it, in the user's words: the row stays, with its charge.
        await db.execute(
            text("UPDATE post_generations SET request = '{}'::jsonb "
                 "WHERE user_id = CAST(:user_id AS uuid) AND session_id = :session_id"),
            {"user_id": str(user_id), "session_id": session_id},
        )
        # Its public links go with it: a kept token would name a chat that is gone.
        await db.execute(
            text("DELETE FROM chat_share_links WHERE user_id = CAST(:user_id AS uuid) "
                 "AND session_id = :session_id"),
            {"user_id": str(user_id), "session_id": session_id},
        )
        turns = await db.execute(
            text("SELECT count(*) FROM events WHERE app_name = :app_name AND user_id = :user_id "
                 "AND session_id = :session_id AND event_data->>'author' = 'user'"),
            params,
        )
        runs = await db.execute(
            text("SELECT count(*) FROM agent_requests WHERE user_id = CAST(:user_id AS uuid) "
                 "AND session_id = :session_id"),
            params,
        )
        await db.execute(
            text("DELETE FROM events WHERE app_name = :app_name AND user_id = :user_id "
                 "AND session_id = :session_id"),
            params,
        )
        deleted = await db.execute(
            text("DELETE FROM sessions WHERE app_name = :app_name AND user_id = :user_id "
                 "AND id = :session_id RETURNING id, create_time, update_time, "
                 "COALESCE(state->>'surface', 'posts') AS surface, "
                 "NULLIF(state->>'last_message', '') IS NOT NULL AS has_first_message"),
            params,
        )
        row = deleted.mappings().one()
        await db.execute(
            text("""
                INSERT INTO studio_deletions
                  (id, user_id, kind, object_id, surface, created_at, last_activity_at,
                   user_turns, has_first_message, run_count)
                VALUES
                  (:id, CAST(:user_id AS uuid), 'ai', :object_id, :surface,
                   CAST(:created_at AS timestamp) AT TIME ZONE 'UTC',
                   CAST(:last_activity_at AS timestamp) AT TIME ZONE 'UTC',
                   :user_turns, :has_first_message, :run_count)
                ON CONFLICT (kind, user_id, object_id) DO NOTHING
            """),
            {
                "id": uuid4(),
                "user_id": str(user_id),
                "object_id": row["id"],
                "surface": row["surface"],
                "created_at": row["create_time"],
                "last_activity_at": row["update_time"],
                "user_turns": turns.scalar_one(),
                "has_first_message": row["has_first_message"],
                "run_count": runs.scalar_one(),
            },
        )
        await db.commit()
    return True


async def delete_all_user_sessions(user_id: UUID) -> int:
    """
    Delete all sessions (and their events) for a user via direct SQL.

    Args:
        user_id: The user's UUID.

    Returns:
        Number of sessions deleted.
    """
    service = get_session_service()
    db_session = async_sessionmaker(service.db_engine, expire_on_commit=False)

    async with db_session() as db:
        # Match single-session deletion's lock order (parent before events).
        await db.execute(
            text("SELECT id FROM sessions WHERE app_name = :app_name AND user_id = :user_id "
                 "ORDER BY id FOR UPDATE"),
            {"app_name": APP_NAME, "user_id": str(user_id)},
        )
        await db.execute(
            text("DELETE FROM chat_share_links WHERE user_id = CAST(:user_id AS uuid)"),
            {"user_id": str(user_id)},
        )
        # Delete events first since they reference sessions via FK
        await db.execute(
            text("DELETE FROM events WHERE app_name = :app_name AND user_id = :user_id"),
            {"app_name": APP_NAME, "user_id": str(user_id)},
        )
        result = await db.execute(
            text("DELETE FROM sessions WHERE app_name = :app_name AND user_id = :user_id"),
            {"app_name": APP_NAME, "user_id": str(user_id)},
        )
        # user_states is the third ADK table keyed by user_id and has no FK to
        # sessions, so it survived every erasure until now. ADK
        # owns these tables — no Alembic migration touches them.
        await db.execute(
            text("DELETE FROM user_states WHERE app_name = :app_name AND user_id = :user_id"),
            {"app_name": APP_NAME, "user_id": str(user_id)},
        )
        # Account erasure runs after the users row is gone. This second sweep
        # catches a tombstone committed by a concurrent chat deletion.
        await db.execute(
            text("DELETE FROM studio_deletions WHERE user_id = CAST(:user_id AS uuid)"),
            {"user_id": str(user_id)},
        )
        await db.commit()
        return result.rowcount
