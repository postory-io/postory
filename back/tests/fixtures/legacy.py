"""Legacy compatibility fixtures — the names the pre-existing top-level test files
ask for, plus the TestClient wiring they share.
"""

from __future__ import annotations

import pytest

from tests.factories import make_user


# --- legacy compatibility --------------------------------------------------- #
# The 100+ pre-existing top-level test files ask for these names. They now resolve to
# the isolated machinery above, so those files became safe without being rewritten.
# New tests use `user` / `admin` / `as_user` / `as_admin` instead.
@pytest.fixture()
def test_user(db):
    # email_prefs=False reproduces the old fixture exactly: several legacy files build
    # their own EmailNotificationPreferences row for this user and would hit the unique
    # index. New tests should use `user`, which mirrors production and has the row.
    # Deliberately NO credit balance. Publishing and scheduling cost credits on
    # Free, so files that exercise those add their own — see
    # `tests/test_scheduled_posts.py`. Funding it here instead looked tidier and
    # was wrong: an eligibility check that asks whether the user can AFFORD a
    # paid step would be silently retargeted in unrelated tests.
    return make_user(db, name="Test User", email_prefs=False)


@pytest.fixture()
def admin_user(db):
    return make_user(db, name="Admin User", is_admin=True, email_prefs=False)


@pytest.fixture()
def user_token(test_user):
    from app.utils.security import create_access_token

    return create_access_token(str(test_user.id))


@pytest.fixture()
def admin_token(admin_user):
    from app.utils.security import create_access_token

    return create_access_token(str(admin_user.id), is_admin=True)


@pytest.fixture(scope="session")
def fastapi_app():
    """Imported lazily: `pytest tests/unit` must never pay `import app.main`.

    That import was 17.5 s and 4,679 modules until the eager `app.services` /
    `app.agents` / `app.agents.tools` facades were made lazy and litellm was pushed
    to its call sites; it is ~7 s and ~2,865 modules now. Still worth avoiding —
    under `-n auto` all twelve workers pay it at once.
    """
    from app.main import app

    from tests.support.heap import keep_out_of_gc

    keep_out_of_gc()
    return app


@pytest.fixture()
def client(fastapi_app, db):
    """TestClient WITHOUT the lifespan context manager — deliberately.

    `with TestClient(app)` runs app.main.lifespan, which fires the Telegram
    get_me + setWebhook calls against the live dev bot. None of that belongs in a
    test. (The token-refresh and media-cleanup loops used to live there too; they
    are Celery Beat tasks now.)
    """
    from starlette.testclient import TestClient

    from app.database import get_db

    def _override_get_db():
        yield db

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    try:
        yield TestClient(fastapi_app, raise_server_exceptions=False)
    finally:
        fastapi_app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def raw_client(fastapi_app, db):
    """TestClient with NO dependency overrides — the enumerative security sweeps must
    exercise the real dependency chain, including `get_current_user`."""
    from starlette.testclient import TestClient

    return TestClient(fastapi_app, raise_server_exceptions=False)
