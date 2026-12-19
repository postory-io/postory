"""In-memory redis for tests, via ``fakeredis``.

Why a fixture and not a plain object
------------------------------------
``app.services.task_redis.get_redis()`` memoises its client into the **module
global** ``_redis_client``::

    _redis_client: redis.Redis | None = None

    def get_redis() -> redis.Redis:
        global _redis_client
        if _redis_client is None:
            _redis_client = redis.from_url(settings.redis_url, decode_responses=True)
        return _redis_client

So patching only ``redis.from_url`` is not enough — if anything already called
``get_redis()`` in this process (an earlier test, an import-time warm-up), the
global holds a *real* client and the constructor never runs again. And patching
only the global is not enough either — any client built lazily *during* the test
(``_card_redis`` in ``services/profile_audit/share_card_cache.py`` does its own
``_redis_mod.from_url(..., decode_responses=False)``) would still dial the real
server. This fixture patches
**both**, and routes every ``from_url`` onto one shared :class:`fakeredis.FakeServer`
so the decoded and undecoded clients see the same keyspace.

``monkeypatch`` restores the module global on teardown, so a test that primes the
fake cannot leak its keys into the next test.

Lua / ``EVAL``
--------------
``fakeredis[lua]`` is a dev dependency (``requirements-dev.txt``), so ``EVAL``
really executes. That matters: ``task_redis.try_acquire_user_task`` enforces
``CHAT_MAX_CONCURRENT`` with a Lua script, and ``adk_session`` releases its busy
lock with a compare-and-delete script. Both run for real here — no stubbing of
the atomic path, which is the part worth testing.

A guard that fails CLOSED — do not use this fixture to test that
----------------------------------------------------------------
A public endpoint's guard may wrap ``get_redis()``, ping it, and turn **any** exception into ``GuardUnavailable`` (503). That is
deliberate: quota and the daily provider budget are the only things bounding
spend on a public endpoint, so "Redis is down" must mean "no live lookups", not
"no limits". A working fake can only prove the happy path. Test fail-closed
behaviour by patching ``get_redis`` to *raise* (as
``tests/unit/connectors/test_profile_sweep.py`` does for its own Redis use),
which this fixture intentionally does not do.

Usage::

    def test_cap(fake_redis):
        from app.services.task_redis import try_acquire_user_task
        assert try_acquire_user_task("u1", "s1", "t1") is True
        assert fake_redis.smembers("task:user:u1") == {"s1"}
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
import redis as redis_lib
from fakeredis import FakeServer, FakeStrictRedis

__all__ = ["fake_redis", "make_fake_redis"]


def make_fake_redis(server: FakeServer | None = None) -> FakeStrictRedis:
    """Build a standalone ``decode_responses=True`` fake, no patching.

    Pass ``server`` (e.g. the fixture client's ``.fake_server``) to get a second
    client on the same keyspace; omit it for an isolated one.
    """
    return FakeStrictRedis(server=server or FakeServer(), decode_responses=True)


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeStrictRedis]:
    """Replace the process-wide redis client with an in-memory fake.

    Yields the ``decode_responses=True`` client that ``task_redis.get_redis()``
    will hand out — assert against it directly. Byte-mode callers
    (``decode_responses=False``, the OG-card image caches) get a sibling client
    on the same server, so a key written by one side is visible to the other.
    """
    from app.services import task_redis

    server = FakeServer()
    client = make_fake_redis(server)
    raw_client = FakeStrictRedis(server=server, decode_responses=False)

    def _fake_from_url(url: str, *args: Any, **kwargs: Any) -> FakeStrictRedis:
        return client if kwargs.get("decode_responses", False) else raw_client

    # 1. The constructor — covers every client built lazily during the test
    #    (task_redis on a cold global, and the per-route `_card_redis` caches).
    monkeypatch.setattr(redis_lib, "from_url", _fake_from_url)
    # 2. The memoised global — covers the (normal) case where get_redis() already
    #    ran in this process and would otherwise never call from_url again.
    monkeypatch.setattr(task_redis, "_redis_client", client)

    # Expose the shared server so a test can mint extra clients on this keyspace.
    setattr(client, "fake_server", server)

    try:
        yield client
    finally:
        client.flushall()
