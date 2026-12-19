"""Time-travel: the profile-sweep cooldown window.

``token_refresh._claim_profile_sweep`` is a Redis ``SET NX EX`` debounce: the profile sweep fires on
every process start, and ``uvicorn --reload`` restarts on every file save, so without this a dev box
runs dozens of full X-API sweeps a minute and trips rate limits. The contract is "exactly one claim
per 6-hour window": the first caller wins, everyone inside the window is refused, and the window
reopens only when the key is gone — either it expired (TTL) or a sweep that never ran released it.

Tested against ``fakeredis`` so ``SET NX`` and the TTL are real, without relying on freezegun to
drive fakeredis's own expiry clock (a fragile coupling); the "next window" is exercised by letting
the key go, which is exactly what the TTL does after 6 hours.
"""

from __future__ import annotations

import pytest

from app.services import token_refresh as tr
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.time import NOW, freeze

_COOLDOWN_SECONDS = tr.PROFILE_SWEEP_DEBOUNCE_HOURS * 3600


def test_first_claim_wins_and_second_within_window_is_refused(fake_redis):
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True   # first boot claims the window
        assert tr._claim_profile_sweep() is False  # restart within 6h is debounced
        assert tr._claim_profile_sweep() is False  # ...and stays debounced


def test_claim_sets_a_bounded_cooldown_ttl(fake_redis):
    # The window must be exactly the 6h debounce — an unbounded key would wedge the
    # sweep forever after one run; a too-short one would let restarts hammer the API.
    # Read the TTL inside the same frozen instant the claim was written at:
    # fakeredis stores an ABSOLUTE expiry (NOW + 6h), so reading it after the
    # freeze lifts would measure against real wall-clock time and rot the test.
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True
        ttl = fake_redis.ttl(tr._PROFILE_SWEEP_KEY)
    assert 0 < ttl <= _COOLDOWN_SECONDS


def test_window_reopens_once_the_key_is_gone(fake_redis):
    # When the cooldown key expires (TTL) the next boot may claim again. Simulate
    # the expiry deterministically by dropping the key, then assert a fresh claim
    # succeeds — one send in the first window, one in the next.
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True
        assert tr._claim_profile_sweep() is False
    fake_redis.delete(tr._PROFILE_SWEEP_KEY)  # cooldown elapsed
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True


def test_release_hands_the_window_back_for_a_sweep_that_never_ran(fake_redis):
    # The claim is taken BEFORE the sweep; a sweep that dies on a transient must
    # release so the next boot retries immediately instead of waiting out the full
    # 6h with profiles unrefreshed.
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True
        assert tr._claim_profile_sweep() is False
        tr._release_profile_sweep()
        assert tr._claim_profile_sweep() is True


def test_claim_fails_open_when_redis_is_unreachable(monkeypatch):
    # A Redis outage must never stop profile refreshes in production: the claim fails
    # OPEN (returns True) so the sweep still runs, unthrottled but alive. No
    # fake_redis here — get_redis().set raises, which the helper swallows.
    import app.services.task_redis as task_redis

    def _boom():
        raise RuntimeError("redis down")

    monkeypatch.setattr(task_redis, "get_redis", _boom)
    with freeze(NOW):
        assert tr._claim_profile_sweep() is True


