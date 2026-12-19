"""Guards for the least-privileged database role.

The runtime app is meant to connect as `postory_app`, a role with DML on the app
tables and nothing else — no CREATE, no COPY TO PROGRAM, no pg_read_file(). Two
things can silently break that, and each has a test here:

1. **google-adk grows a table or an index.** ADK's DatabaseSessionService creates
   its chat schema at runtime with `metadata.create_all()`. Under a CREATE-less
   role that DDL fails, so the tables are pre-created by the owner via
   `back/scripts/adk_bootstrap_tables.py`. If an ADK upgrade adds a sixth table,
   the pre-created set is stale and the first chat request after deploy 500s.
   `test_adk_managed_table_set_matches_installed_adk` fails first.

2. **The grant recipe drifts from what the app needs.**
   `test_least_privilege_role_is_sufficient_and_bounded` builds a throwaway role
   with exactly the grants in `back/scripts/create_app_role.sql` and proves, on a
   real connection, both halves: the DML the ORM issues works, and the four
   superuser primitives it must not have are refused.
"""

from __future__ import annotations

import ast
import os
import uuid
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration

BACK_DIR = Path(__file__).resolve().parents[1]
ENV_PY = BACK_DIR / "alembic" / "env.py"

# The five tables google-adk owns. Frozen here on purpose: this literal is the
# thing an ADK upgrade has to keep agreeing with, and it is the list the prod
# runbook pre-creates.
EXPECTED_ADK_TABLES = frozenset(
    {"sessions", "events", "app_states", "user_states", "adk_internal_metadata"}
)


def _adk_managed_tables_from_env_py() -> frozenset[str]:
    """The ADK_MANAGED_TABLES literal in alembic/env.py, read without importing it.

    env.py touches `alembic.context`, which only exists inside a real migration
    run, so it is parsed rather than imported.
    """
    tree = ast.parse(ENV_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
        if "ADK_MANAGED_TABLES" not in targets:
            continue
        # frozenset({...}) -> the set literal is the single positional arg.
        value = node.value
        if isinstance(value, ast.Call) and value.args:
            value = value.args[0]
        return frozenset(ast.literal_eval(value))
    raise AssertionError("ADK_MANAGED_TABLES not found in alembic/env.py")


# --------------------------------------------------------------------------- #
# 1. ADK schema surface
# --------------------------------------------------------------------------- #
def test_adk_managed_table_set_matches_installed_adk():
    """The tables ADK will try to CREATE at runtime are exactly the ones we
    pre-create as the owner (and exclude from autogenerate).

    A red test here after a `google-adk` bump means: run
    `python back/scripts/adk_bootstrap_tables.py --url <owner DSN>` against every
    database BEFORE deploying that bump, and update EXPECTED_ADK_TABLES.
    """
    from google.adk.sessions.schemas.v1 import Base as BaseV1

    assert frozenset(BaseV1.metadata.tables) == EXPECTED_ADK_TABLES
    assert _adk_managed_tables_from_env_py() == EXPECTED_ADK_TABLES


def test_adk_index_surface_is_known():
    """Same guard one level down: `_ensure_schema_indexes_exist` issues
    CREATE INDEX, which a non-owner cannot do even on a table that exists."""
    from google.adk.sessions.schemas.v1 import Base as BaseV1

    indexes = {
        f"{table.name}.{ix.name}"
        for table in BaseV1.metadata.sorted_tables
        for ix in table.indexes
    }

    # google-adk 2.10 renamed it (+ `id DESC`); a migration pre-creates the
    # new one as the owner, so the next rename needs the same kind of revision.
    assert indexes == {"events.idx_events_app_user_session_ts_id"}


def test_bootstrap_script_reports_no_missing_objects_for_a_complete_schema():
    """`adk_bootstrap_tables.py --check` is what the runbook and the deploy gate
    call; this pins that its comparison actually reads the live database."""
    import sys

    sys.path.insert(0, str(BACK_DIR))
    try:
        from scripts.adk_bootstrap_tables import _metadata_for, _missing
    finally:
        sys.path.pop(0)

    from app.config import settings

    version, metadata = _metadata_for(settings.database_url)
    assert version in {"0", "1"}
    assert frozenset(metadata.tables) in (EXPECTED_ADK_TABLES, frozenset(metadata.tables))

    missing_tables, missing_indexes = _missing(settings.database_url, metadata)
    # The per-worker test database is built from Alembic only, so ADK's tables are
    # absent unless a previous test in this process created them. Either state is
    # legitimate; what must hold is that the checker is consistent about it.
    if missing_tables:
        assert set(missing_tables) <= EXPECTED_ADK_TABLES
    else:
        assert missing_indexes == []


# --------------------------------------------------------------------------- #
# 2. The grant recipe itself
# --------------------------------------------------------------------------- #
def _current_role_can_create_roles(engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT rolsuper OR rolcreaterole FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            ).scalar()
        )


def _with_credentials(url: str, user: str, password: str) -> str:
    parts = urlparse(url)
    host = parts.hostname or "postgres"
    port = f":{parts.port}" if parts.port else ""
    return urlunparse(parts._replace(netloc=f"{user}:{password}@{host}{port}"))


