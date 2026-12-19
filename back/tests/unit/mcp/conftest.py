"""The MCP guardrail that spans calls, switched off unless a test asks — and
the query-vector cache, kept out of the dev Redis.

The per-account pace (``services/publish/pacing.py``) refuses posts closer than
ten minutes or with repeated text. Almost every tool test here drives several
posts through one account in a few milliseconds — exactly what it exists to
refuse — while testing something else (a token rule, a replay, a media check).
So it is a no-op by default, and a test that is ABOUT it requests the
``real_mcp_guards`` fixture, which leaves the real code in place. (The burst
guard that used to sit here too left with, 2026-11-07.)

Only the decision is stubbed: the account lock is still taken and ``cost``
still carries its pace keys.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def real_mcp_guards() -> None:
    """Request this to test the pace for real."""


@pytest.fixture(autouse=True)
def _mcp_guards_off(request, monkeypatch):
    if "real_mcp_guards" in request.fixturenames:
        return
    from app.mcp import pace_ops
    from app.services.publish import pacing, reply_pacing

    monkeypatch.setattr(
        pace_ops,
        "require_pace",
        lambda _db, _target, at, **_kwargs: pacing.PaceVerdict(1, at),
    )
    # Both lanes, or the pace is only half off: `require_pace_for` routes a
    # reply draft to `require_reply_pace`, which resolves out of this module's
    # globals like its sibling — so without this a reply test runs the real
    # 60-second floor and the real 24-hour cap against the test DB.
    monkeypatch.setattr(
        pace_ops,
        "require_reply_pace",
        lambda _db, _target, at, **_kwargs: reply_pacing.ReplyPaceVerdict(1, at),
    )


@pytest.fixture()
def real_auto_refresh() -> None:
    """Request this to let a stale read refresh itself (``auto_refresh``)."""


@pytest.fixture(autouse=True)
def _auto_refresh_off(request, monkeypatch):
    """A read of data over an hour old refreshes it and WAITS
    for the run (``mcp/auto_refresh.py``). No worker runs here, so every stale
    read in every test would create a run and sit out the whole wait. Off by
    default — the read then answers as the switch-off does, with the stale
    hint — and a test that is about it requests ``real_auto_refresh``."""
    if "real_auto_refresh" in request.fixturenames:
        return
    from app.config import settings

    monkeypatch.setattr(settings, "mcp_auto_refresh_enabled", False)


@pytest.fixture(autouse=True)
def _publish_outcome_wait_off(monkeypatch):
    """``publish_draft`` waits up to 10 s for the worker (``publish_outcome``).

    Every publish test patches the Celery dispatch, so no worker ever settles
    the row and each call would sit out the whole wait. Zero keeps the one
    poll and the final read — the answer is still the row's real state, just
    ``pending``. ``test_mcp_publish_outcome.py`` sets its own wait.
    """
    from app.mcp import publish_outcome

    monkeypatch.setattr(publish_outcome, "MAX_WAIT_S", 0.0)
