"""Every autouse guard in the suite — §0.1 (test-database assertion, session-access
policy) and §0.5 (boundary fakes that must never be optional).

These are the rails the whole suite runs on: refuse to run against anything but a
`postory_test*` database, bind or forbid application-opened sessions per test, turn an
unrouted httpx request into a loud failure, swallow analytics and keep the slowapi
limiter off. `_fast_password_hashing` rides along as the other unconditional
session-scoped setup step.

They all live in ONE module on purpose. pytest registers a module's fixtures in
`dir()` order, so keeping them together is what preserves the exact autouse
setup/teardown chain they had when this was a single conftest.

`tests.conftest` is imported for the two objects that must be created in the conftest
module body itself (the database-name prefix and the `SessionLocal` proxy). pytest has
already executed and cached that module by the time this plugin is imported, so the
import resolves to the one live instance — it never re-runs the bootstrap.
"""

from __future__ import annotations

import importlib.util
from urllib.parse import urlparse

import pytest

from app.config import settings

from tests.conftest import _PREFIX, _SESSION_PROXY
from tests.fixtures._support import _test_session_factory


# --------------------------------------------------------------------------- #
# 4. Safety net + global speed fixes.
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session", autouse=True)
def _assert_test_database():
    """Refuse to run if anything repointed us at a non-test database."""
    name = urlparse(settings.database_url).path.lstrip("/")
    assert name.startswith(_PREFIX), (
        f"REFUSING TO RUN: database is {name!r}, expected a {_PREFIX}* database. "
        "Something imported app.config before tests/conftest.py rewrote the env."
    )
    yield


@pytest.fixture(scope="session", autouse=True)
def _fast_password_hashing():
    """bcrypt rounds 12 -> 4. ~250 ms -> ~5 ms per hash; the suite creates thousands."""
    from app.utils import security

    original = security.BCRYPT_ROUNDS
    security.BCRYPT_ROUNDS = 4
    yield
    security.BCRYPT_ROUNDS = original


@pytest.fixture(scope="session", autouse=True)
def _loop_safe_adk_service():
    """Force the real ADK singleton to build a NullPool async engine, suite-wide.

    ``adk_session.get_session_service`` memoises a *pooled* asyncpg engine.
    ``TestClient`` runs each request in a fresh event loop, so a pooled connection
    opened in one request's loop and reused from another raises "attached to a
    different loop", and disposing that pool from an already-closed loop surfaces as an
    unraisable exception at GC time — which ``pytest.ini`` turns into a failure in
    whatever test is running when the GC fires. The poison is created the moment any
    test drives an ADK route through the real singleton (e.g. the tenant-isolation
    admin tests) and then lands non-deterministically on a later ADK test.

    Wrapping the *constructor* (not ``get_session_service`` itself) keeps the real
    URL-rewrite / memoise / reset behaviour — the contract ``test_adk_session`` pins —
    while making every engine it builds loop-safe: NullPool opens and closes its
    connection inside whichever loop asked for it. ``_session_service`` is cleared so a
    pooled instance built before this fixture ran is discarded and rebuilt NullPool.
    Per-test patches of ``DatabaseSessionService`` (the ``recorded_services`` fixture)
    still win for their own duration.
    """
    from sqlalchemy.pool import NullPool

    from app.services import adk_session

    real_cls = adk_session.DatabaseSessionService

    def _nullpool_service(url, **kwargs):
        kwargs.setdefault("poolclass", NullPool)
        return real_cls(url, **kwargs)

    mp = pytest.MonkeyPatch()
    mp.setattr(adk_session, "DatabaseSessionService", _nullpool_service)
    mp.setattr(adk_session, "_session_service", None)
    try:
        yield
    finally:
        mp.undo()


# --------------------------------------------------------------------------- #
# 5. Transaction-per-test isolation — who is allowed to open a session.
#    The `_SessionLocalProxy` itself is installed at import time in tests/conftest.py;
#    the connection and session fixtures are in tests/fixtures/db.py.
# --------------------------------------------------------------------------- #
def _forbid_session(*_args, **_kwargs):
    raise RuntimeError(
        "This test opened a database session but did not request the `db` fixture. "
        "Add `db` (or @pytest.mark.db) if it genuinely needs the DB, otherwise fake "
        "the collaborator."
    )


@pytest.fixture(autouse=True)
def _db_access_policy(request):
    """Bind — or forbid — application-opened sessions.

    * A test that asks for `db` / `db_connection` (or carries @pytest.mark.db) gets
      every `SessionLocal` in the process pointed at its transaction, so Celery tasks,
      services and background helpers that open their own session join the same
      rollback.
    * Every other test gets a `SessionLocal` that raises. Unit tests must not touch the
      database; this makes the rule mechanical instead of aspirational.
    """
    wants_db = (
        "db" in request.fixturenames
        or "db_connection" in request.fixturenames
        or request.node.get_closest_marker("db") is not None
        or request.node.get_closest_marker("integration") is not None
    )

    if wants_db:
        _SESSION_PROXY._set(_test_session_factory(request.getfixturevalue("db_connection")))
    else:
        _SESSION_PROXY._set(_forbid_session)
    try:
        yield
    finally:
        _SESSION_PROXY._reset()


# --------------------------------------------------------------------------- #
# 6. Boundary fakes that must never be optional.
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _no_unmocked_http():
    """Every outbound httpx request must be explicitly mocked.

    `assert_all_mocked=True` turns an unrouted request into a loud failure naming the
    URL, instead of a 30-second timeout against a real third party. This is the guard
    that keeps CI off the network; it needs no allowlist because Postgres and Redis do
    not go through httpx.

    respx patches httpcore, and Starlette's TestClient drives the app through
    `httpx.ASGITransport`, so TestClient traffic is NOT intercepted — pinned by
    `tests/integration/api/test_openapi_contract.py`.
    """
    import respx

    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture(autouse=True)
