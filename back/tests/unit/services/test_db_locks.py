"""The bound on a guest order's row lock, and the signal when it is hit.

A guest checkout can hold its order row FOR UPDATE across a payment-provider call that
hangs. With Postgres lock_timeout = 0, every later /checkout and /email on that
order would wait behind it until nginx returned 504 — and nothing would log an
error.
"""

from __future__ import annotations

import logging
import threading

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from app.services.db_locks import (
    LOCK_WAIT_MS,
    ORDER_BUSY,
    bounded_row_lock,
    lock_order_row,
)


class _Orig:
    """Stand-in for psycopg2's error object, which carries the SQLSTATE."""

    def __init__(self, pgcode: str) -> None:
        self.pgcode = pgcode


class _Db:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict]] = []
        self.rolled_back = False

    def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params or {}))

    def rollback(self):
        self.rolled_back = True


def _lock_timeout_error() -> OperationalError:
    # 55P03 = lock_not_available, what Postgres raises when lock_timeout expires.
    return OperationalError("SELECT ... FOR UPDATE", {}, _Orig("55P03"))


def test_the_wait_is_capped_before_the_lock_is_taken():
    """The cap has to be set on the transaction, not merely intended."""
    db = _Db()
    with bounded_row_lock(db, endpoint="guest_order.checkout", order_token="tok"):
        pass
    assert len(db.executed) == 1
    sql, params = db.executed[0]
    assert "set_config" in sql and "lock_timeout" in sql
    # Transaction-local (the third set_config arg), so a pooled connection is
    # never handed on with the setting still applied.
    assert "true" in sql.lower()
    assert params == {"ms": f"{LOCK_WAIT_MS}ms"}


def test_a_contended_row_becomes_a_retryable_503_not_a_hang():
    db = _Db()
    with pytest.raises(HTTPException) as excinfo:
        with bounded_row_lock(db, endpoint="guest_order.checkout", order_token="tok"):
            raise _lock_timeout_error()
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == ORDER_BUSY
    assert db.rolled_back


def test_hitting_the_bound_is_logged_at_error_so_it_reaches_error_tracking(caplog):
    """The whole point: a lock wait is not an exception, so without this line
    the incident is invisible to product analytics and to every app-level tier."""
    db = _Db()
    with caplog.at_level(logging.ERROR, logger="app.services.db_locks"):
        with pytest.raises(HTTPException):
            with bounded_row_lock(db, endpoint="guest_order.checkout", order_token="tok"):
                raise _lock_timeout_error()
    records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(records) == 1
    assert getattr(records[0], "failure_kind", None) == "order_row_lock_timeout"
    assert getattr(records[0], "endpoint", None) == "guest_order.checkout"


def test_any_other_database_error_is_left_alone():
    """Narrowness is the safety property: only lock_not_available is converted,
    so a real database failure still surfaces as itself."""
    db = _Db()
    boom = OperationalError("SELECT 1", {}, _Orig("08006"))  # connection failure
    with pytest.raises(OperationalError) as excinfo:
        with bounded_row_lock(db, endpoint="guest_order.checkout", order_token="tok"):
            raise boom
    assert excinfo.value is boom
    assert not db.rolled_back


class _Model:
    access_token = "access_token-column"


class _Query:
    """Records the thread each step runs on; ``one_or_none`` may raise."""

    def __init__(self, db: "_QueryDb") -> None:
        self.db = db

    def options(self, *opts):
        self.db.options = opts
        return self

    def filter(self, *_):
        return self

    def with_for_update(self):
        self.db.locked = True
        return self

    def one_or_none(self):
        self.db.query_thread = threading.get_ident()
        if self.db.raises is not None:
            raise self.db.raises
        return "the-order"


class _QueryDb(_Db):
    def __init__(self, raises: Exception | None = None) -> None:
        super().__init__()
        self.raises = raises
        self.query_thread: int | None = None
        self.locked = False
        self.options: tuple = ()

    def query(self, _model):
        return _Query(self)


async def test_the_row_lock_wait_never_runs_on_the_event_loop_thread():
    """A FOR UPDATE waiting ON the loop while the holder needs that loop to
    start its outside call's thread is a deadlock that freezes the worker. The wait must happen in a worker thread."""
    db = _QueryDb()
    order = await lock_order_row(
        db, _Model, "tok", endpoint="guest_order.trust", options=("undefer",)
    )
    assert order == "the-order"
    assert db.locked and db.options == ("undefer",)
    assert db.query_thread is not None
    assert db.query_thread != threading.get_ident()
    # Still under the bound, set in the same (worker-side) transaction.
    assert "lock_timeout" in db.executed[0][0]


async def test_the_off_loop_lock_still_turns_a_timeout_into_a_503():
    db = _QueryDb(raises=_lock_timeout_error())
    with pytest.raises(HTTPException) as excinfo:
        await lock_order_row(db, _Model, "tok", endpoint="guest_order.checkout")
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == ORDER_BUSY
    assert db.rolled_back
