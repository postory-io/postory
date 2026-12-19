"""Per-user data export for GDPR Art.15 (access) / Art.20 (portability).

There was no export capability at all — fulfilling a request meant hand-writing
SQL across ~30 tables plus the ADK chat tables under a 30-day clock, which is
how requests get answered incompletely.

**This is deliberately an operator tool, not a self-serve endpoint.** A
user-facing export is a real feature (async job, storage of the artifact, signed
download, expiry, abuse limits, re-auth, UI) and half-building it would be worse
than not having it. ``back/scripts/export_user_data.py`` is the entry point.

The table list is **reflected from the database at runtime** — every table with a
column FK-referencing ``users.id``, plus every table hanging off
``social_connections.id`` — so it cannot drift as the schema grows. The only
hand-maintained list is :data:`NO_FK_USER_TABLES`, for the tables whose
``user_id`` has no foreign key at all; ``tests/test_user_export.py`` fails if the
schema ever gains another one.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Tables whose user_id column carries no FOREIGN KEY, so reflection can't find
# them. Verified against the catalog: these plus the ADK-managed
# sessions/user_states are the only ones in the schema.
NO_FK_USER_TABLES: dict[str, str] = {
    "agent_requests": "user_id",
    "assistant_requests": "user_id",
    "studio_deletions": "user_id",
}

# ADK owns these (no Alembic migration covers them) and keys them by a *varchar*
# user_id, so they are queried separately from the reflected set.
ADK_TABLES = ("sessions", "events", "user_states")
ADK_APP_NAME = "postory"

# Never exported. Art.15 covers the subject's personal data, not the credentials
# we hold on their behalf: mailing out a Fernet-encrypted OAuth refresh token (or
# a live password-reset token) would be a fresh exposure, not a disclosure duty.
REDACTED_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        ("users", "password_hash"),
        ("social_connections", "access_token"),
        ("social_connections", "refresh_token"),
        ("social_connections", "platform_auth_meta"),
    }
)
# Belt-and-braces for columns added later with an obviously-credential name.
REDACTED_NAME_FRAGMENTS = ("password", "secret", "access_token", "refresh_token")

_REDACTED_MARKER = "[redacted: credential, not exported]"


def _is_redacted(table: str, column: str) -> bool:
    if (table, column) in REDACTED_COLUMNS:
        return True
    lowered = column.lower()
    return any(fragment in lowered for fragment in REDACTED_NAME_FRAGMENTS)


def discover_tables_referencing(db: Session, target_table: str) -> dict[str, tuple[str, ...]]:
    """Reflect ``{table: (column, ...)}`` for every FK pointing at ``<target_table>.id``.

    Single-column FKs only, which is all this schema has. Every FK column of a
    table is kept: several tables reference ``users`` twice (e.g.
    ``ai_credit_transactions.user_id`` and ``.created_by``), and keeping one of
    them dropped the user's rows reached only through the other.

    Read from pg_catalog, never ``information_schema.constraint_column_usage``:
    that view lists only tables the current role OWNS, so under the
    least-privileged app role (``postory_app``, owns nothing) it returned ``{}``
    and the export silently lost every FK-reached table.
    """
    rows = db.execute(
        text(
            """
            SELECT DISTINCT c.relname, a.attname
            FROM pg_constraint k
            JOIN pg_class c ON c.oid = k.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_class cf ON cf.oid = k.confrelid
            JOIN pg_namespace nf ON nf.oid = cf.relnamespace
            JOIN pg_attribute a
              ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
            JOIN pg_attribute af
              ON af.attrelid = k.confrelid AND af.attnum = k.confkey[1]
            WHERE k.contype = 'f'
              AND cardinality(k.conkey) = 1
              AND n.nspname = 'public'
              AND nf.nspname = 'public'
              AND cf.relname = :target
              AND af.attname = 'id'
            ORDER BY c.relname, a.attname
            """
        ),
        {"target": target_table},
    ).all()
    mapping: dict[str, tuple[str, ...]] = {}
    for table, column in rows:
        mapping[table] = mapping.get(table, ()) + (column,)
    return mapping


def user_table_map(db: Session) -> dict[str, tuple[str, ...]]:
    """Every table holding rows keyed directly to a user, ``{table: (column, ...)}``."""
    mapping = discover_tables_referencing(db, "users")
    for table, column in NO_FK_USER_TABLES.items():
        columns = mapping.get(table, ())
        if column not in columns:
            mapping[table] = columns + (column,)
    return mapping


def _rows(
    db: Session, table: str, columns: tuple[str, ...], values: list[Any]
) -> list[dict[str, Any]]:
    """Rows of ``table`` where ANY of ``columns`` equals ANY of ``values``, each once."""
    params = {f"v{i}": value for i, value in enumerate(values)}
    matches = " OR ".join(
        f'"{column}" = :{name}' for column in columns for name in params
    )
    result = db.execute(text(f'SELECT * FROM "{table}" WHERE {matches}'), params)
    out: list[dict[str, Any]] = []
    for row in result.mappings():
        out.append(
            {
                key: (_REDACTED_MARKER if _is_redacted(table, key) else val)
                for key, val in row.items()
            }
        )
    return out


def _row_key(row: dict[str, Any]) -> Any:
    return row["id"] if "id" in row else tuple(sorted((k, str(v)) for k, v in row.items()))


def _adk_rows(db: Session, user_id: UUID) -> dict[str, list[dict[str, Any]]]:
    """Chat sessions, full transcripts and agent state — the user's own words."""
    out: dict[str, list[dict[str, Any]]] = {}
    exists = db.execute(text("SELECT to_regclass('public.events')")).scalar()
    if not exists:
        return out
    for table in ADK_TABLES:
        result = db.execute(
            text(
                f'SELECT * FROM "{table}" '
                "WHERE app_name = :app_name AND user_id = :user_id"
            ),
            {"app_name": ADK_APP_NAME, "user_id": str(user_id)},
        )
        out[table] = [dict(row) for row in result.mappings()]
    return out


