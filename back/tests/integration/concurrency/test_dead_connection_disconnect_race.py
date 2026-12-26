"""The scheduler's dead-account pass beside a disconnect of that account, on two real
backends: the pass never waits on the connection a disconnect is deleting, never
takes the rows first (the delete cascades to them: a deadlock), and fails nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from tests.factories import make_post, make_scheduled_post, make_threads_connection
from tests.support.concurrency import RACE_MARKS, committed_user, real_session_local, second_session

pytestmark = RACE_MARKS


def test_a_disconnect_in_flight_is_left_alone_and_never_waited_for(monkeypatch):
    from app.services.dead_connection_deliveries import fail_due_deliveries_on_dead_connections

    alerts: list = []
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_dead_connection_deliveries",
        lambda *_a, **kw: alerts.append(kw["count"]),
    )
    now = datetime.now(timezone.utc)
    with real_session_local(), committed_user() as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_threads_connection(seed, owner, token_status="expired")
            post = make_post(seed, owner, status="scheduled")
            row = make_scheduled_post(
                seed, owner, post, conn, scheduled_at=now - timedelta(minutes=5), status="pending", mode="auto",
            )
            seed.commit()
            conn_id, row_id = conn.id, row.id

        with second_session() as web, second_session() as beat:
            web.execute(text("SELECT id FROM social_connections WHERE id = :id FOR UPDATE"), {"id": conn_id})
            beat.execute(text("SET lock_timeout = '3s'"))  # a wait would raise, never hang the test
            beat.commit()
            assert fail_due_deliveries_on_dead_connections(beat, now) == 0
            assert beat.get(ScheduledPost, row_id).status == "pending"
            beat.rollback()

            web.execute(text("DELETE FROM social_connections WHERE id = :id"), {"id": conn_id})
            # Uncommitted: the scan still sees the account and its row.
            assert fail_due_deliveries_on_dead_connections(beat, now) == 0
            web.commit()
            assert fail_due_deliveries_on_dead_connections(beat, now) == 0
            beat.rollback()

        with second_session() as check:
            assert check.get(SocialConnection, conn_id) is None and check.get(ScheduledPost, row_id) is None
        assert alerts == []
