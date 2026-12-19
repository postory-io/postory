"""The key chain's provider state never reads Postgres on the turn worker's loop once it
knows a state, and the worker reads it, the internal ids and the model rows
before its loop starts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import edition
from app.services.llm import provider_state as ps

pytestmark = pytest.mark.unit


@pytest.fixture()
def rows(monkeypatch):
    """``llm_provider_states`` as a dict; every read counted, with the thread it ran on."""
    env = SimpleNamespace(reason="first", reads=0)

    class _Db:
        def get(self, model, provider):
            env.reads += 1
            return SimpleNamespace(empty_since=None, reason=env.reason, last_check_at=None, last_check_result=None,
                                   next_check_at=None, last_check_by=None, spent_keys={})

        def close(self):
            pass

    monkeypatch.setattr(ps, "_session", lambda: _Db())
    ps.forget_cache()
    monkeypatch.setattr(ps, "_last", {})
    yield env
    ps.forget_cache()


def test_off_a_loop_a_stale_read_reads_the_row(rows, monkeypatch):
    assert ps.read("anthropic").reason == "first"
    rows.reason = "second"
    assert ps.read("anthropic", fresh=True).reason == "second"
    assert rows.reads == 2


async def test_on_a_loop_a_stale_read_answers_the_last_state_and_refreshes_it_aside(rows, monkeypatch):
    refreshed = []
    monkeypatch.setattr("app.services.loop_safe_locks.run_soon_off_loop",
                        lambda fn, *a: refreshed.append((fn, a)))
    ps.read("anthropic")  # a process that never read one reads it, even on a loop
    rows.reason = "second"
    assert ps.read("anthropic", fresh=True).reason == "first"
    assert ps.read("anthropic", fresh=True).reason == "first"
    assert len(refreshed) == 1 and rows.reads == 1  # one refresh at a time, none on the loop
    fn, args = refreshed[0]
    fn(*args)  # the thread's turn
    assert ps.read("anthropic").reason == "second"
    assert ps.read("anthropic", fresh=True).reason == "second" and rows.reads == 2


