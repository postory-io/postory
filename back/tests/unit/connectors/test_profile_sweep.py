"""The periodic profile sweep: who it touches, how often, and how it fails.

Two halves of one story, over `app/services/profile_refresh.py` +
`app/services/token_refresh.py`:

1. Gating — X is never swept; the Meta networks and LinkedIn skip by cadence. These exercise the
   pure decision helpers and the refresher registry — they do NOT call
   refresh_all_profiles(), which queries the shared dev DB and would sweep real
   connections (see the warning in test_x_token_revoked).

2. Mid-deploy schema mismatch — a deploy can bring the new image up BEFORE
   running `alembic upgrade`, so for a few seconds the new ORM model
   SELECTs columns the DB doesn't have yet -> UndefinedColumn (a ProgrammingError).
   That transient must not page us, and it must not burn the sweep's Redis claim.
   These stub SessionLocal, so no query reaches the shared dev DB.
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import ProgrammingError

from app.services import profile_refresh as pr
from app.services import token_refresh as tr
from tests.support.time import NOW


def _conn(platform, refreshed_at, avatar=None):
    return SimpleNamespace(platform=platform, profile_refreshed_at=refreshed_at, platform_avatar_url=avatar)


def _oe(when):
    return f"https://scontent.cdninstagram.com/v/a.jpg?oe={int(when.timestamp()):X}"


# --------------------------------------------------------------------------- #
# Sweep gating
# --------------------------------------------------------------------------- #
def test_x_excluded_from_sweep_registry():
    # X must not be refreshed by the periodic sweep at all (billable, no expiry).
    assert "x" not in pr._REFRESHERS
    assert set(pr._REFRESHERS) == {"threads", "instagram", "facebook", "linkedin"}


def test_never_refreshed_is_due():
    assert pr._within_cadence(_conn("threads", None), NOW) is False


def test_recently_refreshed_is_skipped():
    recent = NOW - timedelta(days=5)  # < 30d cadence
    assert pr._within_cadence(_conn("threads", recent), NOW) is True
    assert pr._within_cadence(_conn("linkedin", recent), NOW) is True


def test_stale_refresh_is_due():
    stale = NOW - timedelta(days=31)  # > 30d cadence
    assert pr._within_cadence(_conn("threads", stale), NOW) is False


@pytest.mark.parametrize("platform", ["threads", "instagram", "facebook"])
def test_a_meta_avatar_is_due_by_its_own_link_expiry(platform):
    """A signed Meta avatar lives ~4.4 days: due once it dies within a day, whatever the cadence."""
    recent = NOW - timedelta(days=3)
    assert pr._within_cadence(_conn(platform, recent, _oe(NOW + timedelta(days=2))), NOW) is True
    assert pr._within_cadence(_conn(platform, recent, _oe(NOW + timedelta(hours=10))), NOW) is False
    assert pr._within_cadence(_conn(platform, recent, _oe(NOW - timedelta(days=1))), NOW) is False
    # An unsigned avatar keeps the monthly cadence.
    assert pr._within_cadence(_conn(platform, recent, "https://example.com/a.jpg"), NOW) is True


@pytest.mark.parametrize("outcome, refreshed", [("fresh", True), ("failed", False), ("token_expired", False)])
def test_a_meta_refresh_is_the_channel_refresh_profile_read(monkeypatch, outcome, refreshed):
    from app.services.x_data import refresh_profile

    conn, db, seen = _conn("instagram", None), object(), []

    async def read(session, connection, posts_outcome):
        seen.append((session, connection))
        return outcome

    monkeypatch.setattr(pr, "object_session", lambda _conn: db)
    monkeypatch.setattr(refresh_profile, "read_profile", read)
    assert asyncio.run(pr._refresh_meta(conn)) is refreshed
    assert seen == [(db, conn)]


def test_unknown_platform_never_skipped_by_cadence():
    assert pr._within_cadence(_conn("x", NOW), NOW) is False


def test_active_user_window_is_seven_days():
    assert pr.ACTIVE_USER_WINDOW_DAYS == 7


# --------------------------------------------------------------------------- #
# Mid-deploy schema mismatch
# --------------------------------------------------------------------------- #
class _ExplodingSession:
    """Session whose first query raises like a mid-deploy schema mismatch."""

    def __init__(self):
        self.rolled_back = False
        self.closed = False

    def query(self, *_a, **_kw):
        raise ProgrammingError("SELECT ...", {}, Exception("column ... does not exist"))

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def test_sweep_swallows_mid_deploy_schema_mismatch(monkeypatch, caplog):
    session = _ExplodingSession()
    monkeypatch.setattr(pr, "SessionLocal", lambda: session)

    with caplog.at_level("WARNING"):
        completed = asyncio.run(pr.refresh_all_profiles())

    # Reported as "did not run" so the caller can retry, not as a crash.
    assert completed is False
    assert session.rolled_back is True
    assert session.closed is True
    # Warning, not exception -> stays out of product analytics error tracking.
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_sweep_reports_completion_on_success(monkeypatch):
    class _EmptySession:
        def query(self, *_a, **_kw):
            return SimpleNamespace(
                join=lambda *a, **k: SimpleNamespace(
                    filter=lambda *a, **k: SimpleNamespace(all=lambda: [])
                )
            )

        def close(self):
            pass

    monkeypatch.setattr(pr, "SessionLocal", _EmptySession)
    assert asyncio.run(pr.refresh_all_profiles()) is True


def test_failed_sweep_releases_its_claim(monkeypatch):
    """A sweep that never ran must not hold the 6h debounce key."""
    deleted = []

    class _FakeRedis:
        def delete(self, key):
            deleted.append(key)

    monkeypatch.setattr(
        "app.services.task_redis.get_redis", lambda: _FakeRedis(), raising=False
    )
    tr._release_profile_sweep()
    assert deleted == [tr._PROFILE_SWEEP_KEY]


def test_release_survives_redis_outage(monkeypatch):
    def _boom():
        raise RuntimeError("redis down")

    monkeypatch.setattr("app.services.task_redis.get_redis", _boom, raising=False)
    tr._release_profile_sweep()  # must not raise
