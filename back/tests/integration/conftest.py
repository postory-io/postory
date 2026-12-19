"""Fixtures for tests that run several real units together.

The `fastapi_app` / `client` / `raw_client` / `rate_limited` / `celery_eager` fixtures live in the
ROOT conftest so the ~100 legacy top-level files keep working, and `fastapi_app` imports
`app.main` lazily inside the fixture body — so `pytest tests/unit` still never pays the 7-second
import. This file exists to stamp everything below it as `integration`, which is what makes
`_db_access_policy` bind (rather than forbid) application-opened sessions.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Everything under tests/integration/ is an integration test by construction."""
    for item in items:
        try:
            path = Path(str(item.fspath))
        except Exception:  # pragma: no cover - defensive
            continue
        if _HERE in path.parents:
            item.add_marker(pytest.mark.integration)
