"""Database fixtures — §0.1 decisions 3 and 4 (per-worker engine, rollback isolation).

`engine` is the application's own engine, already repointed at the throwaway test
database by `tests/conftest.py`; `db_connection` opens the outer transaction that every
test rolls back, and `db` is the session a test drives directly.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.database import engine as app_engine

from tests.fixtures._support import _install_unscoped_dml_guard, _test_session_factory


@pytest.fixture(scope="session")
def engine():
    """The app's own engine — already pointed at the per-worker test DB."""
    yield app_engine
    app_engine.dispose()


# --------------------------------------------------------------------------- #
# 5. Transaction-per-test isolation.
# --------------------------------------------------------------------------- #
@pytest.fixture()
def db_connection(engine):
    """One connection, one outer transaction, always rolled back."""
    connection = engine.connect()
    transaction = connection.begin()
    unscoped = _install_unscoped_dml_guard(connection)
    try:
        yield connection
    finally:
        unscoped()
        transaction.rollback()
        connection.close()


@pytest.fixture()
def db(db_connection) -> Session:
    """The session a test uses directly to arrange state and assert on results."""
    session = _test_session_factory(db_connection)()
    try:
        yield session
    finally:
        session.close()
