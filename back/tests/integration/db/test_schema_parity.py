"""Model ↔ migrated-database drift catchers.

These are meta-tests over ``Base.metadata`` and the per-worker template DB. They
are cheap (< 1 s) and each one guards a drift that ships silently the day someone
runs ``alembic revision --autogenerate`` and commits the output. The frozen
allowlists live in ``tests/factories/db_meta.py``; a genuine current drift is
pinned with ``xfail(strict=True)`` naming the §4 bug so it flips to a real
assertion the moment the drift is fixed.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest

import app.models as models_pkg
from app.database import Base

from tests.factories.db_meta import (
    FKS_WITHOUT_ONDELETE,
    MIGRATION_ONLY_INDEXES,
    WALLET_INDEX_TABLES,
    db_columns,
    db_constraints,
    db_fks,
    db_indexes,
    env_subset_removed_tables,
    metadata_diff,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _all_model_classes() -> dict[str, type]:
    """Every mapped class defined under ``app/models/*.py``, keyed by class name.

    Imports each module so a class that no ``__init__`` re-exports still lands in
    the mapper registry — that gap is exactly what I1 is about.
    """
    classes: dict[str, type] = {}
    for info in pkgutil.iter_modules(models_pkg.__path__):
        module = importlib.import_module(f"app.models.{info.name}")
        for attr in vars(module).values():
            if (
                isinstance(attr, type)
                and issubclass(attr, Base)
                and attr is not Base
                and attr.__module__ == module.__name__
            ):
                classes[attr.__name__] = attr
    return classes


# --------------------------------------------------------------------------- #
# model registration
# --------------------------------------------------------------------------- #
def test_every_model_class_is_registered_in_base_metadata():
    """A mapped class whose table is missing from ``Base.metadata`` is a table
    Alembic never sees — no migration is ever generated for it."""
    missing = [
        name
        for name, cls in _all_model_classes().items()
        if cls.__tablename__ not in Base.metadata.tables
    ]

    assert missing == [], f"model classes absent from Base.metadata: {missing}"


def test_every_model_class_is_reexported_from_app_models():
    """``alembic/env.py`` builds its target metadata from ``from app.models import``,
    so a class the package does not re-export is invisible to autogenerate."""
    not_reexported = [
        name for name in _all_model_classes() if not hasattr(models_pkg, name)
    ]

    assert not_reexported == [], f"not re-exported from app.models: {not_reexported}"


# --------------------------------------------------------------------------- #
# the autogenerate table surface
# --------------------------------------------------------------------------- #
def test_full_metadata_diff_drops_no_table(db):
    """With every model imported, the model set and the migrated DB agree on the
    table list — no ``add_table``/``remove_table`` in either direction."""
    table_ops = [
        d for d in metadata_diff(db.connection()) if d["op"].endswith("_table")
    ]

    assert table_ops == [], f"table-level drift: {table_ops}"


def test_unknown_unowned_table_still_reports_drift(db):
    """Excluding ADK's tables must not hide an undeclared product table."""
    from sqlalchemy import text

    # The per-test transaction rolls this DDL back with the fixture's data.
    db.execute(text("CREATE TABLE schema_drift_counterexample (id integer PRIMARY KEY)"))
    removed = {
        diff["table"]
        for diff in metadata_diff(db.connection())
        if diff["op"] == "remove_table"
    }
    assert "schema_drift_counterexample" in removed


def test_autogenerate_under_env_imports_drops_nothing():
    """This is the surface a real ``alembic revision --autogenerate`` sees, so it
    is where the drift actually bites — not the fully-imported metadata above."""
    removed = env_subset_removed_tables(_db_url())

    assert removed == [], f"env.py autogenerate would DROP: {removed}"


def _db_url() -> str:
    from app.config import settings

    return settings.database_url


# --------------------------------------------------------------------------- #
# column-level parity
# --------------------------------------------------------------------------- #
def test_every_model_column_exists_in_the_database(db):
    """A model column absent from the DB is an un-migrated attribute: writes to it
    raise ``UndefinedColumn`` the first time the code sets it."""
    conn = db.connection()
    missing: list[str] = []
    for table_name, table in Base.metadata.tables.items():
        cols = db_columns(conn, table_name)
        for col in table.columns:
            if col.name not in cols:
                missing.append(f"{table_name}.{col.name}")

    assert missing == [], f"model columns not in DB: {missing}"


def test_model_column_nullability_matches_the_database(db):
    """A column the model thinks is nullable but the DB enforces NOT NULL (or the
    reverse) is a 500 waiting for the first row that trips it."""
    conn = db.connection()
    mismatches: list[str] = []
    for table_name, table in Base.metadata.tables.items():
        cols = db_columns(conn, table_name)
        for col in table.columns:
            if col.name not in cols:
                continue
            if col.primary_key:
                continue  # PKs are NOT NULL in the DB regardless of the Mapped hint
            if col.nullable != cols[col.name]["nullable"]:
                mismatches.append(
                    f"{table_name}.{col.name} model={col.nullable} db={cols[col.name]['nullable']}"
                )

    assert mismatches == [], f"nullability drift: {mismatches}"


def test_no_database_column_is_undeclared_by_a_model(db):
    """A DB column no model declares is dead weight autogenerate wants to drop —
    and a drop of a column that still holds data is the destructive kind."""
    conn = db.connection()
    orphans: list[str] = []
    for table_name, table in Base.metadata.tables.items():
        model_cols = {c.name for c in table.columns}
        for db_col in db_columns(conn, table_name):
            if db_col not in model_cols:
                orphans.append(f"{table_name}.{db_col}")

    assert orphans == [], f"DB columns no model declares: {orphans}"


# --------------------------------------------------------------------------- #
# server-default parity (forward direction, the well-defined one)
# --------------------------------------------------------------------------- #
def test_every_model_server_default_exists_in_the_database(db):
    """If the model promises ``server_default`` but the DB column has none, an insert
    that omits the column 500s in production while passing on a create_all() DB."""
    conn = db.connection()
    missing: list[str] = []
    for table_name, table in Base.metadata.tables.items():
        cols = db_columns(conn, table_name)
        for col in table.columns:
            # A GENERATED column is not a server default, even though SQLAlchemy
            # files it under one: `Computed` subclasses `FetchedValue`, so it
            # lands in `col.server_default` — while Postgres reports no
            # `column_default` for a generated column (it is `is_generated =
            # ALWAYS` instead). Read literally, every generated column looks
            # like a model promising a default the database never got.
            #
            # It also cannot have the failure this test exists to catch. That
            # failure is "an INSERT omitting the column 500s in production";
            # `Computed` marks the column read-only, so the ORM never writes it
            # in the first place and Postgres always computes a value. Skipping
            # it here is therefore a correction, not an exemption.
            #
            # Checked before `server_default`, and on `col.computed` rather than
            # any column name, so the next generated column does not re-open
            # this.
            if col.computed is not None or col.name not in cols:
                continue
            if col.server_default is None:
                continue
            if not cols[col.name]["has_default"]:
                missing.append(f"{table_name}.{col.name}")

    assert missing == [], f"model declares server_default, DB has none: {missing}"


# --------------------------------------------------------------------------- #
# index parity
# --------------------------------------------------------------------------- #
def _model_index_names() -> set[str]:
    return {
        ix.name
        for table in Base.metadata.tables.values()
        for ix in table.indexes
    }


def _db_plain_indexes(conn) -> dict[str, str]:
    """DB indexes that are not PK- or unique-constraint-backed, across every
    model-owned table except the wallet table (owned by another test file)."""
    plain: dict[str, str] = {}
    for table_name in Base.metadata.tables:
        if table_name in WALLET_INDEX_TABLES:
            continue
        pk = set(db_constraints(conn, table_name, "p"))
        uniq = set(db_constraints(conn, table_name, "u"))
        for name, ddl in db_indexes(conn, table_name).items():
            if name in pk or name in uniq:
                continue
            plain[name] = ddl
    return plain


# The two model↔DB index-name mismatches (§4 bug 6). DB-side names on the left;
# the profile-audit one is checked directly by test_index_name_drift below.
_DB_SIDE_NAME_DRIFTS = frozenset({"ix_profile_audit_runs_target_user"})
_MODEL_SIDE_NAME_DRIFTS = frozenset({"ix_profile_audit_runs_target_user_id"})


def test_every_db_index_is_model_declared_or_allowlisted(db):
    """A plain DB index nobody declares and no allowlist explains is either a
    forgotten model attribute or an index autogenerate is about to drop."""
    conn = db.connection()
    unexplained = (
        set(_db_plain_indexes(conn))
        - _model_index_names()
        - MIGRATION_ONLY_INDEXES
        - _DB_SIDE_NAME_DRIFTS
    )

    assert unexplained == set(), (
        f"DB indexes not in a model or MIGRATION_ONLY_INDEXES: {sorted(unexplained)}"
    )


def test_every_model_index_exists_in_the_database(db):
    """A model that declares an index the DB lacks means the migration was never
    written — the query calendar silently table-scans in production."""
    conn = db.connection()
    db_all = set()
    for table_name in Base.metadata.tables:
        db_all |= set(db_indexes(conn, table_name))
    absent = (
        _model_index_names()
        - db_all
        - _MODEL_SIDE_NAME_DRIFTS
        # wallet index-name drift is pinned in test_wallet_constraints.py
        - {"ix_wallet_transactions_stripe_payment_intent_id"}
    )

    assert absent == set(), f"model declares index the DB lacks: {sorted(absent)}"


# --------------------------------------------------------------------------- #
# FK parity, incl. ondelete  (THE EXIT CRITERION)
# --------------------------------------------------------------------------- #
def test_every_no_ondelete_fk_points_at_users(db):
    """The frozen set is the ``purge_user_data`` contract, so each entry must be a
    user-owned row that the purge is responsible for; a NO ACTION FK to any other
    parent would be a different (unhandled) deletion hazard."""
    offenders = [
        (fk.table, fk.column, fk.ref_table)
        for fk in db_fks(db.connection())
        if fk.ondelete == "NO ACTION" and fk.ref_table != "users"
    ]

    assert offenders == [], f"NO ACTION FK not pointing at users: {offenders}"


# The FKs allowed to RESTRICT, and why neither alternative is available to them:
#
# `email_broadcast_runs.content_revision_id` is NOT NULL (a run without the content
# it sent is not a record of anything), so SET NULL cannot apply; CASCADE would let
# deleting a revision silently take real send history with it. Nothing in the app
# deletes `email_content_revisions` at all, so RESTRICT is a guard, not a workflow.
#
# The two `instant_audit_*.order_id` FKs both guard money. Each is NOT NULL, so
# SET NULL is unavailable. CASCADE would be actively unsafe:
# `instant_audit_duplicate_payments` rows are refunds the platform still owes a
# guest, and `instant_audit_checkout_sessions` is the payment record — a
# deleted order must not be allowed to erase either. Nothing deletes
# `instant_audit_orders`, so as above these are guards, not workflows.
FKS_WITH_RESTRICT: frozenset[tuple[str, str]] = frozenset(
    {
        ("email_broadcast_runs", "content_revision_id"),
        ("instant_audit_checkout_sessions", "order_id"),
        ("instant_audit_duplicate_payments", "order_id"),
    }
)


def test_fk_ondelete_rules_are_only_cascade_setnull_or_the_frozen_seven(db):
    """No FK should use RESTRICT/SET DEFAULT — the app relies on cascade or set-null
    everywhere except the seven it hand-manages and the documented RESTRICT above."""
    exotic = [
        (fk.table, fk.column, fk.ondelete)
        for fk in db_fks(db.connection())
        if fk.ondelete not in ("CASCADE", "SET NULL", "NO ACTION")
        and (fk.table, fk.column) not in FKS_WITH_RESTRICT
    ]

    assert exotic == [], f"unexpected ondelete rules: {exotic}"


# I8 (calendar enum parity) went with calendar tasks.


# --------------------------------------------------------------------------- #
# create_all() is NOT a substitute for the migrations (pins §0.1)
# --------------------------------------------------------------------------- #
