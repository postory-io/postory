"""`GET /api/publish-tasks/status` answers a delayed thread by its durable row (D01).

Part 1 of a thread with a delay goes live, the worker writes a Redis
``completed`` for its turn and the row stays ``publishing`` with
``next_part_at``. The composer used to hear that ``completed`` and toast
"Published" while part 2 was still waiting.
"""

import uuid
from datetime import datetime, timedelta, timezone

from starlette.testclient import TestClient
from sqlalchemy.orm import Session

from app.services.publish import views as publish_views
from tests.factories import auth_headers, make_publish_task, make_user


def _status(client, user, monkeypatch, results, **query):
    monkeypatch.setattr(publish_views, "get_user_publish_tasks", lambda *_args: set())
    monkeypatch.setattr(publish_views, "get_publish_result", lambda task_id: results.get(task_id))
    qs = "&".join(f"{key}={value}" for key, value in query.items())
    response = client.get(f"/api/publish-tasks/status?{qs}", headers=auth_headers(user))
    assert response.status_code == 200
    return {item["task_id"]: item for item in response.json()["tasks"]}


def _first_turn(task_id):
    return {task_id: {
        "status": "completed", "platform": "x",
        "permalink": "https://x.com/u/status/1", "platform_post_id": "1",
    }}


def test_a_waiting_thread_is_processing_with_its_progress_and_next_part(
    client: TestClient, db: Session, monkeypatch
):
    user = make_user(db)
    batch_id = uuid.uuid4()
    next_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    make_publish_task(
        db, user, status="publishing", batch_id=batch_id, celery_task_id="t-wait",
        published_part_count=1, resolved_parts=[{"text": "a"}, {"text": "b"}],
        next_part_at=next_at, platform_post_url="https://x.com/u/status/1",
    )
    db.flush()

    by_batch = _status(client, user, monkeypatch, _first_turn("t-wait"), batch_id=batch_id)
    by_ids = _status(client, user, monkeypatch, _first_turn("t-wait"), task_ids="t-wait")

    for tasks in (by_batch, by_ids):
        task = tasks["t-wait"]
        assert task["status"] == "processing"
        assert (task["published_part_count"], task["part_count"]) == (1, 2)
        assert datetime.fromisoformat(task["next_part_at"]) == next_at
        assert task["error"] is None


def test_a_claimed_continuation_is_still_processing(
    client: TestClient, db: Session, monkeypatch
):
    """The continuation cleared the cursor and is sending part 2; part 1's
    Redis ``completed`` (five-minute TTL) still sits under the row's task id."""
    user = make_user(db)
    make_publish_task(
        db, user, status="publishing", celery_task_id="t-cont",
        published_part_count=1, resolved_parts=[{"text": "a"}, {"text": "b"}],
        continuation_claimed_at=datetime.now(timezone.utc),
    )
    db.flush()

    task = _status(client, user, monkeypatch, _first_turn("t-cont"), task_ids="t-cont")["t-cont"]

    assert task["status"] == "processing"
    assert task["next_part_at"] is None


def test_a_continuation_that_failed_is_failed_though_part_one_said_completed(
    client: TestClient, db: Session, monkeypatch
):
    """Part 2's failure lands under the continuation's own Celery id; the row
    is the record of the chain."""
    user = make_user(db)
    make_publish_task(
        db, user, status="failed", celery_task_id="t-fail",
        failure_code="retries_exhausted", last_error="boom",
        published_part_count=1, resolved_parts=[{"text": "a"}, {"text": "b"}],
    )
    db.flush()

    task = _status(client, user, monkeypatch, _first_turn("t-fail"), task_ids="t-fail")["t-fail"]

    assert task["status"] == "failed"
    assert task["failure_code"] == "retries_exhausted"
    assert (task["published_part_count"], task["part_count"]) == (1, 2)


def test_redis_still_answers_a_finished_or_just_failed_delivery(
    client: TestClient, db: Session, monkeypatch
):
    user = make_user(db)
    make_publish_task(
        db, user, status="success", celery_task_id="t-done",
        platform_post_url="https://x.com/u/status/9",
    )
    # Failure writes Redis first and the row a moment later.
    make_publish_task(db, user, status="publishing", celery_task_id="t-failing")
    db.flush()
    results = {
        "t-done": {"status": "completed", "platform": "x", "permalink": "https://x.com/u/status/9"},
        "t-failing": {
            "status": "failed", "platform": "x", "failure_code": "auth", "is_auth_error": True,
        },
    }

    tasks = _status(client, user, monkeypatch, results, task_ids="t-done,t-failing")

    assert tasks["t-done"]["status"] == "completed"
    assert tasks["t-done"]["next_part_at"] is None
    assert tasks["t-failing"]["status"] == "failed"
    assert tasks["t-failing"]["is_auth_error"] is True
