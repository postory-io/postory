"""Schema-drift toolkit for ``tests/integration/db/``.

Every helper here compares the *models* against the *migrated database* — two
independent sources of truth — so a drift is a red test instead of a silent
``alembic revision --autogenerate`` that ships a ``drop_table`` months later.

Nothing in this module mutates schema.
"""

from __future__ import annotations

from collections import namedtuple

from sqlalchemy import text
from sqlalchemy.engine import Connection

# --------------------------------------------------------------------------- #
# Frozen allowlists — the whole point of the parity tests.
# --------------------------------------------------------------------------- #

# The seven FKs to ``users.id`` created WITHOUT ``ON DELETE`` (confdeltype 'a',
# NO ACTION). ``app/services/user_deletion.py`` must hand-clear each of these
# before ``db.delete(user)`` — an eighth entry here means a table whose rows would
# either block the delete or orphan, so I7 fails CI until purge_user_data is
# updated.
FKS_WITHOUT_ONDELETE: frozenset[tuple[str, str]] = frozenset(
    {
        ("posts", "user_id"),
        ("post_media", "user_id"),
        ("post_segments", "user_id"),
        ("social_connections", "user_id"),
        ("support_tickets", "user_id"),
        ("support_ticket_media", "user_id"),
    }
)

# Tables in the test database that no model owns: Alembic's bookkeeping, the conftest template stamp and
# google-adk's session store (the set ``alembic/env.py`` leaves out).
NON_MODEL_TABLES: frozenset[str] = frozenset(
    {
        "alembic_version",
        "_test_schema_fingerprint",
        "sessions",
        "events",
        "app_states",
        "user_states",
        "adk_internal_metadata",
    }
)

FkRow = namedtuple("FkRow", "name table column ref_table ondelete")

_CONFDELTYPE = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}


# --------------------------------------------------------------------------- #
# Reflection helpers
# --------------------------------------------------------------------------- #
def db_fks(connection: Connection) -> list[FkRow]:
    """Every foreign key in the public schema with its decoded ``ON DELETE`` rule."""
    rows = connection.execute(
        text(
            """
            SELECT c.conname, tbl.relname, att.attname, ref.relname, c.confdeltype
            FROM pg_constraint c
            JOIN pg_class tbl ON tbl.oid = c.conrelid
            JOIN pg_class ref ON ref.oid = c.confrelid
            JOIN pg_attribute att ON att.attrelid = c.conrelid
                 AND att.attnum = ANY (c.conkey)
            JOIN pg_namespace n ON n.oid = tbl.relnamespace
            WHERE c.contype = 'f' AND n.nspname = 'public'
            ORDER BY tbl.relname, att.attname
            """
        )
    ).fetchall()
    return [
        FkRow(r[0], r[1], r[2], r[3], _CONFDELTYPE.get(r[4], r[4])) for r in rows
    ]


def metadata_diff(connection: Connection) -> list[tuple]:
    """What autogenerate would change to make the database match the models, non-model tables left out."""
    import app.main  # noqa: F401 - every model onto Base.metadata
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.database import Base

    def ours(obj, name, type_, reflected, compare_to):
        table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
        return table not in NON_MODEL_TABLES

    context = MigrationContext.configure(
        connection,
        opts={"compare_type": True, "compare_server_default": True, "include_object": ours},
    )
    return compare_metadata(context, Base.metadata)


def db_columns(connection: Connection, table: str) -> dict[str, dict]:
    """``{column_name: {nullable, has_default, char_len}}`` from the catalog."""
    return {
        r[0]: {
            "nullable": r[1] == "YES",
            "has_default": r[2] is not None,
            "char_len": r[3],
        }
        for r in connection.execute(
            text(
                """
                SELECT column_name, is_nullable, column_default, character_maximum_length
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = :t
                """
            ),
            {"t": table},
        )
    }