def export_user_data(db: Session, user_id: UUID) -> dict[str, Any]:
    """Collect everything the platform holds about one user.

    Returns a plain dict; the caller serialises it (``json.dumps(..., default=str)``
    handles the UUID/datetime/Decimal values Postgres returns).
    """
    user_row = db.execute(
        text('SELECT * FROM "users" WHERE id = :uid'), {"uid": user_id}
    ).mappings().first()
    if user_row is None:
        raise ValueError(f"No user with id {user_id}")

    tables: dict[str, list[dict[str, Any]]] = {
        "users": [
            {
                key: (_REDACTED_MARKER if _is_redacted("users", key) else val)
                for key, val in user_row.items()
            }
        ]
    }

    mapping = user_table_map(db)
    for table in sorted(mapping):
        if table == "users":
            continue
        tables[table] = _rows(db, table, mapping[table], [user_id])

    # Rows that hang off a connection rather than the user — e.g. per-connection
    # settings — are only reachable through the connection ids.
    connection_ids = [row["id"] for row in tables.get("social_connections", [])]
    if connection_ids:
        connection_tables = discover_tables_referencing(db, "social_connections")
        for table, columns in sorted(connection_tables.items()):
            # A table reached both ways (keyed to the user and to a connection)
            # keeps each row once.
            seen = {_row_key(row) for row in tables.get(table, [])}
            for row in _rows(db, table, columns, connection_ids):
                if _row_key(row) not in seen:
                    seen.add(_row_key(row))
                    tables.setdefault(table, []).append(row)

    return {
        "export_format": "postory-user-export/1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "user_id": str(user_id),
        "notes": [
            "Credentials (password hash, OAuth tokens) are excluded by design.",
        ],
        "tables": {name: rows for name, rows in tables.items() if rows},
        "adk_chat": _adk_rows(db, user_id),
    }
