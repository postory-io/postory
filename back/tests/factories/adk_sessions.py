"""In-memory stand-in for ADK's ``DatabaseSessionService`` + the state builders.

Why a fake and not the real service
-----------------------------------
The ``sessions`` / ``events`` tables are **ADK-managed, not Alembic-managed**
(``project_adk_session_schema``): the only migration that mentions them creates
them in its ``downgrade()``. The per-worker test database is built by
``alembic upgrade heads``, so those two tables do not exist there at all and the
real ``DatabaseSessionService`` cannot be pointed at it. Every route in
``app/api/routes/sessions.py`` reads and writes session state through it, so a
faithful in-memory double is the only way to exercise those routes end to end.

What is faithful about it
-------------------------
* **Scoping.** Every lookup is keyed by ``(app_name, user_id, session_id)``, so
  a cross-tenant read misses exactly the way it does in Postgres. This is what
  makes the ~15 "user B's session must 404" cases real assertions rather than
  assertions about a dict.
* **Load-returns-a-copy.** ``get_session`` deep-copies the stored state, like a
  fresh JSONB load. Routes mutate the dicts they pull out of ``state["posts"]``
  in place; with a shared reference those mutations would "persist" without the
  route ever calling ``update_session_state``, and a dropped write would still
  look green.
* **``append_event`` applies the delta**, which is what makes the real
  ``adk_session.update_session_state`` (busy flag, delta queue, stale retry) run
  unmodified on top of the fake.

Not faithful, deliberately: the optimistic-concurrency revision marker (already
covered against a purpose-built fake in ``tests/test_adk_session.py``) and the
raw-SQL helpers ``delete_session`` / ``list_sessions_paginated``, which bypass
the service and talk to ``service.db_engine``. The ``fake_adk`` fixture swaps
those two out at the route module's own import site and records their arguments,
so a route that stopped scoping them to the caller still fails.
"""

from __future__ import annotations

import copy
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

import pytest
from google.adk.events import Event
from google.genai import types
from tests.factories.clock import created_stamp

__all__ = [
    "FakeAdkSession",
    "FakeAdkSessionService",
    "adk_text_event",
    "fake_adk",
    "make_session_post",
    "make_session_state",
]


class FakeAdkSession:
    """What ``get_session`` hands back: id/app/user plus mutable state + events."""

    def __init__(
        self,
        app_name: str,
        user_id: str,
        id: str,
        state: Optional[dict[str, Any]] = None,
        events: Optional[list[Any]] = None,
    ) -> None:
        self.app_name = app_name
        self.user_id = user_id
        self.id = id
        self.state: dict[str, Any] = state if state is not None else {}
        self.events: list[Any] = events if events is not None else []


class _Stored:
    def __init__(self, app_name: str, user_id: str, session_id: str, state: dict) -> None:
        now = created_stamp()
        self.app_name = app_name
        self.user_id = user_id
        self.id = session_id
        self.state = state
        self.events: list[Any] = []
        self.create_time = now
        self.update_time = now


