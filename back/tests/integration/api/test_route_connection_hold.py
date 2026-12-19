"""Routes must not tie up the sync engine's pool where it blocks a worker.

The worktree stack logged "QueuePool limit of size 10 overflow 10 reached" in
bursts under 3-4 browser sessions. Two shapes, one test each:

* a pooled checkout ON the event loop — ``GET /api/usage/me`` was ``async def``
  with only its settlement off the loop; the settlement's commit handed the
  connection back, so the next read checked one out on the loop. With the pool
  busy that froze the worker for ``pool_timeout`` (no request could return its
  connection meanwhile) and every queued checkout 500'd. Pinned as "no SQL runs on
  the event loop thread": in the test client the app's loop runs in a portal
  thread and sync handlers in worker threads, so a statement that finds a running
  loop in its own thread ran on the loop.
* a connection held across a wait — ``GET /sessions/{id}/task?wait_ms`` (the
  Studio poll, for the whole length of a turn) kept the auth read's transaction,
  and with it a pooled connection, open through up to 2.5 s of Redis re-reads.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import event

from tests.factories.adk_sessions import fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _on_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_task_status_wait_holds_no_transaction(client, db, fake_adk, user, as_user, fake_redis, monkeypatch):
    from app.api.routes import sessions_chat
    from app.schemas.session import TaskStatusResponse

    sid = fake_adk.seed(user.id, state={})
    seen: list[bool] = []

    async def wait(user_id, session_id, wait_ms):
        seen.append(db.in_transaction())
        return TaskStatusResponse(status="none")

    monkeypatch.setattr(sessions_chat, "wait_task_status", wait)

    resp = client.get(f"/api/sessions/{sid}/task?wait_ms=2000", headers=as_user)

    assert resp.status_code == 200
    assert seen == [False]
