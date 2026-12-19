"""Plumbing shared by more than one fixture module (§0.1 isolation, §92.10 unscoped DML).

`_test_session_factory` is needed both by the `db` fixture and by the `_db_access_policy`
guard; `_install_unscoped_dml_guard` is installed on the per-test connection. They live
here so `tests/fixtures/db.py` and `tests/fixtures/guards.py` do not have to import each
other.
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import sessionmaker


def _install_unscoped_dml_guard(connection):
    """Fail any DELETE/UPDATE emitted without a WHERE clause.

    Isolation already stops such a statement from reaching the dev database, but an
    unscoped DML in a test is still a bug: it deletes rows the test did not create,
    which is how `assert dispatched == 1` came to pass for the wrong reason.
    """
    offenders: list[str] = []

    def _after_execute(conn, clauseelement, multiparams, params, execution_options, result):
        from sqlalchemy.sql import Delete, Update

        if not isinstance(clauseelement, (Delete, Update)):
            return
        if clauseelement.whereclause is not None:
            return
        offenders.append(str(clauseelement).replace("\n", " ")[:200])

    event.listen(connection, "after_execute", _after_execute)

    def _teardown():
        event.remove(connection, "after_execute", _after_execute)
        if offenders:
            raise AssertionError(
                "Unscoped DML emitted by this test — every DELETE/UPDATE needs a WHERE:\n  "
                + "\n  ".join(offenders)
            )

    return _teardown


def _test_session_factory(connection):
    """Sessions that live inside the test's outer transaction.

    join_transaction_mode="create_savepoint" (SQLAlchemy 2.0) is the whole trick:
    application `db.commit()` releases a SAVEPOINT instead of committing the outer
    transaction, so route/task code runs completely unmodified and still leaves
    nothing behind.
    """
    return sessionmaker(
        bind=connection,
        autoflush=False,            # matches app.database.SessionLocal
        join_transaction_mode="create_savepoint",
    )