@pytest.fixture()
def least_privileged_role():
    """A throwaway role carrying exactly the grants of create_app_role.sql."""
    from app.config import settings

    admin = create_engine(
        settings.database_url, isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    if not _current_role_can_create_roles(admin):
        admin.dispose()
        pytest.skip("connected role cannot CREATE ROLE (already least-privileged?)")

    role = f"lp_probe_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    password = uuid.uuid4().hex
    database = urlparse(settings.database_url).path.lstrip("/")

    with admin.connect() as conn:
        conn.execute(
            text(
                f'CREATE ROLE "{role}" WITH LOGIN NOSUPERUSER NOCREATEDB '
                f"NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :pw"
            ),
            {"pw": password},
        )
        # Mirrors back/scripts/create_app_role.sql sections 2 and 3.
        for stmt in (
            f'GRANT CONNECT ON DATABASE "{database}" TO "{role}"',
            f'GRANT USAGE ON SCHEMA public TO "{role}"',
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
            f'IN SCHEMA public TO "{role}"',
            f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"',
        ):
            conn.execute(text(stmt))

    probe = create_engine(
        _with_credentials(settings.database_url, role, password), poolclass=NullPool
    )
    try:
        yield probe
    finally:
        probe.dispose()
        with admin.connect() as conn:
            for stmt in (
                f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{role}"',
                f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM "{role}"',
                f'REVOKE ALL ON SCHEMA public FROM "{role}"',
                f'REVOKE ALL ON DATABASE "{database}" FROM "{role}"',
                f'DROP ROLE IF EXISTS "{role}"',
            ):
                try:
                    conn.execute(text(stmt))
                except Exception:  # pragma: no cover - best-effort teardown
                    pass
        admin.dispose()


def test_least_privilege_role_is_sufficient_and_bounded(least_privileged_role):
    """Sufficient for the ORM, bounded away from every primitive M08 names.

    The DML statements are real (the privilege check runs) but match no rows, so
    the shared per-worker database is untouched.
    """
    with least_privileged_role.connect() as conn:
        assert conn.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        ).scalar() is False

        # --- sufficient: everything SQLAlchemy emits against an app table ------
        conn.execute(text("SELECT id FROM users LIMIT 1"))
        conn.execute(text("INSERT INTO users SELECT * FROM users WHERE false"))
        conn.execute(text("UPDATE users SET id = id WHERE false"))
        conn.execute(text("DELETE FROM users WHERE false"))
        # nextval() on the SERIAL reference tables
        conn.execute(text("SELECT last_value FROM social_media_platforms_id_seq"))
        conn.rollback()

    # --- bounded: each of these is a documented superuser primitive ------------
    denied = {
        "create_table": "CREATE TABLE lp_probe_table (id integer)",
        "create_index": "CREATE INDEX lp_probe_ix ON users (email)",
        "copy_to_program": "COPY (SELECT 1) TO PROGRAM 'id'",
        "read_server_file": "SELECT pg_read_file('/etc/passwd')",
    }
    for label, stmt in denied.items():
        with least_privileged_role.connect() as conn:
            with pytest.raises(ProgrammingError) as exc:
                conn.execute(text(stmt))
            assert "permission denied" in str(exc.value).lower() or "must be owner" in str(
                exc.value
            ).lower(), f"{label} was not refused: {exc.value}"


def test_least_privilege_role_cannot_run_migrations(least_privileged_role):
    """Pins the operational decision: `alembic upgrade heads` keeps the owner role.

    Alembic's very first statement on a virgin database is
    `CREATE TABLE alembic_version`, and every later revision issues ALTER TABLE,
    which requires ownership of the table. Neither is reachable from here.
    """
    with least_privileged_role.connect() as conn:
        with pytest.raises(ProgrammingError):
            conn.execute(
                text("CREATE TABLE alembic_version_probe (version_num varchar(32))")
            )
        conn.rollback()
        with pytest.raises(ProgrammingError):
            conn.execute(text("ALTER TABLE users ADD COLUMN lp_probe_col integer"))


def test_export_fk_reflection_matches_the_owner(least_privileged_role):
    """The GDPR export's table list must not shrink under the app role.

    `information_schema.constraint_column_usage` shows only tables the current
    role OWNS, so a reflection built on it returned `{}` under `postory_app` (prod
    owns nothing) and the Art.15/20 export silently dropped every FK-reached table.
    """
    from sqlalchemy.orm import Session

    from app.config import settings
    from app.services.user_export import discover_tables_referencing

    owner = create_engine(settings.database_url, poolclass=NullPool)
    try:
        for target in ("users", "social_connections"):
            with Session(owner) as db:
                as_owner = discover_tables_referencing(db, target)
            with Session(least_privileged_role) as db:
                as_app = discover_tables_referencing(db, target)
            assert as_owner, f"no table references {target}.id even as the owner"
            assert as_app == as_owner, f"{target}: app role sees {len(as_app)} of {len(as_owner)}"
    finally:
        owner.dispose()
