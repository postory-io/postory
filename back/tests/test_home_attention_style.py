"""``GET /api/home/attention`` — the 30-day style reminder.

A row per account whose style profile the writer follows ("Write in my style"
on, enough posts) and that was last built over 30 days ago; the switch off,
a fresh or never-built profile, too few posts, LinkedIn or a reconnect-needing
account show none. Real router, real DB session, rolled back at teardown.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services import plan_limits
from app.services.home_dashboard.style import STALE_STYLE_DAYS
from app.services.x_data.voice import VOICE_MIN_POSTS
from tests.factories import auth_headers, grant_channels, make_threads_connection, make_x_connection
from tests.factories.connections import make_bluesky_connection
from tests.factories.x_archive import make_x_imported_post
from tests.support.assertions import assert_status

ATTENTION = "/api/home/attention"
NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=STALE_STYLE_DAYS + 5)


@pytest.fixture(autouse=True)
def _every_account_has_a_slot(monkeypatch):
    """Free holds one account; the second would read "paused by the plan"."""
    monkeypatch.setattr(plan_limits, "suspended_connection_ids", lambda *a, **k: set())


def _get(client, user, **params):
    resp = client.get(ATTENTION, headers=auth_headers(user), params=params or None)
    assert_status(resp, 200)
    return resp.json()


def _keys(body):
    return {item["key"]: item["count"] for item in body["attention"]}


def _with_posts(db, user, conn, n: int = VOICE_MIN_POSTS):
    for i in range(n):
        make_x_imported_post(db, user, conn, text=f"post {i}")
    return conn


def test_an_old_style_with_the_switch_on_is_one_row_per_account(client, db, user):
    grant_channels(db, user)
    old = _with_posts(db, user, make_x_connection(
        db, user, platform_username="oldstyle", platform_user_id="o-pid", voice_refreshed_at=OLD,
    ))
    _with_posts(db, user, make_threads_connection(
        db, user, platform_username="fresh", voice_refreshed_at=NOW - timedelta(days=2),
    ))

    body = _get(client, user)

    assert _keys(body) == {"stale_style": 1}
    [row] = body["stale_styles"]
    assert (row["connection_id"], row["handle"], row["platform"]) == (str(old.id), "oldstyle", "x")
    assert row["refreshed_at"].startswith(OLD.date().isoformat())


def test_no_row_when_the_switch_is_off_never_built_or_too_few_posts(client, db, user):
    _with_posts(db, user, make_x_connection(
        db, user, platform_user_id="off-pid", voice_refreshed_at=OLD, voice_matching_enabled=False,
    ))
    _with_posts(db, user, make_threads_connection(db, user, voice_refreshed_at=None))
    _with_posts(db, user, make_bluesky_connection(db, user, voice_refreshed_at=OLD), n=VOICE_MIN_POSTS - 1)

    body = _get(client, user)

    assert "stale_style" not in _keys(body)
    assert body["stale_styles"] == []


def test_a_reconnect_needing_account_shows_its_reconnect_row_instead(client, db, user):
    _with_posts(db, user, make_threads_connection(db, user, voice_refreshed_at=OLD, token_status="revoked"))

    body = _get(client, user)

    assert _keys(body) == {"reconnect": 1}
    assert body["stale_styles"] == []


def test_connection_id_scopes_the_rows(client, db, user):
    grant_channels(db, user)
    a = _with_posts(db, user, make_x_connection(db, user, platform_user_id="a-pid", voice_refreshed_at=OLD))
    b = _with_posts(db, user, make_threads_connection(db, user, voice_refreshed_at=OLD))

    assert _keys(_get(client, user)) == {"stale_style": 2}
    on_b = _get(client, user, connection_id=str(b.id))
    assert [r["connection_id"] for r in on_b["stale_styles"]] == [str(b.id)]
    assert _keys(on_b) == {"stale_style": 1}
    assert a.id != b.id
