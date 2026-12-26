"""Root test configuration.

CRITICAL ORDERING RULE
======================
Everything above the `# --- app imports ---` line runs BEFORE any `app.*` module is
imported. `app.config.get_settings()` is @lru_cache'd and `app.database.engine` /
`SessionLocal` are built at import time from that singleton, so this is the ONE place
where the whole process can be pointed away from the live dev database, the live Redis
and the live Celery broker. Do not move it, and do not import from `app` above it.

Only the import-time bootstrap lives in this file — the environment rewrite, the
template-database build/clone with its advisory lock and atexit drop, and the
`SessionLocal` proxy install. The fixtures themselves are in `tests/fixtures/*`, listed
in `pytest_plugins` at the bottom; pytest imports those modules only after this module
body has finished running, so the rule above is unaffected by the split.
"""

from __future__ import annotations

import atexit
import gc
import hashlib
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from tests.support.db_names import (
    drop_abandoned_test_databases,
    host_tag,
    reap_stale_templates,
    run_db_name,
    stamp_run_created,
    stamp_template_used,
    template_db_name,
)

# Off until everything is imported and collected (`pytest_collection_finish`): imports make no garbage worth a walk.
gc.disable()

# When the Docker VM itself runs out (no container at its cap), the kernel kills the process with the
# largest score: a test run raises its own, its workers inherit it, so it goes before the live dev
# servers (12-16: a 7 GiB suite filled the VM and postory-front died instead).
OOM_SCORE_ADJ = Path("/proc/self/oom_score_adj")
if OOM_SCORE_ADJ.exists() and int(OOM_SCORE_ADJ.read_text()) < 500:
    OOM_SCORE_ADJ.write_text("500")

BACK_DIR = Path(__file__).resolve().parents[1]
# The core's migrations and the cloud edition's.
VERSIONS_DIRS = (BACK_DIR / "alembic" / "versions", BACK_DIR / "cloud" / "alembic" / "versions")
# Arbitrary but stable key for the pg advisory lock that serialises template builds.
_TEMPLATE_LOCK_ID = 0x504F5354  # "POST"


def _schema_fingerprint() -> str:
    h = hashlib.sha256()
    for path in sorted(p for folder in VERSIONS_DIRS for p in folder.glob("*.*") if p.suffix in (".py", ".sql")):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:32]


