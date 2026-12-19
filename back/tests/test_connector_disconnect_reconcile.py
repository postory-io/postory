"""Disconnecting an account must not strand the posts it was delivering.

``scheduled_posts.social_connection_id`` is ON DELETE CASCADE, so the account's
delivery rows disappear the moment the disconnect commits — and nothing
reconciled the parent posts. A single-account scheduled post was left at
``status='scheduled'`` with zero rows: not in Drafts, not in Archive, badge 0, off
the calendar, until the user happened to open the Scheduled tab and trip its
self-heal SQL — and then at a stale ``event_date`` weeks in the past.

Second half: the account's per-post text version survived in
``per_connection_settings``, the composer hydrated it back without checking it
against the live connectors, and every save then failed with 400 "One or more
variant accounts are unavailable" — the post could no longer be saved, scheduled
or published at all.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import text

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.connectors import disconnect_connection
from tests.factories import (
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _sessions_table(db):
    """``_cleanup_session_state`` runs unconditionally, and the ADK `sessions`
    table is created by google-adk at runtime, not by Alembic."""
    db.execute(
        text(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
            "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )
    db.flush()


@pytest.fixture(autouse=True)
def _no_provider_revoke(monkeypatch):
    monkeypatch.setattr(
        "app.services.connector_revoke.revoke_connection", lambda *a, **kw: None
    )


async def _disconnect(db, user, conn) -> None:
    await disconnect_connection(db, user.id, conn.id, BackgroundTasks())


def _post(db, post_id) -> Post:
    db.expire_all()
    return db.query(Post).filter(Post.id == post_id).one()


@pytest.mark.asyncio
async def test_only_row_gone_puts_the_post_back_in_drafts_at_the_dropped_time(db, user):
    conn = make_threads_connection(db, user)
    due_at = NOW + timedelta(days=9)
    post = make_post(
        db, user, status="scheduled", event_date=NOW - timedelta(days=30),
        social_connection_id=conn.id,
    )
    make_scheduled_post(db, user, post, conn, scheduled_at=due_at, status="pending")
    db.commit()

    await _disconnect(db, user, conn)

    fresh = _post(db, post.id)
    assert fresh.status == "draft"
    # Anchored where the delivery was due, not at the weeks-old creation date.
    assert fresh.event_date == due_at


@pytest.mark.asyncio
async def test_earliest_dropped_row_wins_the_anchor(db, user):
    conn = make_threads_connection(db, user)
    early = NOW + timedelta(days=2)
    late = NOW + timedelta(days=20)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id)
    make_scheduled_post(db, user, post, conn, scheduled_at=late, status="pending")
    make_scheduled_post(db, user, post, conn, scheduled_at=early, status="failed")
    db.commit()

    await _disconnect(db, user, conn)

    assert _post(db, post.id).event_date == early


@pytest.mark.asyncio
async def test_sibling_account_keeps_the_post_scheduled(db, user):
    dropped = make_threads_connection(db, user)
    kept = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=dropped.id)
    make_scheduled_post(db, user, post, dropped, scheduled_at=NOW, status="pending")
    survivor = make_scheduled_post(
        db, user, post, kept, scheduled_at=NOW + timedelta(hours=4), status="pending"
    )
    db.commit()

    await _disconnect(db, user, dropped)

    assert _post(db, post.id).status == "scheduled"
    db.expire_all()
    assert (
        db.query(ScheduledPost).filter(ScheduledPost.id == survivor.id).one().status
        == "pending"
    )


@pytest.mark.asyncio
async def test_published_sibling_row_archives_the_post(db, user):
    dropped = make_threads_connection(db, user)
    kept = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=dropped.id)
    make_scheduled_post(db, user, post, dropped, scheduled_at=NOW, status="pending")
    make_scheduled_post(
        db, user, post, kept, scheduled_at=NOW - timedelta(hours=1),
        status="published", published_at=NOW - timedelta(hours=1),
        platform_post_id="live-1",
    )
    db.commit()

    await _disconnect(db, user, dropped)

    assert _post(db, post.id).status == "archived"


@pytest.mark.asyncio
async def test_per_connection_settings_entry_is_dropped_from_editable_posts(db, user):
    """The dead key blocked every later save of a post the user can still edit
    (the composer sends it back and update_post 400'd on it), so it goes — from
    drafts and scheduled posts.

    A published/archived post keeps it: that entry IS the copy that went out to
    that account, and rewriting history to the shared text would be a lie. Saves
    on those are safe anyway — the route drops unowned ids from the payload
    instead of refusing.
    """
    dropped = make_x_connection(db, user, platform_username="gone")
    kept = make_x_connection(db, user, platform_username="stays")
    settings_map = {
        str(dropped.id): {"content_override": "version for the dead account"},
        str(kept.id): {"content_override": "version that must survive"},
    }
    scheduled = make_post(
        db, user, status="scheduled", per_connection_settings=dict(settings_map)
    )
    draft = make_post(
        db, user, status="draft", per_connection_settings=dict(settings_map)
    )
    archived = make_post(
        db, user, status="archived", per_connection_settings=dict(settings_map)
    )
    make_scheduled_post(db, user, scheduled, dropped, scheduled_at=NOW, status="pending")
    db.commit()

    await _disconnect(db, user, dropped)

    for row in (scheduled, draft):
        fresh = _post(db, row.id)
        assert str(dropped.id) not in fresh.per_connection_settings
        assert fresh.per_connection_settings[str(kept.id)] == {
            "content_override": "version that must survive"
        }
    history = _post(db, archived.id)
    assert history.per_connection_settings[str(dropped.id)] == {
        "content_override": "version for the dead account"
    }


@pytest.mark.asyncio
async def test_another_users_post_is_untouched(db, user, second_user):
    dropped = make_x_connection(db, user)
    peer_post = make_post(
        db, second_user, status="draft",
        per_connection_settings={str(dropped.id): {"content_override": "peer copy"}},
    )
    db.commit()

    await _disconnect(db, user, dropped)

    # The scrub is scoped to the owner: a foreign post keyed by the same id (only
    # possible through stale data) is never rewritten by someone else's action.
    assert str(dropped.id) in _post(db, peer_post.id).per_connection_settings
