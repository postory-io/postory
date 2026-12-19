"""The migration chain, model↔DB parity, and `get_db`'s teardown.

Two things this layer guards, both invisible until a deploy or a support ticket:

* **Migrations.** Two heads on one line have no order between them, and a core migration on
  the cloud line breaks the open edition; the template build proves the whole 164-revision chain still applies to an
  empty DB; and `app/models/__init__.py` forgetting to import a model makes
  `alembic revision --autogenerate` propose `op.drop_table` on a **live** table.
* **`get_db` teardown.** A mid-request Postgres failover makes `session.close()` raise;
  that must be swallowed as a WARNING, never a 500 or a product analytics error, while any
  *other* close error still propagates.

Why I42/I43 shell out to a subprocess: `alembic revision --autogenerate` reads
`Base.metadata` as populated by `alembic/env.py`, which imports ONLY `app.models` — not
a model imported only elsewhere. But merely importing `app.main` (or even
`tests.factories`) registers such a model, polluting the in-process `Base.metadata`
and masking the bug. The only faithful view of "what autogenerate sees" is a clean
interpreter that imports exactly what env.py imports, so the subprocess is the fixture.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

BACK_DIR = Path(__file__).resolve().parents[3]
CLOUD_VERSIONS = BACK_DIR / "cloud" / "alembic" / "versions"

# Tables that live in the running DB but are deliberately NOT in Base.metadata, so
# metadata↔DB parity must exempt them:
#   * alembic_version            — alembic's own bookkeeping table
#   * sessions/events/app_states/user_states/adk_internal_metadata — google-adk owns
#     these (created by DatabaseSessionService, never by Alembic)
#   * _test_schema_fingerprint   — stamped into the template by tests/conftest.py and
#     carried into every clone; a test-harness artifact, not product schema
_UNMANAGED = frozenset(
    {
        "alembic_version",
        "sessions",
        "events",
        "app_states",
        "user_states",
        "adk_internal_metadata",
        "_test_schema_fingerprint",
    }
)

# Runs in a fresh interpreter with exactly alembic/env.py's import surface, then reports
# both the metadata table set and the autogenerate diff against the live test DB.
# compare_metadata is read-only — it inspects, it never emits DDL.
_ENV_VIEW_PROGRAM = r"""
import json
import app.models  # noqa: F401 - exactly what alembic/env.py imports
from app.database import Base
from app.config import settings
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata

KEEP = {"add_table", "remove_table", "add_column", "remove_column"}
tables = sorted(Base.metadata.tables.keys())

engine = create_engine(settings.database_url, poolclass=NullPool)
diff = []
with engine.connect() as conn:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    for entry in compare_metadata(ctx, Base.metadata):
        if not isinstance(entry, tuple):
            continue  # column-level modify ops arrive as lists; not our concern
        op = entry[0]
        if op not in KEEP:
            continue
        if op in ("add_table", "remove_table"):
            diff.append([op, entry[1].name])
        else:  # (op, schema, table_name, Column)
            diff.append([op, "%s.%s" % (entry[2], entry[3].name)])