# --------------------------------------------------------------------------- #
# 1. Work out where the test database / redis live.
# --------------------------------------------------------------------------- #
def _env_file_value(key: str) -> str | None:
    """Read KEY=value out of back/.env.local (host runs have no env vars set)."""
    env_file = BACK_DIR / ".env.local"
    if not env_file.exists():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _resolvable(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False


def _rehost(url: str, container_host: str, host_host: str, host_port: int) -> str:
    """Swap docker-internal hostnames for published ports when run on the host."""
    parts = urlparse(url)
    if parts.hostname != container_host or _resolvable(container_host):
        return url
    userinfo = ""
    if parts.username:
        userinfo = parts.username + (f":{parts.password}" if parts.password else "") + "@"
    return urlunparse(parts._replace(netloc=f"{userinfo}{host_host}:{host_port}"))


def _redact(text: str, url: str) -> str:
    """`text` with the DSN's password masked: a failure message must never print it."""
    password = urlparse(url).password
    return text.replace(password, "***") if password else text


def _with_path(url: str, path: str) -> str:
    return urlunparse(urlparse(url)._replace(path=f"/{path}"))


_DEV_DB_URL = _rehost(
    os.environ.get("DATABASE_URL") or _env_file_value("DATABASE_URL") or "",
    "postgres", "localhost", 5432,
)
if not _DEV_DB_URL:
    raise RuntimeError("DATABASE_URL is not set and back/.env.local has no DATABASE_URL")

_DEV_REDIS_URL = _rehost(
    os.environ.get("REDIS_URL") or _env_file_value("REDIS_URL") or "redis://redis:6379/0",
    "redis", "localhost", 6380,
)

# Provisioning — CREATE DATABASE, the template's `alembic upgrade heads`, the atexit
# drop — needs privileges the *application* deliberately must not have once the
# least-privilege role (scripts/create_app_role.sql) is in place.
# TEST_ADMIN_DATABASE_URL lets the harness keep doing that work as the owner while
# DATABASE_URL points the app under test at the restricted role, which is how that
# role is verified against the real suite. Unset (the default, and what CI uses) means
# admin and app are the same URL — byte-identical to the previous behaviour.
_ADMIN_DB_URL = _rehost(
    os.environ.get("TEST_ADMIN_DATABASE_URL") or "", "postgres", "localhost", 5432
) or _DEV_DB_URL

_PREFIX = os.environ.get("TEST_DATABASE_NAME_PREFIX", "postory_test")
SCHEMA_FINGERPRINT = _schema_fingerprint()
# One template per migration set (tests/support/db_names.py): a checkout whose migrations
# differ (a worktree) builds and keeps its own instead of dropping this one.
TEMPLATE_DB = os.environ.get("TEST_TEMPLATE_DATABASE") or template_db_name(
    _PREFIX, SCHEMA_FINGERPRINT)
# xdist sets PYTEST_XDIST_WORKER=gw0/gw1/...; a serial run gets its own name.
WORKER_ID = os.environ.get("PYTEST_XDIST_WORKER", "main")
# The PID is part of the name on purpose. Two pytest processes started independently
# (an agent running one file while a full suite runs, two terminals, a pre-commit hook
# firing mid-run) would otherwise both own `postory_test_main` — and provisioning starts
# with `DROP DATABASE ... WITH (FORCE)`, so the second run kills the first one's database
# mid-test. The symptom is an unrelated `database "postory_test_main" does not exist`.
# The host tag (`h<hostname>`) is there because the PID alone is not unique: the dev
# `back`, a worktree's `wt-back` and host-run pytest share this postgres from different
# pid namespaces, and the abandoned-database reaper below may judge only PIDs in its own
# (tests/support/db_names.py).
TEST_DB = run_db_name(_PREFIX, WORKER_ID, host_tag(), os.getpid())
TEST_DB_URL = _with_path(_DEV_DB_URL, TEST_DB)          # the app under test
MAINTENANCE_URL = _with_path(_ADMIN_DB_URL, "postgres")  # CREATE/DROP DATABASE
TEMPLATE_URL = _with_path(_ADMIN_DB_URL, TEMPLATE_DB)    # alembic + fingerprint


# --------------------------------------------------------------------------- #
# 2. Rewrite the environment. NOTHING from `app` may be imported before this.
# --------------------------------------------------------------------------- #
os.environ["DATABASE_URL"] = TEST_DB_URL
# Redis db 15 = app cache/quota, 13 = celery results. The broker is kombu's
# in-process memory transport: no worker consumes a test's message, so on Redis
# (db 14) every `.delay()` a test does not fake stayed forever — 28,618 of them,
# 46 MB, and the dev Redis was OOM-killed at its cap. In
# memory they die with the process, and parallel pytest runs share nothing.
os.environ["REDIS_URL"] = _with_path(_DEV_REDIS_URL, "15")
os.environ["CELERY_BROKER_URL"] = "memory://"
os.environ["CELERY_RESULT_BACKEND"] = _with_path(_DEV_REDIS_URL, "13")
os.environ["ENVIRONMENT"] = "test"          # email.py suppresses all sends in "test"
# A translation cached in the shared db 15 would answer one test's call from another.
os.environ["REPLY_LANGUAGE_CACHE"] = "off"
os.environ["DEBUG"] = "true"                # skips the production-secrets validator
os.environ["PLAN_ENFORCEMENT_ENABLED"] = "true"
# The subscription-only model is what we ship, so it is what the suite asserts.
# The flag exists only to keep the code inert between the schema deploy and the
# launch announcement (see services/access.py); leaving it off here would mean
# every read-only/trial test silently passed against the legacy free-tier
# behaviour instead. Pre-launch behaviour is covered by tests that flip it off.
os.environ["BILLING_TRIAL_ENABLED"] = "true"
# A local stack's model stubs (a worktree's back/.env turns them on so its
# copilot, Studio, images and feeds walk without a model call) never reach the
# suite: a test that fakes the model client would get the canned answer and its
# fake would never be called. A test of a stub turns its flag on itself.
for _stub in (
    "ASSISTANT_STUB_MODEL", "STUDIO_STUB_TURN", "IMAGES_STUB_PROVIDER",
    "FEEDS_STUB_STUDIO_TURN",
):
    os.environ[_stub] = "false"
# The suite holds no network app's keys, and an own server offers no network without them
# (registry.open_to_everyone); that rule has its own tests.
os.environ["OWN_NETWORK_APPS"] = "false"
os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-do-not-use-anywhere")
# A real, fixed Fernet key so EncryptedText round-trips deterministically.
# = urlsafe_b64encode(b"postory-test-fernet-key-32bytes!"), verified to construct a
# Fernet cipher. An INVALID key here would silently disable encryption (crypto.py
# falls back to plaintext) and the EncryptedText columns would stop being tested.
os.environ.setdefault(
    "TOKEN_ENCRYPTION_KEY", "cG9zdG9yeS10ZXN0LWZlcm5ldC1rZXktMzJieXRlcyE="
)
# Dummy externals: presence satisfies code paths, prefix keeps the config validator happy.
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_dummy")
os.environ.setdefault("STRIPE_PUBLIC_KEY", "pk_test_dummy")
os.environ.setdefault("STRIPE_WEBHOOK_SECRET", "whsec_test_dummy")
os.environ.setdefault("STRIPE_STARTER_PRICE_ID", "price_starter_test")
os.environ.setdefault("STRIPE_GROWTH_PRICE_ID", "price_growth_test")
os.environ.setdefault("STRIPE_STUDIO_PRICE_ID", "price_studio_test")
os.environ.setdefault("STRIPE_AGENCY_PRICE_ID", "price_agency_test")
# A mail server, so a new account waits for its letter; one without is tests/test_own_server_accounts.py's.
os.environ.setdefault("MAIL_FROM", "hello@example.com")
for _blank in (
    "OPENROUTER_API_KEY", "GOOGLE_API_KEY", "POSTORY_TELEGRAM_BOT_TOKEN", "TURNSTILE_SECRET_KEY", "EXA_AI_API_KEY",
    "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
):
    os.environ.pop(_blank, None)
# And the direct Gemini key: the chat agent model then runs on OpenRouter alone, as faked.
os.environ["GEMINI_API_KEY"] = ""
os.environ["GEMINI_BASE_URL"] = ""
os.environ.pop("OPENROUTER_BASE_URL", None)
# And a dev stack's media replay: the fakes answer for the providers' own addresses.
os.environ["AI_MEDIA_BASE_URL"] = ""
# And a worktree stack's local AI bridge: a test that sets ENVIRONMENT=development would turn the local
# subscription mode on (services/llm/local_ai); one that wants it on calls tests.support.local_ai_bridge.turn_on.
os.environ["LOCAL_AI_BRIDGE_URL"] = ""
# And the database backups' R2: a dev stack may link it read-only to a production bucket, and no test may hold that link
# or its keys (every upload and delete would also be refused there).
os.environ["R2_BACKUPS_READONLY_ACCOUNT_ID"] = ""
os.environ["R2_BACKUPS_ACCESS_KEY_ID"] = ""
os.environ["R2_BACKUPS_SECRET_ACCESS_KEY"] = ""
# litellm fetches its model cost map from GitHub on import unless told to read
# the copy it ships; no test reaches the network for it.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"


# --------------------------------------------------------------------------- #
# 3. Provision the databases (module import time, before any fixture connects).
# --------------------------------------------------------------------------- #
def _alembic_upgrade(url: str) -> None:
    """Run the real migration chain in a subprocess with DATABASE_URL overridden.

    Subprocess (not `alembic.command.upgrade`) on purpose: alembic/env.py does
    `config.set_main_option("sqlalchemy.url", settings.database_url)`, which would
    clobber any in-process override, and it builds its own engine we do not want
    lingering in the test process.
    """
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "heads"],
        cwd=BACK_DIR,
        env={**os.environ, "DATABASE_URL": url},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(_redact(
            f"alembic upgrade failed on {url}\n{result.stdout}\n{result.stderr}", url))


