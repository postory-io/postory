"""Disconnect clears session-state references whether ADK's ``sessions.state`` is
``json`` or ``jsonb``.

google-adk creates ``state`` as ``json`` on a new database (its DynamicJSON keeps
key order); databases created by older google-adk have ``jsonb``. The cleanup SQL
used jsonb-only operators on the bare column, so disconnect returned 500 on a fresh
database. Each case runs the real cleanup against a
temporary ``sessions`` table of one column type: it shadows the public table for this
connection and goes away with the test's rolled-back transaction.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import text

from app.services.connectors import disconnect_connection
from tests.factories import make_threads_connection

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _no_provider_revoke(monkeypatch):
    monkeypatch.setattr(
        "app.services.connector_revoke.revoke_connection", lambda *a, **kw: None
    )


def _sessions_table(db, column_type: str) -> None:
    db.execute(
        text(
            "CREATE TEMP TABLE sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            f"id VARCHAR(128) NOT NULL, state {column_type} NOT NULL, "
            "create_time TIMESTAMP NOT NULL DEFAULT now(), "
            "update_time TIMESTAMP NOT NULL DEFAULT now(), "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )
    db.flush()


def _seed(db, user_id: str, session_id: str, state: dict) -> None:
    db.execute(
        text(
            "INSERT INTO sessions (app_name, user_id, id, state) "
            "VALUES ('postory', :u, :i, CAST(:s AS json))"
        ),
        {"u": user_id, "i": session_id, "s": json.dumps(state)},
    )


def _state(db, session_id: str) -> dict:
    raw = db.execute(
        text("SELECT state::text FROM sessions WHERE id = :i"), {"i": session_id}
    ).scalar_one()
    return json.loads(raw)


@pytest.mark.asyncio
@pytest.mark.parametrize("column_type", ["json", "jsonb"])
async def test_disconnect_clears_session_and_post_bindings(db, user, column_type):
    _sessions_table(db, column_type)
    conn = make_threads_connection(db, user)
    other = str(uuid.uuid4())
    cid = str(conn.id)
    uid = str(user.id)
    _seed(db, uid, "bound", {
        "session_name": "a",
        "social_connection_id": cid,
        "social_connection_platform": "threads",
        "social_connection_username": "me",
        "social_connection_avatar_url": "https://x/a.png",
        "posts": [{"text": "p1", "social_connection_id": cid},
                  {"text": "p2", "social_connection_id": other}],
        "archived_posts": [{"text": "old", "social_connection_id": cid}],
    })
    _seed(db, uid, "posts-only", {
        "social_connection_id": other,
        "posts": [{"text": "p3", "social_connection_id": cid}],
    })
    _seed(db, uid, "untouched", {"social_connection_id": other, "posts": []})
    db.commit()

    await disconnect_connection(db, user.id, conn.id, BackgroundTasks())

    db.expire_all()
    bound = _state(db, "bound")
    assert bound["session_name"] == "a"
    for key in ("social_connection_id", "social_connection_platform",
                "social_connection_username", "social_connection_avatar_url"):
        assert bound[key] is None
    # A post left with no account of its own is on none, never on the chat's main one.
    none = {"social_connection_id": None, "accounts_cleared": True, "accounts_set": True, "per_connection_settings": {},
            "main_account_gone": True}  # the draft it is saved as keeps it
    assert bound["posts"] == [{"text": "p1", **none},
                              {"text": "p2", "social_connection_id": other}]
    assert bound["archived_posts"] == [{"text": "old", **none}]

    posts_only = _state(db, "posts-only")
    assert posts_only["social_connection_id"] == other
    assert posts_only["posts"] == [{"text": "p3", **none}]
    assert "archived_posts" not in posts_only  # no key before: none added, never fails

    assert _state(db, "untouched") == {"social_connection_id": other, "posts": []}
    assert db.execute(
        text("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
             "WHERE attrelid = 'pg_temp.sessions'::regclass AND attname = 'state'")
    ).scalar_one() == column_type
