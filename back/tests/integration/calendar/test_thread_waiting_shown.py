"""A Publish now thread waiting between parts is shown, not kept in a toast.

Its post's card, the posts list, the calendar and the chat's board read how far it got and
when the next part goes (``publish/waiting.next_part``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.publish.waiting import next_part
from app.services.sessions.board_view import read_board
from tests.factories import make_post, make_publish_task
from tests.factories.connections import make_connection

pytestmark = pytest.mark.db


@pytest.fixture
def thread(db, user):
    """Out on X whole; on Threads part 1 of 2, part 2 in ten minutes."""
    x = make_connection(db, user, platform="x")
    threads = make_connection(db, user, platform="threads")
    post = make_post(db, user, status="draft", content="two parts")
    started = datetime.now(timezone.utc) - timedelta(minutes=5)
    at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=10)
    make_publish_task(db, user, post=post, connection=x, status="success", celery_task_id="t-x",
                      resolved_parts=["one", "two"], published_part_count=2, created_at=started,
                      completed_at=started + timedelta(minutes=1))
    waiting = make_publish_task(db, user, post=post, connection=threads, platform="threads", status="publishing",
                                celery_task_id="t-th", resolved_parts=["one", "two"], published_part_count=1,
                                next_part_at=at, created_at=started)
    db.commit()
    return post, waiting, x, threads, at


def test_next_part_is_only_a_thread_part_way_out(thread):
    _post, row, _x, _threads, at = thread
    assert next_part(row).model_dump() == {"published": 1, "parts": 2, "at": at}
    # An upload parked on the same cursor, nothing live yet: its stage words it.
    row.published_part_count = 0
    assert next_part(row) is None
    row.published_part_count, row.cancel_requested_at = 1, at
    assert next_part(row) is None
    row.cancel_requested_at, row.next_part_at = None, None
    assert next_part(row) is None


def test_the_list_and_the_calendar_show_it_going_out(client, as_user, thread):
    post, row, _x, threads, at = thread
    posts = client.get("/api/posts", params={"status": "draft"}, headers=as_user).json()["posts"]
    going = next(p for p in posts if p["id"] == str(post.id))["publishing_deliveries"]
    assert [(g["id"], g["social_connection_id"], g["next_part"]["published"], g["next_part"]["parts"]) for g in going] == [
        (str(row.id), str(threads.id), 1, 2)]
    assert datetime.fromisoformat(going[0]["next_part"]["at"]) == at

    window = {"kind": "direct", "date_from": (at - timedelta(days=1)).isoformat(), "date_to": (at + timedelta(days=1)).isoformat()}
    url = "/api/v1/calendar/history/publications"
    shown = [p["direct"] for p in client.get(url, params={**window, "publishing": True}, headers=as_user).json()["publications"]]
    assert {(d["id"] == str(row.id), d["publishing"], (d["next_part"] or {}).get("published")) for d in shown} == {
        (True, True, 1), (False, False, None)}
    # Published (History) asks for what went out alone.
    only_out = client.get(url, params=window, headers=as_user).json()["publications"]
    assert [p["direct"]["publishing"] for p in only_out] == [False]


def test_the_chats_board_names_the_wait_and_each_accounts_publish(user, thread):
    post, _row, x, threads, at = thread
    value = read_board({"_user_id": str(user.id), "posts": [{"id": "p1", "saved_draft_id": str(post.id)}]})["placements"]["p1"]
    assert value["state"] == "publishing"
    assert value["sent"] == {str(x.id): "published", str(threads.id): "publishing"}
    assert list(value["waiting"]) == [str(threads.id)]
    assert datetime.fromisoformat(value["waiting"][str(threads.id)]["at"]) == at
    assert {(p["task_id"], p["connection_id"]) for p in value["publishes"]} == {("t-x", str(x.id)), ("t-th", str(threads.id))}
