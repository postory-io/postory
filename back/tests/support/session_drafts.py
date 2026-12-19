"""Seed a chat session's board post — the one honest "session draft" a web publish
may name without a ``posts`` row (``publish/session_direct.is_session_draft``).

ADK creates its own ``sessions`` table (no Alembic migration), so the test DB has
none: a TEMP table on the test's own connection stands in, with ADK's columns.
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy import text


def session_table(db) -> None:
    """The TEMP ``sessions`` table alone, for code that reads a chat's state where it holds none."""
    db.execute(
        text(
            "CREATE TEMP TABLE IF NOT EXISTS sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSON NOT NULL, "
            "create_time TIMESTAMP NOT NULL DEFAULT now(), "
            "update_time TIMESTAMP NOT NULL DEFAULT now(), "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )


def seed_session_post(db, user_id, post_id, *, session_id: str | None = None) -> str:
    """Put ``post_id`` on the board of a new session of ``user_id``; return its id."""
    session_table(db)
    session_id = session_id or str(uuid.uuid4())
    state = {"posts": [{"id": str(post_id), "post": "a board post, never saved"}]}
    db.execute(
        text(
            "INSERT INTO sessions (app_name, user_id, id, state) "
            "VALUES ('postory', :u, :i, CAST(:s AS json))"
        ),
        {"u": str(user_id), "i": session_id, "s": json.dumps(state)},
    )
    db.flush()
    return session_id
