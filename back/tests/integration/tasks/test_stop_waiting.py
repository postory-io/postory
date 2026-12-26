"""What of a post still waits is stopped from the web, and by a cancel in the chat."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.models.post import Post
from tests.factories import auth_headers, make_connection, make_post, make_publish_task, make_user
from tests.integration.tasks._chain_support import (  # noqa: F401  (fixture import)
    PublishTask,
    ScheduledPost,
    direct_row,
    fresh,
    plain_snapshot,
    run_direct,
    run_scheduled,
    scheduled_row,
    thread_post,
    tick,
    x,
)

pytestmark = pytest.mark.db


def _thread(db, x, kind):
    post = thread_post(db, x, delays=(60,), comment=None)
    if kind == "direct":
        row = direct_row(db, x, post, plain_snapshot("part 1", "part 2", delays=[None, 60]))
        run_direct(x, post, row)
    else:
        row = scheduled_row(db, x, post)
        run_scheduled(row)
    db.expire_all()  # the publisher wrote it on its own session
    return post, row


@pytest.mark.parametrize("kind", ["direct", "scheduled"])
def test_a_threads_waiting_part_is_listed_and_stopped_from_its_post(db, x, client, kind):
    post, row = _thread(db, x, kind)
    client.headers.update(auth_headers(x.user))
    [face] = client.get(f"/api/posts/{post.id}/waiting-deliveries").json()["waiting"]
    assert (face["delivery_id"], face["what"], face["published_parts"]) == (str(row.id), "part", 1)
    assert face["next_part_at"]

    body = client.post(f"/api/posts/{post.id}/stop-waiting", json={"delivery_ids": [str(row.id)]}).json()
    assert [f["delivery_id"] for f in body["stopped"]] == [str(row.id)] and body["sending"] == []
    row = fresh(db, row)
    assert row.status == ("success" if kind == "direct" else "published") and row.platform_post_ids == ["t1"]
    assert db.get(Post, post.id).status == "archived"  # part 1 is live: never a draft to publish again
    assert tick()["dispatched"] == 0 and len(x.calls) == 1
    assert client.get(f"/api/posts/{post.id}/waiting-deliveries").json() == {"waiting": []}
    assert client.post(f"/api/posts/{post.id}/stop-waiting", json={}).json() == {"stopped": [], "sending": []}


def test_another_users_post_shows_and_stops_nothing(db, x, client):
    post, row = _thread(db, x, "direct")
    other = make_user(db)
    db.commit()
    client.headers.update(auth_headers(other))
    assert client.get(f"/api/posts/{post.id}/waiting-deliveries").json() == {"waiting": []}
    assert client.post(f"/api/posts/{post.id}/stop-waiting", json={}).json()["stopped"] == []
    assert fresh(db, row).status == "publishing"


def _upload(db, user, conn, post, **state):
    return make_publish_task(
        db, user, post=post, connection=conn, platform="youtube", status="publishing",
        next_part_at=datetime.now(timezone.utc), confirmed_settings={"youtube_state": state},
    )


def test_an_upload_is_stopped_only_before_youtube_holds_it_and_is_no_failure(db, client):
    from app.services.delivery_supersede import live_task_failure_clause
    from app.services.sessions.board_view import read_board

    user = make_user(db)
    yt = make_connection(db, user, platform="youtube")
    post, held = make_post(db, user), make_post(db, user)
    row = _upload(db, user, yt, post, phase="waiting", wait="daily_limit", wait_until=9e9)
    _upload(db, user, yt, held, phase="uploading", session_uri="s", size=10, offset=4, started_at=1.0)
    db.commit()
    client.headers.update(auth_headers(user))

    assert client.get(f"/api/posts/{held.id}/waiting-deliveries").json() == {"waiting": []}
    board = {"_user_id": str(user.id), "posts": [{"id": "p1", "saved_draft_id": str(post.id)}]}
    placed = read_board(board)["placements"]["p1"]
    assert placed["state"] == "publishing" and placed["stoppable"] == {str(yt.id): str(post.id)}
    [face] = client.post(f"/api/posts/{post.id}/stop-waiting", json={}).json()["stopped"]
    assert face["what"] == "upload" and face["network"] == "youtube"
    row = fresh(db, row)
    assert (row.status, row.failure_code) == ("failed", "cancelled")
    assert db.query(PublishTask).filter(PublishTask.id == row.id, live_task_failure_clause()).first() is None
    assert db.get(Post, post.id).status == "draft"
    assert read_board(board)["placements"]["p1"]["state"] == "draft_saved"


def test_the_chats_cancel_stops_what_waits_and_says_what_is_live(db, x):
    from app.agents.graph.pipeline.schedule_ops import run_plan
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan
    from app.agents.graph.schedule_finalize import result_line

    post, row = _thread(db, x, "scheduled")
    state = {"posts": [{"id": "p1", "post": "part 1", "saved_draft_id": str(post.id)}], "_user_id": str(x.user.id)}
    [result], _ = run_plan(str(x.user.id), state, SchedulePlan(operations=[ScheduleOp(action="cancel", position=1)]))
    assert result["ok"] and result["code"] == "rest_stopped"
    assert fresh(db, row).status == "published" and tick()["dispatched"] == 0
    line = result_line(state, result, False)
    assert "the parts already live stay" in line and "X" in line