engine.dispose()
print(json.dumps({"tables": tables, "diff": diff}))
"""


@pytest.fixture(scope="session")
def env_view():
    """`{'tables': [...44...], 'diff': [[op, name], ...]}` as `alembic/env.py` sees it."""
    result = subprocess.run(
        [sys.executable, "-c", _ENV_VIEW_PROGRAM],
        cwd=BACK_DIR,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"env-view subprocess failed:\n{result.stdout}\n{result.stderr}"
    )
    # The JSON is the last stdout line; import-time deprecation notices go to stderr.
    return json.loads(result.stdout.strip().splitlines()[-1])


def _db_tables(db) -> set[str]:
    return set(
        db.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).scalars()
    )


# --------------------------------------------------------------------------- #
# one alembic head a line (the core's, the cloud edition's), no dangling / duplicate revisions
# --------------------------------------------------------------------------- #
def test_each_line_of_migrations_has_a_single_head_and_resolves():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(BACK_DIR / "alembic.ini")))

    heads = script.get_heads()
    lines = ["cloud" if CLOUD_VERSIONS in Path(script.get_revision(h).path).parents else "core" for h in heads]
    assert len(lines) == len(set(lines)), f"two heads on one line: {dict(zip(heads, lines))}"
    for rev in script.walk_revisions():
        down = rev.down_revision if isinstance(rev.down_revision, tuple) else (rev.down_revision,)
        if CLOUD_VERSIONS not in Path(rev.path).parents:
            on_cloud = [d for d in down if d and CLOUD_VERSIONS in Path(script.get_revision(d).path).parents]
            assert not on_cloud, f"{rev.revision} is a core migration on the cloud line ({on_cloud})"

    revisions = list(script.walk_revisions())
    ids = [r.revision for r in revisions]
    assert len(ids) == len(set(ids)), "a revision id appears twice in alembic/versions"

    known = set(ids)
    for rev in revisions:
        downs = rev.down_revision
        if downs is None:
            continue
        for down in (downs,) if isinstance(downs, str) else downs:
            assert down in known, f"{rev.revision} points at unknown down_revision {down!r}"


# --------------------------------------------------------------------------- #
# the chain actually applied to the empty template DB
# --------------------------------------------------------------------------- #
def test_migrations_applied_cleanly_to_the_test_database(db):
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(Config(str(BACK_DIR / "alembic.ini"))).get_heads()

    stamped = db.execute(text("SELECT version_num FROM alembic_version")).scalars().all()

    assert sorted(stamped) == sorted(heads), (
        "alembic_version must hold exactly the heads the two lines build to; "
        f"got {stamped}, heads are {heads}"
    )


# --------------------------------------------------------------------------- #
# metadata ↔ DB parity (two directions)
# --------------------------------------------------------------------------- #
def test_every_metadata_table_exists_in_the_database(env_view, db):
    """A model in `Base.metadata` with no table in the DB means a model shipped without
    a migration — the mirror image of."""
    missing = set(env_view["tables"]) - _db_tables(db)

    assert not missing, f"tables declared in Base.metadata but absent from the DB: {sorted(missing)}"


def test_every_database_table_is_managed_or_explicitly_unmanaged(env_view, db):
    """Every table Postgres actually has must be either in `Base.metadata` (as env.py
    sees it) or on the `_UNMANAGED` allowlist. A stray table here is exactly what makes
    `alembic revision --autogenerate` emit `op.drop_table` against production data."""
    unaccounted = _db_tables(db) - set(env_view["tables"]) - _UNMANAGED

    assert not unaccounted, (
        f"tables in the DB that Base.metadata does not know about: {sorted(unaccounted)}"
    )


# --------------------------------------------------------------------------- #
# autogenerate proposes no table/column add/remove
# --------------------------------------------------------------------------- #
def test_autogenerate_proposes_no_table_or_column_changes(env_view):
    """`alembic revision --autogenerate` against the migrated DB must be empty once
    `_UNMANAGED` is excluded — a non-empty diff is a model change shipped without a
    migration (or, today, a live table missing from `Base.metadata`)."""
    leftover = [
        (op, name) for op, name in env_view["diff"] if name.split(".")[0] not in _UNMANAGED
    ]

    assert leftover == [], f"autogenerate would emit: {leftover}"


# --------------------------------------------------------------------------- #
# get_db yields a working session and completes
# --------------------------------------------------------------------------- #
def test_get_db_yields_a_working_session_and_closes(db):
    from sqlalchemy.orm import Session

    from app.database import get_db

    gen = get_db()
    session = next(gen)

    assert isinstance(session, Session)
    assert session.execute(text("SELECT 1")).scalar() == 1

    # Exhausting the generator runs its `finally` (the close); a clean StopIteration
    # is the proof the teardown completed without raising.
    with pytest.raises(StopIteration):
        next(gen)


# --------------------------------------------------------------------------- #
# a dead-connection close is swallowed as WARNING, never ERROR
# --------------------------------------------------------------------------- #
def test_get_db_swallows_a_dead_connection_close(monkeypatch, caplog):
    """Postgres kills every other backend during a DB restore/failover, so `close()`
    raises "server closed the connection unexpectedly" on a request that already
    finished. That must be a WARNING (so it never pages product analytics) and must not 500."""
    import logging

    from sqlalchemy.exc import SQLAlchemyError

    from app import database as db_mod

    class _DeadCloseSession:
        def close(self):
            raise SQLAlchemyError("server closed the connection unexpectedly")

    monkeypatch.setattr(db_mod, "SessionLocal", lambda: _DeadCloseSession())

    gen = db_mod.get_db()
    next(gen)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(StopIteration):
            next(gen)

    db_records = [r for r in caplog.records if r.name == "app.database"]
    assert db_records, "the swallowed close should have logged something"
    assert all(r.levelno == logging.WARNING for r in db_records)
    assert not any(r.levelno >= logging.ERROR for r in caplog.records), (
        "a dropped connection at teardown must never be reported at ERROR (error-tracking page)"
    )


# --------------------------------------------------------------------------- #
# any other close error propagates (the except clause is deliberately narrow)
# --------------------------------------------------------------------------- #
def test_get_db_propagates_a_non_sqlalchemy_close_error(monkeypatch):
    from app import database as db_mod

    class _BuggyCloseSession:
        def close(self):
            raise RuntimeError("a real bug, not a dropped connection")

    monkeypatch.setattr(db_mod, "SessionLocal", lambda: _BuggyCloseSession())

    gen = db_mod.get_db()
    next(gen)
    with pytest.raises(RuntimeError):
        next(gen)


# --------------------------------------------------------------------------- #
# non-ASCII survives a JSONB round-trip (json_serializer=ensure_ascii=False)
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# OAuth tokens are ciphertext at rest (EncryptedText at the DB boundary)
# --------------------------------------------------------------------------- #
def test_oauth_access_token_is_encrypted_at_rest(db, user):
    from tests.factories import make_x_connection

    conn = make_x_connection(db, user, access_token="ya29.secret-oauth-token")

    # Through the ORM the EncryptedText type decrypts transparently.
    db.expire(conn)
    assert conn.access_token == "ya29.secret-oauth-token"

    # Straight past the ORM, the column holds a Fernet blob — not the plaintext.
    raw = db.execute(
        text("SELECT access_token FROM social_connections WHERE id = :id"),
        {"id": conn.id},
    ).scalar()
    assert raw != "ya29.secret-oauth-token", "the token sits in the DB in plaintext"
    assert raw.startswith("gAAAAA"), f"expected a Fernet token, got {raw[:16]!r}"
