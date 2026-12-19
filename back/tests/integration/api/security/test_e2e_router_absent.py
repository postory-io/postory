"""The ``/api/_e2e/*`` seeding surface must not exist outside ``ENVIRONMENT=e2e``.

``app/api/routes/_e2e/`` creates users, mints JWTs, credits wallets, flips global
flags and deletes every audit run in the database. It is mounted by a guard in
``app/main.py`` that reads ``settings.environment``, and it lives here — beside
the 280-route gate matrix — so that "a new ungated route fails CI" also covers
"the seed router leaked into a real environment".

The guard is asserted two ways on purpose: the mount condition itself (which is
what a refactor would break), and the route table of a freshly built app (which
is what an accidental unconditional ``include_router`` would break).
"""

from __future__ import annotations

import importlib.util

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

E2E_PREFIX = "/api/_e2e"


def _build_app(monkeypatch: pytest.MonkeyPatch, environment: str) -> FastAPI:
    """Execute ``app.main`` again with a patched environment and return its app.

    ``app.main`` mounts its routers at import time, so the guard can only be
    observed by re-executing the module. ``settings`` is a module-level
    singleton shared by both, hence patching the attribute rather than the env
    var — ``Settings()`` would re-read ``.env`` files and reintroduce the real
    value.

    Executed into a throwaway module object rather than with
    ``importlib.reload``: reload rebinds ``app.main.app`` to a *new* FastAPI
    instance for the rest of the process. The suite's session-scoped
    ``fastapi_app`` fixture memoises whichever instance existed when it was
    first requested, so a test module that did ``from app.main import app`` at
    import time then installs its ``dependency_overrides`` on one app while
    ``TestClient`` drives the other — every authenticated request in that file
    comes back 401. Never registered in ``sys.modules``, so nothing else can
    pick it up.
    """
    from app.config import settings

    monkeypatch.setattr(settings, "environment", environment)
    spec = importlib.util.find_spec("app.main")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


@pytest.mark.parametrize("environment", ["production", "development", "test", "prod"])
def test_e2e_router_is_absent_outside_e2e_environment(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    app = _build_app(monkeypatch, environment)
    leaked = [
        route.path
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(E2E_PREFIX)
    ]
    assert leaked == [], (
        f"the e2e seeding router is mounted with ENVIRONMENT={environment!r}: {leaked}. "
        "It creates users, mints tokens and deletes runs — it may exist only in the "
        "dedicated e2e stack."
    )


def test_the_live_app_module_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building a probe app must not swap the instance the suite is running on.

    This is the regression guard for the 401s described in ``_build_app``: the
    identity of ``app.main.app`` has to survive every build above.
    """
    import app.main

    before = app.main.app
    _build_app(monkeypatch, "production")
    assert app.main.app is before
