"""`GET /publish-tasks/status` must not leak a peer's Redis result.

`publish:result:{task_id}` is a GLOBAL Redis key with no user scoping, and the caller
supplies the task ids. The route only reads the key for ids the caller owns — its durable
`PublishTask` rows plus its `publish:user:{id}` active set. A cross-tenant caller who
guesses or replays another user's celery task id must get nothing back.

`user` (A) owns the task; `second_user` (B) is the attacker. B is never the admin. The
owner-side test is the mandatory guard against a false green: it proves the result really
is retrievable, so the attacker's empty response reflects the ownership gate and not a
stale key / TTL / serialisation accident.
"""

from __future__ import annotations

import uuid

from tests.factories import auth_headers
from tests.support.fakes.redis import fake_redis  # noqa: F401 - pytest fixture

STATUS = "/api/publish-tasks/status"

_RESULT = {
    "status": "completed",
    "platform": "x",
    "permalink": "https://x.com/owner/status/1",
    "error": None,
    "is_auth_error": False,
}


def _seed_owner_result(owner) -> str:
    """Store a publish result and register it in the owner's active set."""
    from app.services.task_redis import set_publish_result, try_acquire_publish_task

    task_id = str(uuid.uuid4())
    set_publish_result(task_id, _RESULT)
    assert try_acquire_publish_task(str(owner.id), task_id) is True
    return task_id


def test_status_does_not_leak_a_peer_task_result(
    client, db, user, second_user, fake_redis
):
    task_id = _seed_owner_result(user)

    resp = client.get(
        f"{STATUS}?task_ids={task_id}", headers=auth_headers(second_user)
    )

    assert resp.status_code == 200, resp.text
    tasks = resp.json()["tasks"]
    assert [t["task_id"] for t in tasks] == [], "peer leaked A's publish result (B26)"


def test_status_returns_the_result_to_its_owner(
    client, db, user, as_user, fake_redis
):
    task_id = _seed_owner_result(user)

    resp = client.get(f"{STATUS}?task_ids={task_id}", headers=as_user)

    assert resp.status_code == 200, resp.text
    tasks = resp.json()["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["task_id"] == task_id
    assert tasks[0]["status"] == "completed"
    assert tasks[0]["permalink"] == "https://x.com/owner/status/1"
