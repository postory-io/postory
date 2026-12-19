"""Per-user data export for GDPR Art.15 / Art.20.

There was no export capability at all, so a subject-access request meant
hand-writing SQL across ~30 tables under a 30-day clock. The export reflects its
table list from the live schema, and the drift guard below is what keeps that
honest: the only tables reflection *cannot* see are the ones whose ``user_id``
carries no foreign key, and this fails the moment the schema grows another one.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.services.user_export import (
    ADK_TABLES,
    NO_FK_USER_TABLES,
    discover_tables_referencing,
    export_user_data,
    user_table_map,
)
from tests.factories import make_connection, make_post, make_user

pytestmark = [pytest.mark.integration, pytest.mark.db]


def test_no_fk_user_tables_list_has_not_drifted(db):
    """Every user_id column WITHOUT a foreign key must be hand-listed or ADK-owned.

    Reflection walks foreign keys, so a new table with a bare ``user_id`` column
    would be silently invisible to both the export and the erasure purge — the
    exact shape of.
    """
    rows = db.execute(
        text(
            """
            SELECT c.table_name
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_schema = c.table_schema
             AND t.table_name = c.table_name
            WHERE c.table_schema = 'public'
              -- BASE TABLE only. A deploy-window compat VIEW (a table
              -- rename's expand step) exposes the base table's columns
              -- under the old name and carries no constraints of its own, so
              -- it would read as an untracked table while the rows behind it
              -- are already exported and purged through the real table.
              AND t.table_type = 'BASE TABLE'
              AND c.column_name = 'user_id'
              AND NOT EXISTS (
                SELECT 1
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON kcu.constraint_name = tc.constraint_name
                 AND kcu.constraint_schema = tc.constraint_schema
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema = 'public'
                  AND tc.table_name = c.table_name
                  AND kcu.column_name = 'user_id'
              )
            """
        )
    ).all()
    unreflected = {row[0] for row in rows}
    known = set(NO_FK_USER_TABLES) | set(ADK_TABLES)

    assert unreflected <= known, (
        "new table(s) with an FK-less user_id column: "
        f"{sorted(unreflected - known)} — add them to NO_FK_USER_TABLES in "
        "app/services/user_export.py AND to purge_user_data in "
        "app/services/user_deletion.py"
    )


def test_export_collects_the_users_own_rows_only(db):
    user = make_user(db)
    other = make_user(db)
    mine = make_post(db, user, content="my draft", status="draft")
    theirs = make_post(db, other, content="their draft", status="draft")

    payload = export_user_data(db, user.id)

    contents = [row["content"] for row in payload["tables"]["posts"]]
    assert "my draft" in contents
    assert "their draft" not in contents
    assert str(mine.id) in [str(row["id"]) for row in payload["tables"]["posts"]]
    assert str(theirs.id) not in [str(row["id"]) for row in payload["tables"]["posts"]]


def test_export_includes_the_user_row_without_the_password_hash(db):
    user = make_user(db)

    payload = export_user_data(db, user.id)

    exported = payload["tables"]["users"][0]
    assert exported["email"] == user.email
    assert "password_hash" in exported
    assert exported["password_hash"] != user.password_hash
    assert "redacted" in exported["password_hash"]


def test_export_never_hands_back_oauth_tokens(db):
    """Art.15 does not require returning third-party credentials we hold."""
    user = make_user(db)
    make_connection(db, user, platform="x")

    payload = export_user_data(db, user.id)

    connection = payload["tables"]["social_connections"][0]
    assert "redacted" in connection["access_token"]
    assert "redacted" in connection["refresh_token"]
    # Non-credential connection data is still exported — it IS their data.
    assert connection["platform"] == "x"


def test_export_rejects_an_unknown_user(db):
    import uuid

    with pytest.raises(ValueError):
        export_user_data(db, uuid.uuid4())


def test_connection_scoped_tables_are_reachable(db):
    """Rows hanging off social_connections.id, not users.id, must be picked up."""
    mapping = discover_tables_referencing(db, "social_connections")
    assert mapping, "no table references social_connections.id — reflection is broken"
    assert all(isinstance(columns, tuple) and columns for columns in mapping.values())


def test_export_collects_connection_scoped_rows_once(db):
    user = make_user(db)
    make_connection(db, user, platform="x")
    make_connection(db, user, platform="threads")
    other = make_user(db)
    make_connection(db, other, platform="x")

    payload = export_user_data(db, user.id)

    for table, rows in payload["tables"].items():
        if rows and "id" in rows[0]:
            ids = [str(row["id"]) for row in rows]
            assert len(ids) == len(set(ids)), f"{table} exported a row twice"


def test_export_payload_is_json_serialisable(db):
    import json

    user = make_user(db)
    make_post(db, user, status="draft")

    payload = export_user_data(db, user.id)
    # default=str is what the CLI uses for UUID/datetime/Decimal values.
    assert json.dumps(payload, default=str)
