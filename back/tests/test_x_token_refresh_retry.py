"""Ambiguous X refresh-token 400s need confirmation before killing a connection.

Root cause of the "X expired after deploy" incidents: X refresh tokens are
single-use, and a lost rotation (process killed mid-refresh, X-side glitch 400
on a valid token) is indistinguishable from a real revoke. Marking ``expired``
on a single 400 forces a reconnect of a possibly-healthy account.

Every 400 gets one confirmation — X's invalid-token body has no code of its
own, and its sentence is never read; a rejection followed by a
transient failure stays transient.
"""

import pytest

from app.services import token_refresh as tr


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch):
    monkeypatch.setattr(tr, "X_REFRESH_RETRY_DELAY_SECONDS", 0)


def _sequence(monkeypatch, results):
    """Patch the single-attempt request to return canned results in order."""
    calls = []

    async def fake_request(cid, rt):
        calls.append((cid, rt))
        return results[len(calls) - 1]

    monkeypatch.setattr(tr, "_x_refresh_request", fake_request)
    return calls


TOKENS = {"access_token": "at2", "refresh_token": "rt2", "expires_in": 7200}


@pytest.mark.asyncio
async def test_double_400_is_terminal(monkeypatch):
    calls = _sequence(monkeypatch, [{"dead": True}, {"dead": True}])
    assert await tr.refresh_x_token("c1", "rt") == {"dead": True}
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_single_400_glitch_recovers_on_retry(monkeypatch):
    calls = _sequence(monkeypatch, [{"dead": True}, TOKENS])
    assert await tr.refresh_x_token("c1", "rt") == TOKENS
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_400_then_transient_stays_transient(monkeypatch):
    """400 + network failure on retry = ambiguous → transient (None), NOT dead."""
    calls = _sequence(monkeypatch, [{"dead": True}, None])
    assert await tr.refresh_x_token("c1", "rt") is None
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_success_makes_single_call(monkeypatch):
    calls = _sequence(monkeypatch, [TOKENS])
    assert await tr.refresh_x_token("c1", "rt") == TOKENS
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_transient_makes_single_call(monkeypatch):
    """Transient failures already have caller-side handling — no retry here."""
    calls = _sequence(monkeypatch, [None])
    assert await tr.refresh_x_token("c1", "rt") is None
    assert len(calls) == 1