def _provision_databases() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    admin = create_engine(MAINTENANCE_URL, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    fingerprint = SCHEMA_FINGERPRINT
    try:
        with admin.connect() as conn:
            # Serialise template creation across xdist workers / parallel CI jobs.
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _TEMPLATE_LOCK_ID})
            try:
                if not _template_is_current(fingerprint):
                    # Shown under `-s`: a build runs every migration, a clone takes a second.
                    print(f"[tests] building template {TEMPLATE_DB} (alembic upgrade heads)",
                          file=sys.stderr)
                    conn.execute(text(f'DROP DATABASE IF EXISTS "{TEMPLATE_DB}" WITH (FORCE)'))
                    conn.execute(text(f'CREATE DATABASE "{TEMPLATE_DB}"'))
                    _alembic_upgrade(TEMPLATE_URL)
                    _stamp_fingerprint(fingerprint)
                _drop_abandoned_test_databases(conn)
                reap_stale_templates(conn, prefix=_PREFIX, current=TEMPLATE_DB)
                conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
                conn.execute(
                    text(f'CREATE DATABASE "{TEST_DB}" TEMPLATE "{TEMPLATE_DB}"')
                )
                stamp_run_created(conn, TEST_DB)  # lets any later run reap it by age
                stamp_template_used(conn, TEMPLATE_DB)
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _TEMPLATE_LOCK_ID})
    finally:
        admin.dispose()
    atexit.register(_drop_own_test_database)