def posthog_spy(monkeypatch):
    """Capture analytics instead of sending it. Returned so tests can assert on events.

    An install without the analytics client (the open edition) has nothing to patch."""
    events, exceptions = [], []
    spy = type("Spy", (), {"events": events, "exceptions": exceptions})()
    if importlib.util.find_spec("posthog") is None:
        return spy
    monkeypatch.setattr("posthog.capture", lambda *a, **kw: events.append(kw or a), raising=False)
    monkeypatch.setattr(
        "posthog.capture_exception", lambda e, **kw: exceptions.append((e, kw)), raising=False
    )
    monkeypatch.setattr("posthog.flush", lambda *a, **kw: None, raising=False)
    return spy


@pytest.fixture(autouse=True)
def _no_internal_user_flag(monkeypatch):
    """No server event carries `$set: {is_internal: true}` unless a test asks for it.

    `analytics.capture` flags internal users from a per-process id set loaded from the
    DB on the first capture and kept 5 min. `make_user` builds test
    users (`is_test_user=True`), so the set loaded by whichever test captured first
    holds that test's user and only its event gained the flag — an order-dependent
    failure. Hold the cache empty and fresh; test_internal_users_t265 resets it itself.
    """
    from app.services import analytics

    monkeypatch.setattr(analytics, "_internal_ids", frozenset(), raising=False)
    monkeypatch.setattr(analytics, "_internal_ids_at", float("inf"), raising=False)


@pytest.fixture(autouse=True)
def _cold_model_rows(monkeypatch):
    """Every test meets ``model_config``'s cache of the ai_models rows as a new process does: cold.

    Rows a test sets by hand carry no generation and are never re-read; rows an earlier test loaded from its
    database carry one, and once older than the TTL they are re-read — so a test that set its rows by hand after
    such a test on the same xdist worker read the database it never asked for (and failed the `db` guard).
    """
    from app.agents import model_config

    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    monkeypatch.setattr(model_config, "_configs_generation", None)


@pytest.fixture(autouse=True)
def _hand_offs_run_inline(monkeypatch):
    """`loop_safe_locks.run_soon_off_loop` runs its call in a thread beside its
    caller; every test session shares one connection, so that call's queries would interleave
    with the test's own on it (a lost savepoint). Under test it runs inline, its error logged
    as on a loop; test_off_loop checks the real one."""
    import logging

    from app.services import loop_safe_locks

    def inline(fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except Exception:  # noqa: BLE001 — as the hand-off logs it
            logging.getLogger(loop_safe_locks.__name__).error("off-loop call failed", exc_info=True)

    monkeypatch.setattr(loop_safe_locks, "run_soon_off_loop", inline)


@pytest.fixture(autouse=True)
def _no_login_throttle_sleep(monkeypatch):
    """The per-account login throttle counts, but never sleeps, under test.

    Its Redis counters key on the *address*, so every test posting a bad password
    for the same fixture email shares one bucket and they accumulate across the
    session — enough to make unrelated tests wait 8s each, and to push
    `test_login_is_rate_limited_at_ten_per_minute` past its own 1-minute window
    so the 11th request never 429s.

    Clearing the keys between tests is the obvious alternative and is worse:
    under `-n auto` a wholesale `loginfail:*` delete removes another worker's
    in-flight key, which is exactly the race the email-cooldown suite hit. The
    delay schedule itself is covered directly in test_auth_hygiene.py.
    """
    from app.services import login_throttle

    monkeypatch.setattr(login_throttle, "ENABLED", False)


@pytest.fixture(autouse=True)
def _clear_bluesky_authserver_meta_cache():
    """`fetch_authserver_meta` memoises the AS discovery document for 600 s
    in-process. Without this, a document cached by one test satisfies another
    test's respx route and the Bluesky OAuth files become order-dependent."""
    import sys

    def _clear() -> None:
        mod = sys.modules.get("app.services.bluesky.oauth")
        if mod is not None:
            mod._META_CACHE.clear()

    _clear()
    yield
    _clear()




@pytest.fixture(autouse=True)
def _no_rate_limits(request):
    """slowapi limits are off by default (their Redis buckets are process-global and
    leak across tests). Tests that assert on 429 use the `rate_limited` fixture."""
    if "fastapi_app" not in request.fixturenames and "client" not in request.fixturenames:
        yield
        return
    app = request.getfixturevalue("fastapi_app")
    app.state.limiter.enabled = False
    yield
    app.state.limiter.enabled = True


@pytest.fixture(autouse=True)
def _both_editions_are_tested_alike(monkeypatch):
    """An own server keeps its subscriptions for its owner (``test_own_server_accounts`` holds that) and has no
    welcome steps. The suite tests what each does for whoever meets it."""
    from app.config import settings

    monkeypatch.setitem(settings.__dict__, "HAS_WELCOME", True)
    monkeypatch.setitem(settings.__dict__, "LOCAL_AI_FOR_OWNER_ALONE", False)


@pytest.fixture(autouse=True)
def _a_plain_factory_user_may_act(monkeypatch):
    """``make_user()`` with no word on access is not in view mode at 0 credits (its docstring)."""
    from app import edition
    from app.services import access
    from tests.factories.users import ACTIVE_WHATEVER_THE_BALANCE

    if not edition.CLOUD:  # nobody is in view mode there
        yield
        return
    real = access._spendable
    monkeypatch.setattr(
        access, "_spendable",
        lambda user: (getattr(user, "id", None) in ACTIVE_WHATEVER_THE_BALANCE and user.payg_access) or real(user),
    )
    yield
    ACTIVE_WHATEVER_THE_BALANCE.clear()
