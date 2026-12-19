"""``publish_draft`` on a thread whose next part waits.

The call returns once part 1 is live — it never holds the tool call for a
delay of minutes or hours — and says what is still to go and about when, so
the model reports a started thread, not a finished one, and never re-publishes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.publish_task import PublishTask
from tests.factories import make_post, make_post_segment
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401  (fixture imports)


@pytest.fixture()
def first_part_live(db, monkeypatch) -> dict:
    """On the first poll, the worker has sent part 1 and set the cursor."""
    from app.mcp import publish_outcome

    state: dict = {}
    real_poll = publish_outcome._row_status

    def poll(caller, task_id):
        if state:
            db.query(PublishTask).filter(PublishTask.id == task_id).update(
                dict(state), synchronize_session=False
            )
            db.commit()
            state.clear()
        return real_poll(caller, task_id)

    monkeypatch.setattr(publish_outcome, "_row_status", poll)
    monkeypatch.setattr(publish_outcome, "MAX_WAIT_S", 5.0)
    monkeypatch.setattr(publish_outcome, "POLL_INTERVAL_S", 0.01)
    return state


@pytest.mark.db
async def test_publish_now_returns_when_part_one_is_live_with_the_rest_and_their_times(
    db, fake_redis, solo, dispatched, first_part_live
):
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, connection, _grant = solo
    post = make_post(db, user, content="one", is_thread=True)
    make_post_segment(db, post, position=1, content="two", delay_seconds=600)
    post.first_comment = "link"
    post.first_comment_delay_seconds = 120
    db.commit()

    priced = await preflight_publish(post_id=str(post.id))
    assert priced["ok"] is True, priced["issues"]
    at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=600)
    first_part_live.update(
        status="publishing", next_part_at=at, published_part_count=1,
        platform_post_ids=["111"], platform_post_id="111",
        platform_post_url="https://x.com/me/status/111",
    )

    body = await publish_draft(post_id=str(post.id), confirmation_token=priced["confirmation_token"])

    assert body["status"] == "waiting"
    assert body["permalink"] == "https://x.com/me/status/111"
    assert body["platform_post_ids"] == ["111"]
    assert body["published_part_count"] == 1 and body["part_count"] == 3
    assert body["next_part_at"] == at.isoformat()
    assert body["remaining_parts"] == [
        {"n": 2, "kind": "thread", "at": at.isoformat()},
        {"n": 3, "kind": "comment", "at": (at + timedelta(seconds=120)).isoformat()},
    ]
    assert "credits" not in body  # charged when the thread finishes
    assert len(dispatched) == 1
    row = db.get(PublishTask, body["task_id"])
    assert [p.get("delay_seconds") for p in row.resolved_parts] == [None, 600, 120]


@pytest.mark.db
async def test_a_network_still_processing_an_upload_is_not_reported_live(
    db, fake_redis, solo, dispatched, first_part_live, monkeypatch
):
    """An async upload (YouTube) parks on the part cursor with nothing out yet: the answer says in progress,
    never "part 1 is live"."""
    from app.mcp import publish_outcome
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user, content="one")
    db.commit()
    monkeypatch.setattr(publish_outcome, "MAX_WAIT_S", 0.2)

    priced = await preflight_publish(post_id=str(post.id))
    first_part_live.update(
        status="publishing", next_part_at=datetime.now(timezone.utc) + timedelta(seconds=15),
        published_part_count=0,
    )

    body = await publish_draft(post_id=str(post.id), confirmation_token=priced["confirmation_token"])

    assert body["status"] == "publishing"
    assert "remaining_parts" not in body and not body.get("permalink")
    assert body["note"] == publish_outcome.PENDING_NOTE and body["hint_id"] == "publish_pending"