def _drop_abandoned_test_databases(conn) -> None:
    """Reap dead runs' databases: this host's at once, any host's by age (db_names.py)."""
    drop_abandoned_test_databases(conn, prefix=_PREFIX, template=TEMPLATE_DB, own=TEST_DB)


def _drop_own_test_database() -> None:
    """Drop this process's database on the way out, so `pg_database` stays clean."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    try:
        admin = create_engine(MAINTENANCE_URL, isolation_level="AUTOCOMMIT", poolclass=NullPool)
        try:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
        finally:
            admin.dispose()
    except Exception:  # pragma: no cover - never fail a run during interpreter shutdown
        pass


def _template_is_current(fingerprint: str) -> bool:
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    eng = create_engine(TEMPLATE_URL, poolclass=NullPool)
    try:
        with eng.connect() as conn:
            row = conn.execute(
                text("SELECT value FROM _test_schema_fingerprint LIMIT 1")
            ).scalar()
            return row == fingerprint
    except Exception:
        return False
    finally:
        eng.dispose()


def _stamp_fingerprint(fingerprint: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    eng = create_engine(TEMPLATE_URL, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        with eng.connect() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS _test_schema_fingerprint (value text)"))
            conn.execute(text("DELETE FROM _test_schema_fingerprint WHERE true"))
            conn.execute(text("INSERT INTO _test_schema_fingerprint VALUES (:v)"), {"v": fingerprint})
    finally:
        eng.dispose()


# `--collect-only` and `--help` must not pay for (or require) a database.
if not {"--collect-only", "--co", "--help", "--fixtures"} & set(sys.argv):
    _provision_databases()


# --- app imports ------------------------------------------------------------ #
# `_install_session_proxy()` at the end of this section is the first thing in the process
# to touch `app.*`. Everything above has already run.


# --------------------------------------------------------------------------- #
# 4. The `SessionLocal` proxy. Installed here, in the conftest module body, because the
#    swap has to happen before `app` is meaningfully imported — see the class docstring.
#    The fixture that re-targets it per test is `tests/fixtures/guards.py`.
# --------------------------------------------------------------------------- #
class _SessionLocalProxy:
    """A stable stand-in for `app.database.SessionLocal`.

    20 modules do `from app.database import SessionLocal` at module level, so the name
    is already bound by the time any fixture runs. Rebinding those attributes per test
    with monkeypatch looks like it works and does not: a module imported *during* a
    patched test (`import app.tasks.scheduler` inside a test body is common here)
    captures that test's factory permanently, and every later test then opens sessions
    on a connection that was closed at the end of the test that created it. The failure
    is `ResourceClosedError: This Connection is closed` in an unrelated test.

    Installing one proxy once, before `app` is meaningfully imported, removes the whole
    class of problem: every import style resolves to the same object, and swapping the
    per-test target is a single attribute write.
    """

    def __init__(self, real):
        self._real = real
        self._override = None

    def _set(self, factory) -> None:
        self._override = factory

    def _reset(self) -> None:
        self._override = None

    @property
    def _target(self):
        return self._override if self._override is not None else self._real

    def __call__(self, *args, **kwargs):
        return self._target(*args, **kwargs)

    def __getattr__(self, name):          # sessionmaker API passthrough (.begin, .kw, ...)
        return getattr(self._target, name)

    def __repr__(self) -> str:            # pragma: no cover - debugging aid
        return f"<SessionLocalProxy -> {self._target!r}>"


def _install_session_proxy() -> _SessionLocalProxy:
    from app import database as db_mod

    real = db_mod.SessionLocal
    if isinstance(real, _SessionLocalProxy):  # pragma: no cover - defensive
        return real
    proxy = _SessionLocalProxy(real)
    db_mod.SessionLocal = proxy
    for module in list(sys.modules.values()):
        if module is None or module is db_mod:
            continue
        if getattr(module, "SessionLocal", None) is real:
            module.SessionLocal = proxy
    return proxy


_SESSION_PROXY = _install_session_proxy()

# litellm is imported once here, before any test patches httpx. Its first import
# used to happen lazily inside whichever test reached `post_embeddings` first; under
# a patched `httpx.AsyncClient` (a factory function, `test_x_data_received_platforms`)
# that import broke half-way, left its submodules in `sys.modules`, and every later
# import failed with "partially initialized module 'litellm'" — so files passed
# alone and failed together, by order.
import litellm  # noqa: E402,F401


# --------------------------------------------------------------------------- #
# 5. Fixtures. pytest imports these AFTER the module body above has run, which is what
#    makes the split safe. Order matters: the autouse chain is registered in this order
#    (guards before misc), which is the order it had when it was one file.
# --------------------------------------------------------------------------- #
pytest_plugins = [
    "tests.fixtures.db",
    "tests.fixtures.guards",
    "tests.fixtures.users",
    "tests.fixtures.legacy",
    "tests.fixtures.misc",
]
# The cloud edition's own fixtures (payments); the open edition's copy has none.
if (Path(__file__).parent / "fixtures" / "cloud.py").exists():
    pytest_plugins.append("tests.fixtures.cloud")


def pytest_configure(config) -> None:
    # A live API's container (`back` and a worktree's `wt-back` set this): a suite beside uvicorn
    # passes its memory cap and the kernel kills uvicorn's worker or the suite.
    if os.environ.get("POSTORY_NO_PYTEST"):
        raise pytest.UsageError(
            "tests do not run in the live API's container. From this checkout's root on the host: "
            "make test-back ARGS=tests/<file>"
        )

    # `-n N` beyond the dev container's memory cap OOM-kills workers and reads as
    # failures; clamp it (tests/support/xdist_budget.py). No-op off a capped cgroup.
    from tests.support.xdist_budget import clamp_workers

    clamp_workers(config)


def pytest_collection_finish() -> None:
    """Nothing imported or collected so far is garbage: out of the collector's reach, or each full
    collection walks it all again (a quarter of a run's time)."""
    from tests.support.heap import keep_out_of_gc

    keep_out_of_gc()


def pytest_collection_modifyitems(items) -> None:
    """The open edition's copy holds a list of tests that say what only the cloud edition does (money,
    limits, the hosted edition's letters): it lies beside this file there."""
    listed = Path(__file__).with_name("cloud_tests.json")
    if listed.is_file():
        import json

        cloud = set(json.loads(listed.read_text()))
        for item in items:
            # Without its parameters, and without the group `--dist loadgroup` adds (`…@serial`).
            if item.nodeid.split("[")[0].split("@")[0] in cloud:
                item.add_marker(pytest.mark.skip(reason="only the cloud edition does this"))



import pytest  # noqa: E402

@pytest.fixture()
def no_paused_channels(monkeypatch):
    """No channel is paused (a paused one is hidden from every surface but
    Settings → Channels): for a test that connects several channels and is about
    something else. A test may
    still say which are paused by monkeypatching ``plan_limits.paused_connection_ids``;
    the pausing itself is proved in
    ``tests/integration/services/plan_limits/test_channel_plan.py``."""
    from app.services import plan_limits

    def none(*_a, **_k):
        return set()

    # The function's own body, so every module that imported it by name sees it at once: a walk over
    # sys.modules for the importers took 23 ms before each of the 8,000 unit tests.
    monkeypatch.setattr(plan_limits.paused_connection_ids, "__code__", none.__code__)
