"""A publish holding the post row and a delivery writer of the same post: no deadlock.

A publish (direct, publish-now, schedule) takes the post row and
then the delivery lock. PATCH (revive, Back-to-Draft cancel), DELETE, Studio's
cancel and the reconnect re-arm took the delivery lock first and wrote the post
row later, so with a publish of the same post in between each waited on the
other: Postgres aborted one of them with a deadlock — a 500 for the user.

Two real backends, sequenced without sleeps: the publisher locks the post row,
the writer runs until Postgres shows it waiting on a lock, then the publisher
asks for the delivery lock. In the one order the writer waits at the post row,
holding nothing the publisher needs, so both finish. In the old one the writer
waited at its post UPDATE while holding the delivery lock — the deadlock.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.schemas.scheduled_post import UpdateScheduledPostRequest
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.support.concurrency import RACE_MARKS, committed_user, real_session_local, second_session

pytestmark = RACE_MARKS


def _revive(s, user, row_id, _conn_id):
    from app.services.scheduled_posts_write import _update_scheduled_post

    when = datetime.now(timezone.utc) + timedelta(minutes=45)
    _update_scheduled_post(row_id, UpdateScheduledPostRequest(scheduled_at=when), user, s)


def _back_to_draft(s, user, row_id, _conn_id):
    from app.services.scheduled_posts_write import _update_scheduled_post

    _update_scheduled_post(
        row_id, UpdateScheduledPostRequest(status="cancelled", return_to_draft=True), user, s
    )


def _delete(s, user, row_id, _conn_id):
    from app.api.routes.scheduled_posts import delete_scheduled_post

    delete_scheduled_post(row_id, user, s)


def _studio_cancel(s, user, row_id, _conn_id):
    from app.services.studio_actions import cancel_delivery

    assert cancel_delivery(s, user, row_id).ok


def _reconnect_rearm(s, user, _row_id, conn_id):
    from app.services.delivery_rearm import rearm_connection_failures

    assert len(rearm_connection_failures(s, user, conn_id)) == 1


# (writer, post status, row status, the post's status after both finish)
CASES = {
    "patch_revive_archived": (_revive, "archived", "cancelled", "scheduled"),
    "patch_back_to_draft": (_back_to_draft, "scheduled", "pending", "draft"),
    "delete_failed": (_delete, "scheduled", "failed", "draft"),
    "studio_cancel": (_studio_cancel, "scheduled", "pending", "draft"),
    "reconnect_rearm": (_reconnect_rearm, "archived", "failed", "scheduled"),
}


def _wait_until_blocked(probe, pid, timeout=10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = probe.execute(
            text("SELECT count(*) FROM pg_locks WHERE pid = :pid AND NOT granted"), {"pid": pid}
        ).scalar()
        probe.rollback()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("the writer never waited on the publisher's post row")


@pytest.mark.parametrize("case", sorted(CASES))
def test_no_deadlock_with_a_publish_of_the_same_post(case):
    from app.services.posts.locking import lock_post
    from app.services.publish.locks import take_delivery_lock

    writer, post_status, row_status, final_status = CASES[case]
    with real_session_local(), committed_user(fund=True) as user:
        with second_session() as seed:
            owner = seed.get(User, user.id)
            conn = make_x_connection(seed, owner, platform_user_id="1", platform_username="me")
            post = make_post(seed, owner, content="the post", status=post_status, social_connection_id=conn.id)
            row = make_scheduled_post(seed, owner, post, conn, status=row_status)
            seed.commit()
            post_id, row_id, conn_id = post.id, row.id, conn.id

        outcome: dict = {}
        started = threading.Event()

        def write():
            with second_session() as s:
                outcome["pid"] = s.execute(text("SELECT pg_backend_pid()")).scalar()
                started.set()
                try:
                    writer(s, s.get(User, user.id), row_id, conn_id)
                    s.commit()
                except Exception as exc:  # noqa: BLE001 — asserted below
                    outcome["error"] = exc

        with second_session() as publisher, second_session() as probe:
            # A publish of the post: its row first (``dispatch_direct_publish``).
            assert lock_post(publisher, user.id, post_id)
            thread = threading.Thread(target=write, daemon=True)
            thread.start()
            assert started.wait(10)
            _wait_until_blocked(probe, outcome["pid"])
            # ... then its delivery lock, while the writer waits.
            publisher.execute(text("SET LOCAL lock_timeout = '10s'"))
            take_delivery_lock(publisher, user.id, post_id, conn_id)
            publisher.commit()
            thread.join(20)
            assert not thread.is_alive(), "the writer never finished"

        assert "error" not in outcome, outcome.get("error")
        with second_session() as check:
            assert check.get(Post, post_id).status == final_status
            kept = check.get(ScheduledPost, row_id)
            if case.startswith("patch_revive") or case == "reconnect_rearm":
                assert kept.status == "pending"
