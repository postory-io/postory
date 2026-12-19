"""Time-travel: OAuth token-refresh windows.

Two pre-expiry windows decide whether a social token is refreshed inline before an API call:

  * Threads / LinkedIn use ``_in_refresh_window`` — a 7-day pre-expiry band ``(now, expiry]``.
  * X uses a 15-minute buffer inside ``ensure_x_token_fresh``: the FAST path returns immediately
    (no refresh, no lock, no DB) while the token still has more than ``X_REFRESH_BUFFER_SECONDS``
    of runway, so a multi-part thread or a minutes-long video FINALIZE never crosses expiry mid-post.

Both windows are half-open in a way that matters: an already-expired token is NOT "in the refresh
window" (it needs a different, terminal path), and the exact buffer instant must not be treated as
"still fresh". These are pure/near-pure decisions, tested with in-memory connection stand-ins; the
DB-and-lock slow path is covered separately in the integration suite.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.token_refresh import (
    REFRESH_THRESHOLD_DAYS,
    X_REFRESH_BUFFER_SECONDS,
    _in_refresh_window,
    ensure_x_token_fresh,
)
from tests.support.time import NOW, freeze

UTC = timezone.utc
_BUFFER = timedelta(seconds=X_REFRESH_BUFFER_SECONDS)  # 15 minutes


class _ExplodingDB:
    """Any attribute access is a test failure — proves the fast path never
    touches the session (no lock, no refresh, no commit)."""

    def __getattr__(self, name):  # pragma: no cover - only hit on a real bug
        raise AssertionError(f"fast path unexpectedly used the DB session (.{name})")


# --------------------------------------------------------------------------- #
# _in_refresh_window — the 7-day Threads/LinkedIn band.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "expires_at,expected",
    [
        # Comfortably outside the band — plenty of runway, no refresh.
        (NOW + timedelta(days=REFRESH_THRESHOLD_DAYS, seconds=1), False),
        # Exactly at the 7-day threshold — inclusive upper bound, refresh.
        (NOW + timedelta(days=REFRESH_THRESHOLD_DAYS), True),
        # Inside the band.
        (NOW + timedelta(days=1), True),
        # One second before expiry — still valid, still refreshable.
        (NOW + timedelta(seconds=1), True),
        # Exactly now — `now < expiry` is false, so NOT in the window: an expired
        # token takes the terminal path, not a refresh.
        (NOW, False),
        # Already expired.
        (NOW - timedelta(seconds=1), False),
    ],
)
def test_in_refresh_window_boundaries(expires_at, expected):
    conn = SimpleNamespace(token_expires_at=expires_at)
    assert _in_refresh_window(conn, NOW) is expected


def test_in_refresh_window_is_false_when_no_expiry_recorded():
    # Legacy rows with no expiry can't be reasoned about — never treated as "in
    # the window", so they're left for the API call to surface a dead token.
    conn = SimpleNamespace(token_expires_at=None)
    assert _in_refresh_window(conn, NOW) is False


# --------------------------------------------------------------------------- #
# ensure_x_token_fresh — the 15-minute fast-path buffer (no DB touch).
# --------------------------------------------------------------------------- #
def _x_conn(**overrides) -> SimpleNamespace:
    base = dict(
        auth_version="oauth2",
        access_token="tok",
        refresh_token="rtok",
        token_status="valid",
        token_expires_at=NOW + timedelta(hours=2),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


async def test_fast_path_returns_true_just_outside_the_buffer():
    # expiry − 15:01 => 16m01s of runway, strictly more than the 15-min buffer,
    # so the fast path returns True and never opens the DB session.
    conn = _x_conn(token_expires_at=NOW + _BUFFER + timedelta(seconds=1))
    with freeze(NOW):
        assert await ensure_x_token_fresh(conn, _ExplodingDB()) is True


async def test_legacy_oauth1_connection_is_a_noop():
    # OAuth 1.0a rows never expire and are gated elsewhere; this must not refresh
    # them or touch the DB even with a null expiry that would otherwise fall
    # through to the slow path.
    conn = _x_conn(auth_version="oauth1a", token_expires_at=None)
    with freeze(NOW):
        assert await ensure_x_token_fresh(conn, _ExplodingDB()) is True


async def test_missing_access_token_is_dead_without_touching_db():
    conn = _x_conn(access_token=None)
    with freeze(NOW):
        assert await ensure_x_token_fresh(conn, _ExplodingDB()) is False


async def test_refresh_failed_status_short_circuits_without_touching_db():
    # A terminal refresh_failed row must not re-enter the refresh path on every
    # call — it short-circuits to False so the UI keeps prompting reconnection.
    conn = _x_conn(token_status="refresh_failed")
    with freeze(NOW):
        assert await ensure_x_token_fresh(conn, _ExplodingDB()) is False


async def test_no_refresh_token_trusts_the_access_token_without_db():
    # offline.access should always yield a refresh token; when one is absent we
    # trust the access token and let the API surface a 401, without a DB round-trip.
    conn = _x_conn(refresh_token=None)
    with freeze(NOW):
        assert await ensure_x_token_fresh(conn, _ExplodingDB()) is True
