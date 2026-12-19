"""Real, committed rows in the ADK-owned ``sessions`` / ``events`` tables.

Separate from ``tests/factories/adk_sessions.py`` on purpose. That module fakes the
service for the user-facing session routes, which only ever go *through*
``DatabaseSessionService``. The **admin** read path cannot use a fake: both
``app/services/admin_sessions.py`` queries reach past the service into
``service.db_engine`` and run raw SQL — ``jsonb_array_length(state->'posts')``, a
``LEFT JOIN users ON s.user_id = CAST(u.id AS TEXT)`` and four ``ILIKE`` filters. Those
are the things worth testing there, and only Postgres can evaluate them.

The tables do exist in the test database: Alembic does not own them, but ADK creates
them on its first *operation* (``_prepare_tables``), and a database with no ``events``
table is detected as a *new* database and gets the current v1 schema. :func:`adk_db_service`
forces that first operation so read-only tests do not depend on a writer running before
them. So the real service, pointed at the per-worker test database, is both usable and
honest.

Two consequences shape this module and neither is optional:

* **These rows are committed outside the per-test rollback.** ADK owns its own engine,
  so the ``db`` fixture's transaction cannot swallow them. Every helper records what it
  created and :func:`delete_adk_sessions` removes exactly those ids — never the table.
* **The service is built with ``poolclass=NullPool``.** ``TestClient`` runs the app in a
  fresh event loop per request; a pooled asyncpg connection opened in one loop and
  reused from another raises "attached to a different loop", and a pool disposed from an
  already-closed loop surfaces as an unraisable exception at GC time — which
  ``pytest.ini`` turns into a failure. NullPool opens and closes its connection inside
  whichever loop asked for it, so one service object is safe to drive both from a
  seeding ``asyncio.run()`` and from the request loop.

Exempt from the ``make_x(db, ...)`` factory contract: there is no ORM session to pass —
the collaborator is the ADK service itself.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Iterable, Sequence

from sqlalchemy import text

from app import edition

__all__ = [
    "ADK_SERVICE_IMPORT_SITES",
    "adk_db_service",
    "delete_adk_sessions",
    "install_adk_db_service",
    "make_db_adk_session",
    "set_session_update_time",
]

#: Every module that did ``from app.services.adk_session import get_session_service``.
#: Patching only the definition site leaves the other one bound to the real function.
ADK_SERVICE_IMPORT_SITES: tuple[str, ...] = (
    "app.services.adk_session.get_session_service",
    # the admin's reading of chats is the cloud edition's
    *(("app.services.admin_sessions.get_session_service",) if edition.CLOUD else ()),
    # routes/admin_sessions.py no longer imports it: its transcript reads go
    # through services/admin_sessions.load_session_messages (patched above).
)


def adk_db_service() -> Any:
    """A ``DatabaseSessionService`` on the test database with no connection pool.

    Constructing the service does NOT create ADK's tables — ``_prepare_tables`` runs
    lazily, on the first *operation*. So one throwaway read is issued here: without it a
    test that only reads (``unknown session is 404``) hits ``UndefinedTableError`` and
    the route 500s, and it passed only when some earlier test in the same per-worker
    database happened to seed a row first. Bootstrapping here makes ADK tests
    order-independent instead of quietly coupled.
    """
    from google.adk.sessions import DatabaseSessionService
    from sqlalchemy.pool import NullPool

    from app.config import settings
    from app.services.adk_session import APP_NAME

    url = settings.database_url
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    service = DatabaseSessionService(url, poolclass=NullPool)
    asyncio.run(
        service.get_session(
            app_name=APP_NAME, user_id="_table_bootstrap", session_id="_table_bootstrap"
        )
    )
    return service


def install_adk_db_service(monkeypatch: Any, service: Any) -> None:
    """Make every ``get_session_service()`` call site hand back ``service``."""
    for target in ADK_SERVICE_IMPORT_SITES:
        monkeypatch.setattr(target, lambda _s=service: _s)


def make_db_adk_session(
    service: Any,
    user_id: str,
    *,
    session_id: str | None = None,
    state: dict[str, Any] | None = None,
    messages: Iterable[tuple[str, str]] = (),
) -> str:
    """Create one committed ADK session (plus optional events) and return its id.

    ``messages`` is a sequence of ``(author, text)`` pairs appended as real ADK events.
    Hand-writing ``events.event_data`` would pin ADK's serialization format instead of
    our reaction to it, which is the opposite of what these tests are for.
    """
    from app.services.adk_session import APP_NAME

    sid = session_id or f"t-adk-{uuid.uuid4().hex[:10]}"

    async def _seed() -> None:
        session = await service.create_session(
            app_name=APP_NAME,
            user_id=str(user_id),
            session_id=sid,
            state=dict(state or {}),
        )
        if messages:
            from google.adk.events import Event
            from google.genai import types

            for author, body in messages:
                await service.append_event(
                    session,
                    Event(
                        author=author,
                        content=types.Content(
                            role="user" if author == "user" else "model",
                            parts=[types.Part(text=body)],
                        ),
                    ),
                )

    asyncio.run(_seed())
    return sid


def set_session_update_time(session_id: str, when: datetime) -> None:
    """Force ``sessions.update_time`` — the column the admin list orders by.

    ``create_session`` and ``append_event`` both stamp "now", so without this the order
    is decided by microseconds and an ordering assertion proves nothing.
    """
    from tests.support.concurrency import race_engine

    with race_engine().connect() as conn:
        conn.execute(
            text("UPDATE sessions SET update_time = :ts WHERE id = :sid"),
            {"ts": when.replace(tzinfo=None), "sid": session_id},
        )
        conn.commit()


def delete_adk_sessions(session_ids: Sequence[str]) -> None:
    """Remove exactly these sessions and their events. Scoped by id, never by table."""
    ids = [s for s in session_ids if s]
    if not ids:
        return
    from tests.support.concurrency import race_engine

    with race_engine().connect() as conn:
        # Fail instead of hanging. This runs on its own connection, so any row a
        # test left locked in *its* still-open transaction would block here — and
        # because this is teardown, the test's transaction cannot roll back until
        # teardown returns. That is a genuine deadlock with no timeout on either
        # side: it wedged a full suite run for 1h53m before it was noticed. A
        # lock_timeout converts that into a fast, legible failure pointing at the
        # test that forgot to roll back (see `test_retention_empty_sessions.py`,
        # whose fixture now does).
        conn.execute(text("SET lock_timeout = '10s'"))
        conn.execute(text("DELETE FROM events WHERE session_id = ANY(:ids)"), {"ids": ids})
        conn.execute(text("DELETE FROM sessions WHERE id = ANY(:ids)"), {"ids": ids})
        conn.commit()