class FakeAdkSessionService:
    """``create/get/append_event/delete`` over a dict, scoped like the real table."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], _Stored] = {}
        self.append_calls: list[Any] = []

    # -- helpers used by tests ------------------------------------------- #
    def raw(self, user_id: Any, session_id: str, app_name: str = "postory") -> _Stored | None:
        """The stored row — assert on this, never on a returned copy."""
        return self._rows.get((app_name, str(user_id), session_id))

    def raw_state(self, user_id: Any, session_id: str) -> dict[str, Any]:
        row = self.raw(user_id, session_id)
        assert row is not None, f"no stored session {session_id} for user {user_id}"
        return row.state

    def session_ids(self, user_id: Any, app_name: str = "postory") -> list[str]:
        return [k[2] for k in self._rows if k[0] == app_name and k[1] == str(user_id)]

    def seed(
        self,
        user_id: Any,
        *,
        session_id: Optional[str] = None,
        state: Optional[dict] = None,
        events: Optional[list[Any]] = None,
        app_name: str = "postory",
        update_time: Optional[datetime] = None,
    ) -> str:
        """Create a session directly, bypassing the route. Returns its id."""
        sid = session_id or str(uuid.uuid4())
        row = _Stored(app_name, str(user_id), sid, copy.deepcopy(state or {}))
        row.events = list(events or [])
        if update_time is not None:
            row.update_time = update_time
        self._rows[(app_name, str(user_id), sid)] = row
        return sid

    # -- the DatabaseSessionService surface the app uses ------------------ #
    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: Optional[dict] = None,
        session_id: Optional[str] = None,
    ) -> FakeAdkSession:
        sid = session_id or str(uuid.uuid4())
        row = _Stored(app_name, user_id, sid, copy.deepcopy(state or {}))
        self._rows[(app_name, user_id, sid)] = row
        return FakeAdkSession(app_name, user_id, sid, copy.deepcopy(row.state), [])

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Any = None,
    ) -> Optional[FakeAdkSession]:
        """``config`` mirrors ADK's GetSessionConfig (``after_timestamp`` too —
        events at or after it): num_recent_events=0 means
        the events query is skipped entirely, so a state-only caller really does
        get an event-less session (that's what production does — a test that
        reads .events off such a session must see the empty list, not a pass)."""
        row = self._rows.get((app_name, user_id, session_id))
        if row is None:
            return None
        num_recent = getattr(config, "num_recent_events", None)
        if num_recent == 0:
            events: list[Any] = []
        elif num_recent is not None:
            events = list(row.events)[-num_recent:]
        else:
            events = list(row.events)
        after = getattr(config, "after_timestamp", None)
        if after:
            events = [e for e in events if e.timestamp >= after]
        return FakeAdkSession(
            app_name, user_id, session_id, copy.deepcopy(row.state), events
        )

    async def append_event(self, session: Any, event: Any) -> Any:
        self.append_calls.append(event)
        row = self._rows.get((session.app_name, session.user_id, session.id))
        if row is None:
            raise ValueError(f"Session {session.id} not found.")
        delta = getattr(getattr(event, "actions", None), "state_delta", None) or {}
        for key, value in delta.items():
            row.state[key] = copy.deepcopy(value)
        row.events.append(event)
        row.update_time = created_stamp()
        # BaseSessionService.append_event also mutates the caller's copy.
        session.events.append(event)
        return event

    async def delete_session(self, *, app_name: str, user_id: str, session_id: str) -> None:
        self._rows.pop((app_name, user_id, session_id), None)


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
def make_session_state(**overrides: Any) -> dict[str, Any]:
    """The canonical state ``POST /api/sessions`` writes, before any run."""
    state: dict[str, Any] = {
        "_session_id": None,
        "_user_id": None,
        "mode": None,
        "post_type": None,
        "models": {"slug": "sonnet", "name": "Sonnet"},
        "char_limit": None,
        "language": None,
        "posts": [],
        "selected_post_id": None,
        "archived_posts": [],
        "_timezone": "UTC",
    }
    state.update(overrides)
    return state


def make_session_post(**overrides: Any) -> dict[str, Any]:
    """One entry of ``state["posts"]`` — the dict shape, not the schema object."""
    now = created_stamp().isoformat()
    post: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "post": "hello world",
        "parts": None,
        "is_thread": False,
        "created_at": now,
        "updated_at": now,
        "model": "sonnet",
        "db_post_id": None,
        "topic_tag": None,
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
        "social_connection_id": None,
        "per_connection_settings": {},
    }
    post.update(overrides)
    return post


def adk_text_event(author: str, text: str, *, timestamp: Optional[float] = None) -> Event:
    """A real ``google.adk.events.Event`` carrying one text part.

    Real, not a ``SimpleNamespace``: ``_parse_events_to_messages`` reads
    ``evt.content.parts[*].thought`` / ``.function_call``, which only a genuine
    ``types.Part`` defaults correctly.
    """
    return Event(
        invocation_id=f"inv-{uuid.uuid4().hex[:8]}",
        author=author,
        content=types.Content(
            role="user" if author == "user" else "model",
            parts=[types.Part(text=text)],
        ),
        timestamp=timestamp if timestamp is not None else time.time(),
    )


# --------------------------------------------------------------------------- #
# The fixture
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fake_adk(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAdkSessionService]:
    """Route every session read/write in the process at one in-memory service.

    ``adk_session.get_session_service()`` memoises into the module global
    ``_session_service`` and ``app.services.adk_session``, the three session route
    modules (``sessions``, ``sessions_chat``, ``sessions_posts``) and
    ``app.services.sessions.*`` hold the *same* function objects, so writing that
    one global covers every call site.

    ``delete_session`` and ``list_sessions_paginated`` do not go through the
    service — they open their own async engine and run raw SQL against tables
    this database does not have — so they are replaced at the route module's
    import site with shims over the same store. Their call arguments are
    recorded on ``service.delete_calls`` / ``service.list_calls``: the route's
    real obligation is to scope both to the authenticated caller, and that is
    what those recordings pin.
    """
    from app.api.routes import sessions as routes
    from app.services import adk_session

    service = FakeAdkSessionService()
    service.delete_calls = []  # type: ignore[attr-defined]
    service.list_calls = []  # type: ignore[attr-defined]

    monkeypatch.setattr(adk_session, "_session_service", service)

    async def _delete_session(user_id: Any, session_id: str) -> bool:
        service.delete_calls.append((str(user_id), session_id))  # type: ignore[attr-defined]
        await service.delete_session(
            app_name=adk_session.APP_NAME, user_id=str(user_id), session_id=session_id
        )
        return True

    async def _list_paginated(
        user_id: Any, limit: int = 20, cursor: Optional[str] = None
    ) -> tuple[list[dict], Optional[str], bool]:
        service.list_calls.append(  # type: ignore[attr-defined]
            {"user_id": str(user_id), "limit": limit, "cursor": cursor}
        )
        rows = [
            r
            for r in service._rows.values()
            if r.app_name == adk_session.APP_NAME and r.user_id == str(user_id)
        ]
        # ORDER BY update_time DESC, id ASC — the composite key the real cursor
        # query uses, so a tie in update_time still paginates without repeats.
        rows.sort(key=lambda r: (-r.update_time.timestamp(), r.id))
        if cursor:
            ids = [r.id for r in rows]
            rows = rows[ids.index(cursor) + 1:] if cursor in ids else []
        window = rows[: limit + 1]
        has_more = len(window) > limit
        window = window[:limit]
        out = [
            {
                "id": r.id,
                "create_time": r.create_time,
                "name": r.state.get("session_name"),
                "last_message": r.state.get("last_message"),
                "mode": r.state.get("mode"),
                "models": r.state.get("models"),
                "social_connection_id": r.state.get("social_connection_id"),
                "social_connection_platform": r.state.get("social_connection_platform"),
                "social_connection_username": r.state.get("social_connection_username"),
                "social_connection_avatar_url": r.state.get("social_connection_avatar_url"),
                "studio_source": r.state.get("studio_source"),
            }
            for r in window
        ]
        return out, (out[-1]["id"] if has_more and out else None), has_more

    monkeypatch.setattr(routes, "delete_session", _delete_session)
    monkeypatch.setattr(routes, "list_sessions_paginated", _list_paginated)

    # `_messages_cache` is a process-global keyed by session id; a stale entry
    # from an earlier test would make a freshly seeded session look empty.
    routes._messages_cache.clear()
    try:
        yield service
    finally:
        routes._messages_cache.clear()
