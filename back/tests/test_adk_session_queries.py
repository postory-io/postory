"""The three raw-SQL helpers on `app/services/adk_session.py`.

`list_sessions_paginated`, `delete_session` and `delete_all_user_sessions` deliberately
bypass ADK's session service and run their own SQL on `service.db_engine`. That makes
them the one part of this module a fake cannot cover: the cursor's
`(update_time DESC, id ASC)` composite key, the `app_name`/`user_id` scoping and the
events-before-sessions delete order are all Postgres-side behaviour, and every one of
them is either the chat sidebar's pagination contract or a tenant boundary.

Split out of `tests/test_adk_session.py` (which owns `update_session_state`'s
optimistic-concurrency and Redis busy-flag behaviour) because these need real rows in the
ADK-owned `sessions` / `events` tables — Alembic does not own them, ADK creates them
lazily on first use — and therefore a completely different fixture stack.

Everything here commits outside the per-test rollback, so every helper records what it
created and the fixture removes exactly those ids. Never the table.

`sessions.user_id` is a plain string column with no FK to `users`, so a bare UUID is a
complete tenant for these queries and no committed `User` row is needed.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.services.adk_session import (
    APP_NAME,
    delete_all_user_sessions,
    delete_session,
    list_sessions_paginated,
)
from tests.factories.adk_db_sessions import (
    adk_db_service,
    delete_adk_sessions,
    install_adk_db_service,
    make_db_adk_session,
    set_session_update_time,
)

pytestmark = pytest.mark.integration

#: Everything the sidebar query is allowed to project. Session `state` holds posts,
#: archived posts and KB sources; pulling the whole column into a list endpoint is how
#: this query got written in the first place.
SIDEBAR_COLUMNS = {
    "id",
    "create_time",
    "name",
    "last_message",
    "mode",
    "models",
    "social_connection_id",
    "social_connection_platform",
    "social_connection_username",
    "social_connection_avatar_url",
    "studio_source",
    "surface",
}


def _parked_event_loop():
    """The loop currently installed as "the" event loop, WITHOUT creating one.

    `asyncio.get_event_loop()` would create (and park) a loop when none is set, which is
    the opposite of what this is for.
    """
    local = getattr(asyncio.get_event_loop_policy(), "_local", None)
    return getattr(local, "_loop", None)


@pytest.fixture()
def adk_db(monkeypatch):
    """A real ADK service on the test DB, with id-scoped cleanup of everything seeded.

    The loop bookkeeping is not incidental: `asyncio.run()` — which both the seeding
    factory and these tests use — clears the process-wide current event loop on the way
    out. pytest-asyncio parks one there for every `async def` test in the run, and
    dropping the last reference to it surfaces later as an "unclosed event loop"
    ResourceWarning from the garbage collector — noise with no bug behind it, which
    `error::PytestUnraisableExceptionWarning` can then charge to an unrelated test. Put
    back exactly what was there.
    """
    parked = _parked_event_loop()
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    created: list[str] = []
    created_pairs: list[tuple[str, str]] = []

    def seed(user_id, *, when=None, **kw) -> str:
        sid = make_db_adk_session(service, str(user_id), **kw)
        created.append(sid)
        created_pairs.append((str(user_id), sid))
        if when is not None:
            # create/append both stamp "now", so ordering assertions need an explicit
            # update_time or they are decided by microseconds and prove nothing.
            set_session_update_time(sid, when)
        return sid

    try:
        yield SimpleNamespace(seed=seed, service=service)
    finally:
        delete_adk_sessions(created)
        from tests.support.concurrency import race_engine

        with race_engine().begin() as conn:
            for uid, sid in created_pairs:
                conn.execute(
                    text("DELETE FROM studio_deletions WHERE kind = 'ai' "
                         "AND user_id = CAST(:uid AS uuid) AND object_id = :sid"),
                    {"uid": uid, "sid": sid},
                )
                conn.execute(
                    text("DELETE FROM agent_requests WHERE user_id = CAST(:uid AS uuid) "
                         "AND session_id = :sid"),
                    {"uid": uid, "sid": sid},
                )
        asyncio.set_event_loop(parked)


def _row_counts(session_id: str, user_id) -> tuple[int, int]:
    """(sessions, events) still stored for exactly this (user, session) pair."""
    from tests.support.concurrency import race_engine

    params = {"app": APP_NAME, "uid": str(user_id), "sid": session_id}
    with race_engine().connect() as conn:
        sessions = conn.execute(
            text("SELECT count(*) FROM sessions WHERE app_name=:app AND user_id=:uid AND id=:sid"),
            params,
        ).scalar()
        events = conn.execute(
            text(
                "SELECT count(*) FROM events "
                "WHERE app_name=:app AND user_id=:uid AND session_id=:sid"
            ),
            params,
        ).scalar()
    return sessions, events


def _user_states(user_id) -> int:
    from tests.support.concurrency import race_engine

    with race_engine().connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM user_states WHERE app_name=:app AND user_id=:uid"),
            {"app": APP_NAME, "uid": str(user_id)},
        ).scalar()


def test_list_paginated_returns_only_sidebar_columns_newest_first(adk_db):
    """The chat sidebar's whole contract: newest first, projected, bounded.

    `has_more` is derived from a `limit + 1` fetch, so an off-by-one there either hides a
    page from the FE's infinite scroll or reports more when there is none.
    """
    uid = uuid.uuid4()
    base = datetime(2026, 3, 1, 12, 0, 0)
    ids = [
        adk_db.seed(
            uid,
            state={"session_name": f"chat {i}", "last_message": f"m{i}", "posts": [{"id": "p"}]},
            when=base + timedelta(minutes=i),
        )
        for i in range(5)
    ]

    rows, cursor, has_more = asyncio.run(list_sessions_paginated(uid, limit=3))

    assert [r["id"] for r in rows] == list(reversed(ids))[:3]
    assert has_more is True
    assert cursor == ids[2]
    # `posts` must not be in here — the projection is the only thing keeping session
    # state (posts, archived posts, KB sources) out of a list response.
    assert set(rows[0].keys()) == SIDEBAR_COLUMNS
    assert rows[0]["name"] == "chat 4"
    assert rows[0]["last_message"] == "m4"

    rows, cursor, has_more = asyncio.run(list_sessions_paginated(uid, limit=10))
    assert len(rows) == 5
    assert has_more is False
    assert cursor is None


def test_cursor_pages_project_the_same_columns_as_the_first_page(adk_db):
    """The cursor branch carries its own *copy* of the ten-column SELECT list.

    Every other cursor assertion in this file reads `id` only, so a column renamed,
    dropped or added in one of the two duplicated projections and not the other is
    completely invisible to them. What the user sees is page one of the sidebar showing
    chat names and avatars and page two — the moment infinite scroll fires — showing
    "No name" with no error anywhere.
    """
    uid = uuid.uuid4()
    base = datetime(2026, 3, 5, 9, 0, 0)
    for i in range(2):
        adk_db.seed(
            uid,
            state={
                "session_name": f"chat {i}",
                "last_message": f"m{i}",
                "social_connection_id": f"conn-{i}",
                "social_connection_platform": "x",
                "social_connection_username": f"user{i}",
                "social_connection_avatar_url": f"https://img/{i}.png",
            },
            when=base + timedelta(minutes=i),
        )

    page1, cursor, has_more = asyncio.run(list_sessions_paginated(uid, limit=1))
    assert has_more is True
    page2, _, _ = asyncio.run(list_sessions_paginated(uid, limit=1, cursor=cursor))

    assert set(page2[0].keys()) == set(page1[0].keys()) == SIDEBAR_COLUMNS
    # ...and every one of them is actually populated on the second page, not just present.
    older = page2[0]
    assert older["name"] == "chat 0"
    assert older["last_message"] == "m0"
    assert older["social_connection_id"] == "conn-0"
    assert older["social_connection_platform"] == "x"
    assert older["social_connection_username"] == "user0"
    assert older["social_connection_avatar_url"] == "https://img/0.png"


def test_mode_and_models_arrive_as_json_the_route_can_parse(adk_db):
    """`mode` and `models` are the only two fields selected with `->` instead of `->>`.

    That is not cosmetic. The route feeds these values straight into
    `get_dropdown_from_state` / `get_dropdown_list_from_state`, both of which return
    `None` for anything that is not a dict/list — so switching either column to `->>`
    (or letting the driver hand back raw JSON text) silently strips the mode and model
    chips off every row in the chat sidebar. 200 OK, no log, no exception.

    `create_time` is asserted alongside because it is the one non-JSON column here and
    it comes back **naive**; the route passes it to `SessionResponse.created_at`
    untouched, so anything downstream that localises it must not assume tz-awareness.
    """
    from app.api.routes.sessions import (
        get_dropdown_from_state,
        get_dropdown_list_from_state,
    )

    uid = uuid.uuid4()
    adk_db.seed(
        uid,
        state={
            "session_name": "typed",
            "mode": {"slug": "chat", "name": "Chat"},
            "models": [{"slug": "sonnet", "name": "Sonnet"}],
        },
    )

    (row,), _, _ = asyncio.run(list_sessions_paginated(uid, limit=5))

    assert row["mode"] == {"slug": "chat", "name": "Chat"}
    assert row["models"] == [{"slug": "sonnet", "name": "Sonnet"}]
    state = dict(row)
    assert get_dropdown_from_state(state, "mode").slug == "chat"
    assert [o.slug for o in get_dropdown_list_from_state(state, "models")] == ["sonnet"]
    assert row["create_time"].tzinfo is None


def test_cursor_pages_cover_every_session_exactly_once(adk_db):
    """Paging must not duplicate or drop a chat across the page boundary.

    Both halves matter: a cursor returns rows *strictly* after it (not including it), and
    walking the cursor to exhaustion reproduces the unpaginated order exactly.
    """
    uid = uuid.uuid4()
    base = datetime(2026, 3, 3, 8, 0, 0)
    ids = [adk_db.seed(uid, when=base + timedelta(minutes=i)) for i in range(5)]
    newest_first = list(reversed(ids))

    # Cursor = the second row of page one; ids[3] itself must not come back.
    rows, _, _ = asyncio.run(list_sessions_paginated(uid, limit=10, cursor=ids[3]))
    assert [r["id"] for r in rows] == newest_first[2:]

    seen: list[str] = []
    cursor = None
    for _ in range(5):
        rows, cursor, has_more = asyncio.run(
            list_sessions_paginated(uid, limit=2, cursor=cursor)
        )
        seen += [r["id"] for r in rows]
        if not has_more:
            break
    assert seen == newest_first


def test_identical_update_times_paginate_without_repeats(adk_db):
    """Why the cursor is a composite key and not just `update_time`.

    Two chats can share an `update_time` (same-second writes, or a restore that stamps a
    batch). On `update_time` alone the `<` predicate would skip the tie partner and `<=`
    would repeat the cursor row forever; `(update_time = ... AND id > :cursor)` is what
    makes the boundary exact.
    """
    uid = uuid.uuid4()
    stamp = datetime(2026, 3, 4, 10, 30, 0)
    suffix = uuid.uuid4().hex[:8]
    first, second = sorted(
        adk_db.seed(uid, session_id=f"t-adk-tie-{c}-{suffix}", when=stamp) for c in "ab"
    )

    page1, cursor, has_more = asyncio.run(list_sessions_paginated(uid, limit=1))
    assert [r["id"] for r in page1] == [first]  # ORDER BY update_time DESC, id ASC
    assert has_more is True

    page2, _, has_more2 = asyncio.run(list_sessions_paginated(uid, limit=1, cursor=cursor))
    assert [r["id"] for r in page2] == [second]
    assert has_more2 is False


def test_list_paginated_never_crosses_tenants(adk_db):
    """`user_id` is the only tenant scope on the ADK tables; there is no FK, no
    row-level security and no ownership check anywhere upstream of this query."""
    mine_uid, other_uid = uuid.uuid4(), uuid.uuid4()
    mine = [adk_db.seed(mine_uid) for _ in range(2)]
    theirs = [adk_db.seed(other_uid) for _ in range(2)]

    rows, _, _ = asyncio.run(list_sessions_paginated(mine_uid, limit=50))

    assert sorted(r["id"] for r in rows) == sorted(mine)
    assert not set(theirs) & {r["id"] for r in rows}


def test_cursor_pointing_at_a_deleted_session_returns_nothing(adk_db):
    """Documents (does not endorse) what happens when the cursor row is gone.

    The `cursor_row` CTE is empty, so every comparison is NULL and the page comes back
    empty: the FE's infinite scroll silently stops instead of 500ing. Deleting a chat you
    have already scrolled past is enough to trigger it.
    """
    uid = uuid.uuid4()
    adk_db.seed(uid)
    adk_db.seed(uid)

    rows, cursor, has_more = asyncio.run(
        list_sessions_paginated(uid, limit=10, cursor=f"t-adk-gone-{uuid.uuid4().hex[:8]}")
    )

    assert rows == []
    assert cursor is None
    assert has_more is False


def test_delete_session_removes_only_the_calling_users_copy(adk_db):
    """The sessions PK is `(app_name, user_id, id)`, so a session id is NOT
    globally unique and an unscoped `DELETE ... WHERE id = :id` would take another
    tenant's chat with it. Both statements must carry `user_id`.

    Events go first because the FK is declared without `ON DELETE CASCADE` on the app's
    side of the contract; the assertion checks both tables so a reordering that leaves
    orphan events behind is visible.
    """
    mine_uid, other_uid = uuid.uuid4(), uuid.uuid4()
    shared = f"t-adk-shared-{uuid.uuid4().hex[:8]}"
    messages = [("user", "one"), ("postory_root", "two"), ("user", "three")]
    adk_db.seed(mine_uid, session_id=shared, messages=messages)
    adk_db.seed(other_uid, session_id=shared, messages=messages)

    assert asyncio.run(delete_session(mine_uid, shared)) is True

    assert _row_counts(shared, mine_uid) == (0, 0)
    assert _row_counts(shared, other_uid) == (1, 3)


def test_delete_all_user_sessions_returns_the_count_and_spares_everyone_else(adk_db):
    """This runs from account deletion and the admin user purge, so its blast
    radius is a whole tenant's chat history and its return value is what those flows
    report back. An unscoped delete here empties the table for every user."""
    mine_uid, other_uid = uuid.uuid4(), uuid.uuid4()
    mine = [adk_db.seed(mine_uid, messages=[("user", "hi")]) for _ in range(3)]
    theirs = [adk_db.seed(other_uid, messages=[("user", "hi")]) for _ in range(2)]
    # ADK writes one user_states row beside a user's first session.
    assert (_user_states(mine_uid), _user_states(other_uid)) == (1, 1)

    assert asyncio.run(delete_all_user_sessions(mine_uid)) == 3

    assert [_row_counts(s, mine_uid) for s in mine] == [(0, 0)] * 3
    assert [_row_counts(s, other_uid) for s in theirs] == [(1, 1)] * 2
    assert (_user_states(mine_uid), _user_states(other_uid)) == (0, 1)
