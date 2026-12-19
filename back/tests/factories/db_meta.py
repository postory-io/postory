"""Schema-drift toolkit for ``tests/integration/db/``.

Every helper here compares the *models* against the *migrated database* — two
independent sources of truth — so a drift is a red test instead of a silent
``alembic revision --autogenerate`` that ships a ``drop_table`` months later.

Nothing in this module mutates schema. The one subprocess helper
(``env_subset_removed_tables``) reflects a read-only connection built from the
already-provisioned test-database URL; it never issues DDL.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import namedtuple

from sqlalchemy import MetaData, text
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

# Indexes / unique constraints that live ONLY in a migration, invisible to the
# models. Each is deliberate; the justification is why a rebuild-from-model
# (create_all) would silently omit it.
MIGRATION_ONLY_INDEXES: frozenset[str] = frozenset(
    {
        # business invariant: at most one active audit per connection
        "uq_profile_audit_runs_active_per_conn",
        # partial indexes for balance-funded spend accounting (derived wallet balance)
        "ix_profile_audit_runs_funding_balance",
        # partial index serving the tiny "list examples" set: `(created_at) WHERE
        # is_example AND deleted_at IS NULL` — a partial predicate the model cannot
        # declare without Alembic autogenerate trying to re-create it on every run.
        "ix_profile_audit_runs_is_example",
        # per-user email-log ordering
        "ix_email_log_user_sent_at",
        # Functional unique index on lower(email) — one mailbox, one account.
        # Expression indexes cannot be declared on the model the way
        # a column index can, and declaring it as `Index(..., func.lower(...))`
        # would make Alembic autogenerate try to re-create it on every run.
        "ix_users_email_lower_unique",
    }
)

# Tables that exist in the per-worker test database but are not model-owned:
# ``alembic_version`` is Alembic's own bookkeeping (compare_metadata ignores it),
# ``_test_schema_fingerprint`` is the conftest template stamp. ADK owns its five
# session-store tables and can create them during an earlier test on this worker.
# They never belong to Base.metadata: alembic/env.py's _include_object excludes
# exactly these names too. Keep this independent ownership baseline explicit so
# an unknown product table still surfaces as a real remove_table operation.
NON_MODEL_TABLES: frozenset[str] = frozenset(
    {
        "alembic_version", "_test_schema_fingerprint",
        "sessions", "events", "app_states", "user_states", "adk_internal_metadata",
    }
)

# Wallet indexes are owned by tests/integration/db/test_wallet_constraints.py;
# excluded from the sweeps here so the two files never both pin the same drift.
WALLET_INDEX_TABLES: frozenset[str] = frozenset({"wallet_transactions"})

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
def reflect_db(connection: Connection) -> MetaData:
    """A fresh ``MetaData`` reflected from the live test database."""
    meta = MetaData()
    meta.reflect(bind=connection)
    return meta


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


def db_indexes(connection: Connection, table: str) -> dict[str, str]:
    """``{index_name: index_definition}`` for one table (from ``pg_indexes``)."""
    return {
        r[0]: r[1]
        for r in connection.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = :t"),
            {"t": table},
        )
    }


def db_constraints(connection: Connection, table: str, contype: str) -> dict[str, str]:
    """``{constraint_name: definition}`` for one table, filtered by ``contype``
    ('u' unique, 'c' check, 'p' primary, 'f' foreign)."""
    return {
        r[0]: r[1]
        for r in connection.execute(
            text(
                """
                SELECT c.conname, pg_get_constraintdef(c.oid)
                FROM pg_constraint c
                JOIN pg_class t ON t.oid = c.conrelid
                WHERE t.relname = :t AND c.contype = :ct
                """
            ),
            {"t": table, "ct": contype},
        )
    }


def enum_labels(connection: Connection, type_name: str) -> tuple[str, ...]:
    """The ordered label set of a Postgres ENUM type."""
    return tuple(
        r[0]
        for r in connection.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = :n ORDER BY e.enumsortorder"
            ),
            {"n": type_name},
        )
    )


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


# --------------------------------------------------------------------------- #
# autogenerate diffs
# --------------------------------------------------------------------------- #
def _normalize(diffs) -> list[dict]:
    """Flatten alembic's nested diff list into ``{op, table, name}`` dicts."""
    out: list[dict] = []
    for d in diffs:
        # column-level ops come grouped in a sub-list
        group = d if isinstance(d, list) else [d]
        for op in group:
            kind = op[0]
            if kind in ("add_table", "remove_table"):
                out.append({"op": kind, "table": op[1].name, "name": op[1].name})
            elif kind in ("add_index", "remove_index"):
                out.append(
                    {"op": kind, "table": op[1].table.name, "name": op[1].name}
                )
            elif kind in ("add_constraint", "remove_constraint"):
                out.append(
                    {
                        "op": kind,
                        "table": getattr(op[1].table, "name", None),
                        "name": op[1].name,
                    }
                )
            elif kind in ("add_column", "remove_column"):
                out.append(
                    {"op": kind, "table": op[2], "name": op[3].name}
                )
            else:  # modify_* : ("modify_x", schema, table, column, ...)
                out.append(
                    {"op": kind, "table": op[2], "name": op[3]}
                )
    return out


def metadata_diff(connection: Connection) -> list[dict]:
    """Full model-vs-DB diff (all models imported), normalized and de-noised.

    Known non-model tables (test bookkeeping and ADK's session store) are
    filtered out; every other entry is a genuine model↔database difference.
    """
    import app.main  # noqa: F401  force every model onto Base.metadata
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.database import Base

    ctx = MigrationContext.configure(
        connection,
        opts={"compare_type": True, "compare_server_default": True},
    )
    diffs = _normalize(compare_metadata(ctx, Base.metadata))
    return [d for d in diffs if d.get("table") not in NON_MODEL_TABLES]


_ENV_SUBSET_SCRIPT = r"""
import json, sys
from sqlalchemy import create_engine
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
# Import EXACTLY what alembic/env.py imports — nothing more.
from app.database import Base
from app.models import SocialConnection, User  # noqa: F401
from app.models.scheduled_post import ScheduledPost  # noqa: F401
eng = create_engine(sys.argv[1])
with eng.connect() as conn:
    ctx = MigrationContext.configure(
        conn, opts={"compare_type": True, "compare_server_default": True}
    )
    removed = [
        d[1].name
        for d in compare_metadata(ctx, Base.metadata)
        if isinstance(d, tuple) and d[0] == "remove_table"
    ]
print(json.dumps(removed))
"""


def env_subset_removed_tables(database_url: str) -> list[str]:
    """Tables ``alembic revision --autogenerate`` would DROP under the real
    ``env.py`` import set. Run in a subprocess so only env.py's imports register
    on ``Base.metadata`` (this process has already imported every model)."""
    proc = subprocess.run(
        [sys.executable, "-c", _ENV_SUBSET_SCRIPT, database_url],
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"env-subset diff failed:\n{proc.stdout}\n{proc.stderr}")
    removed = json.loads(proc.stdout.strip().splitlines()[-1])
    return [t for t in removed if t not in NON_MODEL_TABLES]
