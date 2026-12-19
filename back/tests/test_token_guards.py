"""Guards against falsely flagging X connections as expired.

Covers:
- fetch_x_profile: 401 raises XTokenRevoked, 403 returns None (app-level cap /
  permission — the user token may be perfectly fine)
- the profile-sweep debounce: only the first claim within the window wins (so
  uvicorn reload storms can't multiply sweeps)

(X is no longer refreshed by the periodic sweep — revocation is caught on
run_x_background_analysis / publish — so the old two-strike sweep counter and
its tests were removed.)
"""

import pytest

from app.services import token_refresh as tr
from app.services.x_connector import XTokenRevoked, fetch_x_profile


class FakeRedis:
    """Minimal in-memory stand-in for the redis client used by the guards."""

    def __init__(self):
        self.store: dict[str, str] = {}

    def incr(self, key):
        val = int(self.store.get(key, 0)) + 1
        self.store[key] = str(val)
        return val

    def expire(self, key, ttl):
        return True

    def delete(self, key):
        self.store.pop(key, None)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()
    import app.services.task_redis as task_redis

    monkeypatch.setattr(task_redis, "get_redis", lambda: r)
    return r


class FakeResponse:
    def __init__(self, status_code, data=None, text=""):
        self.status_code = status_code
        self._data = data or {}
        self.text = text

    def json(self):
        return self._data


class _FakeAsyncClient:
    """Async-context-manager stand-in for httpx.AsyncClient whose .get returns a
    canned response — fetch_x_profile now issues a bearer GET directly."""

    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, *args, **kwargs):
        return self._resp


def _patch_bearer_get(monkeypatch, resp):
    import app.services.x_connector as xc

    monkeypatch.setattr(xc.httpx, "AsyncClient", lambda *a, **k: _FakeAsyncClient(resp))


class TestFetchXProfileStatusCodes:
    @pytest.mark.asyncio
    async def test_401_raises_token_revoked(self, monkeypatch):
        _patch_bearer_get(monkeypatch, FakeResponse(401))
        with pytest.raises(XTokenRevoked):
            await fetch_x_profile("tok", "123")

    @pytest.mark.asyncio
    async def test_403_returns_none_without_raising(self, monkeypatch):
        _patch_bearer_get(monkeypatch, FakeResponse(403, text="UsageCapExceeded"))
        assert await fetch_x_profile("tok", "123") is None

    @pytest.mark.asyncio
    async def test_200_returns_profile(self, monkeypatch):
        _patch_bearer_get(monkeypatch, FakeResponse(200, data={"data": {"username": "janet"}}))
        profile = await fetch_x_profile("tok", "123")
        assert profile == {"username": "janet"}


class TestProfileSweepDebounce:
    def test_first_claim_wins_second_is_skipped(self, fake_redis):
        assert tr._claim_profile_sweep() is True
        assert tr._claim_profile_sweep() is False

    def test_redis_down_fails_open_to_sweeping(self, monkeypatch):
        import app.services.task_redis as task_redis

        def boom():
            raise ConnectionError("redis down")

        monkeypatch.setattr(task_redis, "get_redis", boom)
        assert tr._claim_profile_sweep() is True
