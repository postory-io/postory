"""Unit-test scope.

A unit test does no I/O of any kind: no database, no network, no Redis, no clock. The root
conftest's `_db_access_policy` already makes `SessionLocal()` raise for any test that does not
request `db`; this file adds the marker so `-m unit` selects the fast tier, and it must never
grow a fixture that opens a connection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        try:
            path = Path(str(item.fspath))
        except Exception:  # pragma: no cover - defensive
            continue
        if _HERE in path.parents:
            item.add_marker(pytest.mark.unit)



@pytest.fixture(autouse=True)
def _no_paused_channels(no_paused_channels):
    """Most unit tests connect several channels on a free user without paying for
    them: here none is paused unless a test says which (``tests/conftest.py``)."""
