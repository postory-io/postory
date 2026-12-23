"""Direct publish API contract tests — `/api/publish-tasks/{,batch,status}`.

Mostly the multi-account batch, plus the single-dispatch cases that share its
guard: one active delivery per (post, account), taken under the same advisory
lock.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.services.publish import session_direct as route
# `/batch` is not HTTP either: its body lives in `services/publish/batch.py`, so
# that is where the batch's Celery task and Redis-slot seams are patched. The
# `route` module keeps the ones the single dispatch still reads —
# `publish_post_task` (session-only branch) and `get_user_publish_tasks`.
from app.services.publish import batch as publish_batch
# `/status` and `/failures` are queries, not HTTP: their bodies live in
# `services/publish/views.py`, so the Redis seams are patched there.
from app.services.publish import views as publish_views
from app.services.publish.error_summary import GENERIC_ERROR, public_delivery_error
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import threads_util
from app.tasks.publisher import _finalize_publish_batch

from tests.factories import auth_headers, make_publish_task, make_user
from tests.factories.credits import make_credit_purchase
from tests.support.session_drafts import seed_session_post
from tests.factories.credits import grant_channels


def _fund(db: Session, user: User, *, slots: int = 0) -> None:
    """A bought pack plus ``slots`` permanent account slots.

    Post-sunset the plan allowance is 0 and Free includes one account, so a
    multi-account batch needs both a funded ledger (require_publish_credits
    charges per delivery) and bought slots to keep every connection active.
    """
    from decimal import Decimal


    make_credit_purchase(db, user)
    for _ in range(slots):
        grant_channels(db, user)
    db.flush()


@pytest.fixture()
def batch_db(db: Session) -> Session:
    """Alias for the shared isolated session (kept so this file's tests read unchanged)."""
    return db


@pytest.fixture()
def batch_client(client: TestClient) -> TestClient:
    """Alias for the shared lifespan-free TestClient."""
    return client


def _connect(db: Session, user: User, platform: str) -> SocialConnection:
    suffix = uuid.uuid4().hex[:8]
    connection = SocialConnection(
        id=uuid.uuid4(),
        user_id=user.id,
        platform=platform,
        platform_user_id=f"{platform}-{suffix}",
        platform_username=f"{platform}_{suffix}",
        token_status="valid",
        auth_version="oauth2" if platform == "x" else "atproto_oauth",
    )
    db.add(connection)
    db.flush()
    return connection


def _seed(db: Session):
    # Funded, not admin: `enforcement_active()` short-circuits for admins, which
    # would turn every credit gate on this route into a silent no-op. The pack
    # pays for the deliveries; two bought slots keep all three accounts active.
    user = make_user(db, name="Batch Test")
    _fund(db, user, slots=2)
    connections = [_connect(db, user, platform) for platform in ("x", "threads", "bluesky")]
    post = Post(
        id=uuid.uuid4(),
        user_id=user.id,
        content="Shared version",
        status="draft",
        per_connection_settings={
            str(connections[0].id): {"content_override": "X version"},
            str(connections[2].id): {"content_override": "Bluesky version"},
        },
    )
    db.add(post)
    db.flush()
    return user, connections, post


def test_mixed_root_link_batch_freezes_each_price_and_checks_exact_total(batch_client, batch_db, monkeypatch):
    from app.plans import CREDIT_COST_X_ROOT_LINK_SURCHARGE
    from app.services.publish_credits import publish_cost

    user, connections, post = _seed(batch_db)
    post.per_connection_settings = {str(connections[0].id): {"content_override": "example.pl"}}
    calls = []
    monkeypatch.setattr(publish_batch.publish_post_task, "delay",
                        lambda **kw: calls.append(kw) or SimpleNamespace(id=f"sent-{len(calls)}"))
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    batch_db.commit()
    response = batch_client.post("/api/publish-tasks/batch", headers=auth_headers(user),
        json={"post_id": str(post.id), "connection_ids": [str(c.id) for c in connections]})
    assert response.status_code == 200, response.text
    rows = batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).all()
    costs = {row.platform: row.confirmed_settings["credits_per_delivery"] for row in rows}
    base = publish_cost(user)
    assert costs == {"x": base + CREDIT_COST_X_ROOT_LINK_SURCHARGE, "threads": base, "bluesky": base}
    assert sum(costs.values()) == 3 * base + CREDIT_COST_X_ROOT_LINK_SURCHARGE
    assert len(calls) == 3


def _attach(
    db: Session,
    user: User,
    post: Post,
    media_type: str,
    position: int,
    segment_id: uuid.UUID | None = None,
) -> PostMedia:
    extension = "mp4" if media_type == "video" else "jpg"
    media = PostMedia(
        id=uuid.uuid4(),
        post_id=post.id,
        segment_id=segment_id,
        user_id=user.id,
        r2_key=f"tests/{uuid.uuid4()}.{extension}",
        public_url=f"https://example.invalid/{uuid.uuid4()}.{extension}",
        media_type=media_type,
        # What media upload stores (services/media.py): image/jpeg, never
        # image/jpg — the Threads media check rejects anything else.
        mime_type="video/mp4" if media_type == "video" else "image/jpeg",
        file_size=1024,
        file_name=f"attachment-{position}.{extension}",
        status="uploaded",
        position=position,
    )
    db.add(media)
    db.flush()
    return media


def test_batch_dispatches_effective_copy_per_account(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    calls = []

    def fake_delay(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(calls)}")

    monkeypatch.setattr(publish_batch.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set())

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connection.id) for connection in connections],
        },
    )

    assert response.status_code == 200, response.text
    assert len(response.json()["tasks"]) == 3
    assert [call["text"] for call in calls] == [
        "X version",
        "Shared version",
        "Bluesky version",
    ]
    rows = batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).all()
    assert len(rows) == 3
    assert len({row.batch_id for row in rows}) == 1

    # A partial-success batch archives only after every target is terminal.
    rows[0].status = "success"
    rows[1].status = "failed"
    batch_db.flush()
    _finalize_publish_batch(batch_db, rows[0].batch_id, post.id, user.id)
    batch_db.refresh(post)
    assert post.status == "draft"
    rows[2].status = "success"
    rows[0].platform_post_url = "https://x.com/x_user/status/1"
    batch_db.flush()
    _finalize_publish_batch(batch_db, rows[0].batch_id, post.id, user.id)
    batch_db.refresh(post)
    assert post.status == "archived"

    status_response = batch_client.get(
        f"/api/publish-tasks/status?batch_id={rows[0].batch_id}",
        headers=auth_headers(user),
    )
    assert status_response.status_code == 200
    statuses = status_response.json()["tasks"]
    assert len(statuses) == 3
    assert {item["status"] for item in statuses} == {"completed", "failed"}
    assert any(item.get("permalink") for item in statuses)


def test_batch_dispatches_full_account_specific_parts_and_snapshots_them(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    post.per_connection_settings = {
        str(connections[0].id): {"parts_override": ["X one", "X two"]},
        str(connections[2].id): {
            "parts_override": ["Blue one", "Blue two", "Blue three"]
        },
    }
    batch_db.flush()
    calls = []

    def fake_delay(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=f"multipart-{len(calls)}")

    monkeypatch.setattr(publish_batch.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connection.id) for connection in connections],
        },
    )

    assert response.status_code == 200, response.text
    assert [call["parts"] for call in calls] == [
        ["X one", "X two"],
        ["Shared version"],
        ["Blue one", "Blue two", "Blue three"],
    ]
    rows = (
        batch_db.query(PublishTask)
        .filter(PublishTask.post_id == post.id)
        .order_by(PublishTask.created_at, PublishTask.id)
        .all()
    )
    snapshots = {
        str(row.social_connection_id): [part["text"] for part in row.resolved_parts]
        for row in rows
    }
    assert snapshots[str(connections[0].id)] == ["X one", "X two"]
    assert snapshots[str(connections[1].id)] == ["Shared version"]
    assert snapshots[str(connections[2].id)] == [
        "Blue one",
        "Blue two",
        "Blue three",
    ]


def test_batch_snapshots_per_part_media_for_every_account_from_one_read(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """P14. Canonical per-part media is connection-independent: every destination
    must get the same media snapshot, read once for the whole batch."""
    user, connections, post = _seed(batch_db)
    post.content = "Thread part one"
    post.is_thread = True
    post.per_connection_settings = {
        str(connections[0].id): {"parts_override": ["X one", "X two"]},
    }
    segment = PostSegment(
        id=uuid.uuid4(),
        post_id=post.id,
        user_id=user.id,
        position=1,
        content="Thread part two",
    )
    batch_db.add(segment)
    batch_db.flush()
    first_media = _attach(batch_db, user, post, "image", 0)
    second_media = _attach(batch_db, user, post, "image", 1, segment_id=segment.id)
    batch_db.refresh(post)

    canonical_reads = []
    real_get_thread_parts_media = threads_util.get_thread_parts_media

    def counting_get_thread_parts_media(db, target_post):
        canonical_reads.append(target_post.id)
        return real_get_thread_parts_media(db, target_post)

    monkeypatch.setattr(
        threads_util, "get_thread_parts_media", counting_get_thread_parts_media
    )
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **_kwargs: SimpleNamespace(id=f"media-batch-{uuid.uuid4().hex[:6]}"),
    )
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connections[0].id), str(connections[1].id)],
        },
    )

    assert response.status_code == 200, response.text
    # The media read is hoisted out of the per-connection loop: two destinations,
    # one canonical read (which is itself one query per thread part).
    assert canonical_reads == [post.id]

    rows = batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).all()
    snapshots = {row.social_connection_id: row.resolved_parts for row in rows}
    assert set(snapshots) == {connections[0].id, connections[1].id}
    expected_media = [[str(first_media.id)], [str(second_media.id)]]
    for connection_id, parts in snapshots.items():
        assert [part["media_ids"] for part in parts] == expected_media, connection_id
    # Copy stays per-connection even though the media snapshot is shared.
    assert [part["text"] for part in snapshots[connections[0].id]] == [
        "X one",
        "X two",
    ]
    assert [part["text"] for part in snapshots[connections[1].id]] == [
        "Thread part one",
        "Thread part two",
    ]


def test_batch_queues_more_destinations_than_the_live_redis_window(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user = make_user(batch_db, name="Queued Batch")
    _fund(batch_db, user, slots=5)
    connections = [_connect(batch_db, user, "bluesky") for _ in range(6)]
    post = Post(
        id=uuid.uuid4(),
        user_id=user.id,
        content="Queue this copy",
        status="draft",
    )
    batch_db.add(post)
    batch_db.flush()
    dispatched = []

    def fake_delay(**kwargs):
        dispatched.append(kwargs)
        return SimpleNamespace(id=f"queued-{len(dispatched)}")

    monkeypatch.setattr(publish_batch.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(
        route,
        "get_user_publish_tasks",
        lambda *_args: {"active-1", "active-2", "active-3", "active-4"},
    )
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: False)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connection.id) for connection in connections],
        },
    )

    assert response.status_code == 200, response.text
    assert len(response.json()["tasks"]) == 6
    assert len(dispatched) == 6
    assert (
        batch_db.query(PublishTask)
        .filter(PublishTask.post_id == post.id, PublishTask.status == "pending")
        .count()
        == 6
    )


def test_batch_retry_resumes_failed_row_with_its_original_snapshot_and_cursor(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    failed = make_publish_task(
        batch_db,
        user,
        connection=connections[0],
        platform="x",
        post=post,
        status="failed",
        batch_id=uuid.uuid4(),
        last_error="part two failed",
        resolved_parts=[
            {"text": "Frozen one", "media_ids": []},
            {"text": "Frozen two", "media_ids": []},
        ],
        platform_post_ids=["already-live"],
        published_part_count=1,
    )
    calls = []

    def fake_delay(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id="resumed-task")

    monkeypatch.setattr(publish_batch.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connections[0].id)],
            "retry_task_ids": [str(failed.id)],
        },
    )

    assert response.status_code == 200, response.text
    batch_db.refresh(failed)
    assert batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 1
    assert failed.status == "pending"
    assert failed.published_part_count == 1
    assert failed.platform_post_ids == ["already-live"]
    assert [part["text"] for part in failed.resolved_parts] == [
        "Frozen one",
        "Frozen two",
    ]
    assert calls[0]["publish_task_id"] == str(failed.id)


def test_batch_preflight_is_all_or_nothing(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    post.per_connection_settings = {
        str(connections[1].id): {"content_override": "x" * 501}
    }
    batch_db.flush()
    dispatched = []
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **kwargs: dispatched.append(kwargs),
    )
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set())

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connection.id) for connection in connections],
        },
    )

    assert response.status_code == 400
    assert "Threads text exceeds" in response.text
    assert dispatched == []
    assert batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 0


@pytest.mark.parametrize(
    ("media_types", "expected"),
    [
        (["video", "video"], "X supports at most 1 video"),
        (["image", "video"], "not mixed media"),
    ],
)
def test_batch_rejects_x_media_before_dispatch(
    batch_client: TestClient,
    batch_db: Session,
    monkeypatch,
    media_types,
    expected,
):
    user, connections, post = _seed(batch_db)
    for position, media_type in enumerate(media_types):
        _attach(batch_db, user, post, media_type, position)
    dispatched = []
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **kwargs: dispatched.append(kwargs),
    )

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connections[0].id)],
        },
    )

    assert response.status_code == 400
    assert expected in response.json()["detail"]
    assert dispatched == []
    assert batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 0


@pytest.mark.parametrize("media_types", [["image"] * 4, ["video"]])
def test_batch_keeps_valid_x_media_publishable(
    batch_client: TestClient,
    batch_db: Session,
    monkeypatch,
    media_types,
):
    user, connections, post = _seed(batch_db)
    for position, media_type in enumerate(media_types):
        _attach(batch_db, user, post, media_type, position)
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **_kwargs: SimpleNamespace(id="valid-x-media-task"),
    )
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set())

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(connections[0].id)],
        },
    )

    assert response.status_code == 200, response.text
    assert len(response.json()["tasks"]) == 1


def test_single_direct_publish_rejects_x_media_before_creating_task(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    _attach(batch_db, user, post, "video", 0)
    _attach(batch_db, user, post, "video", 1)
    dispatched = []
    monkeypatch.setattr(
        route.publish_post_task,
        "delay",
        lambda **kwargs: dispatched.append(kwargs),
    )

    response = batch_client.post(
        "/api/publish-tasks/",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_id": str(connections[0].id),
            "text": post.content,
            "platform": "x",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "X supports at most 1 video"
    assert dispatched == []
    assert batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 0


def test_legacy_x_publish_route_rejects_media_before_connector_call(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    _attach(batch_db, user, post, "image", 0)
    _attach(batch_db, user, post, "video", 1)
    called = False

    async def fake_publish_to_x(*_args, **_kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    response = batch_client.post(
        "/api/accounts/x/publish",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_id": str(connections[0].id),
            "text": post.content,
        },
    )

    assert response.status_code == 400
    assert "not mixed media" in response.json()["detail"]
    assert called is False


def test_batch_status_excludes_other_active_publish_tasks(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, connections, post = _seed(batch_db)
    batch_id = uuid.uuid4()
    other_batch_id = uuid.uuid4()
    batch_db.add_all([
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[0].id,
            platform=connections[0].platform,
            batch_id=batch_id,
            celery_task_id="batch-task",
            status="pending",
        ),
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[1].id,
            platform=connections[1].platform,
            batch_id=other_batch_id,
            celery_task_id="other-task",
            status="pending",
        ),
    ])
    batch_db.flush()

    monkeypatch.setattr(
        publish_views,
        "get_user_publish_tasks",
        lambda *_args: {"batch-task", "other-task", "redis-only-task"},
    )
    monkeypatch.setattr(publish_views, "get_publish_result", lambda *_args: None)
    headers = auth_headers(user)

    batch_response = batch_client.get(
        f"/api/publish-tasks/status?batch_id={batch_id}",
        headers=headers,
    )

    assert batch_response.status_code == 200
    assert [item["task_id"] for item in batch_response.json()["tasks"]] == [
        "batch-task"
    ]

    # Calls without batch_id retain the discovery behavior for every active
    # Redis task, including tasks the caller did not explicitly pass.
    unscoped_response = batch_client.get(
        "/api/publish-tasks/status?task_ids=batch-task",
        headers=headers,
    )

    assert unscoped_response.status_code == 200
    assert {item["task_id"] for item in unscoped_response.json()["tasks"]} == {
        "batch-task",
        "other-task",
        "redis-only-task",
    }


def test_status_words_a_failed_task_by_its_code_never_the_raw_exception(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """/ signal 7fbed5: the live poll answered the worker's
    ``str(exception)`` verbatim; it answers the code and its fixed text."""
    user, connections, post = _seed(batch_db)
    raw = "the JSON object must be str, bytes or bytearray, not dict"
    batch_db.add(PublishTask(
        user_id=user.id, post_id=post.id,
        social_connection_id=connections[0].id, platform=connections[0].platform,
        celery_task_id="durable-failed", status="failed",
        last_error=raw, failure_code="retries_exhausted",
        published_part_count=1, resolved_parts=["a", "b"],
    ))
    batch_db.flush()
    results = {"redis-failed": {
        "status": "failed", "error": raw, "platform": "x",
        "failure_code": "retries_exhausted", "published_part_count": 2, "part_count": 3,
    }}
    monkeypatch.setattr(
        publish_views, "get_user_publish_tasks", lambda *_args: {"redis-failed"},
    )
    monkeypatch.setattr(publish_views, "get_publish_result", lambda task_id: results.get(task_id))

    response = batch_client.get(
        "/api/publish-tasks/status?task_ids=durable-failed",
        headers=auth_headers(user),
    )

    assert response.status_code == 200
    assert raw not in response.text
    tasks = {item["task_id"]: item for item in response.json()["tasks"]}
    fixed = public_delivery_error("retries_exhausted", raw, "failed")
    assert tasks["redis-failed"]["failure_code"] == "retries_exhausted"
    assert tasks["redis-failed"]["error"] == fixed
    assert (tasks["redis-failed"]["published_part_count"], tasks["redis-failed"]["part_count"]) == (2, 3)
    assert tasks["durable-failed"]["failure_code"] == "retries_exhausted"
    assert tasks["durable-failed"]["error"] == fixed
    assert (tasks["durable-failed"]["published_part_count"], tasks["durable-failed"]["part_count"]) == (1, 2)


def test_status_names_a_failed_tasks_post_and_its_status(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """The results dialog opens the failed post to edit it, so a
    failed task says which post it was and where that post lives now."""
    user, connections, post = _seed(batch_db)
    batch_db.add(PublishTask(
        user_id=user.id, post_id=post.id,
        social_connection_id=connections[0].id, platform=connections[0].platform,
        celery_task_id="failed-edit", status="failed", failure_code="retries_exhausted",
    ))
    batch_db.flush()
    monkeypatch.setattr(publish_views, "get_user_publish_tasks", lambda *_args: set())
    monkeypatch.setattr(publish_views, "get_publish_result", lambda _task_id: None)

    response = batch_client.get(
        "/api/publish-tasks/status?task_ids=failed-edit", headers=auth_headers(user),
    )

    assert response.status_code == 200
    (task,) = response.json()["tasks"]
    assert (task["post_id"], task["post_status"]) == (str(post.id), post.status)


def test_batch_does_not_archive_post_with_pending_scheduled_delivery(batch_db: Session):
    user, connections, post = _seed(batch_db)
    batch_id = uuid.uuid4()
    post.status = "scheduled"
    batch_db.add_all([
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[0].id,
            platform=connections[0].platform,
            batch_id=batch_id,
            status="success",
        ),
        ScheduledPost(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[1].id,
            scheduled_at=datetime.now(timezone.utc),
            status="pending",
            mode="auto",
        ),
    ])
    batch_db.flush()

    _finalize_publish_batch(batch_db, batch_id, post.id, user.id)

    batch_db.refresh(post)
    assert post.status == "scheduled"


def test_batch_replaces_the_queued_deliveries_of_the_accounts_it_sends_to(
    batch_client, batch_db, monkeypatch
):
    """Publish now on a scheduled post, three accounts at once — two of them."""
    user, connections, post = _seed(batch_db)
    post.status = "scheduled"
    when = datetime.now(timezone.utc) + timedelta(hours=2)
    for connection in connections:
        batch_db.add(ScheduledPost(
            user_id=user.id, post_id=post.id, social_connection_id=connection.id,
            scheduled_at=when, status="pending", mode="auto",
        ))
    sent = []
    monkeypatch.setattr(publish_batch.publish_post_task, "delay",
                        lambda **kw: sent.append(kw) or SimpleNamespace(id=f"sent-{len(sent)}"))
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    batch_db.commit()

    response = batch_client.post("/api/publish-tasks/batch", headers=auth_headers(user),
        json={"post_id": str(post.id), "connection_ids": [str(c.id) for c in connections[:2]]})

    assert response.status_code == 200, response.text
    assert len(sent) == 2
    batch_db.expire_all()
    left = batch_db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).all()
    assert [row.social_connection_id for row in left] == [connections[2].id]
    assert batch_db.get(Post, post.id).status == "scheduled"


def test_failures_returns_only_latest_unresolved_batch_targets(
    batch_client: TestClient, batch_db: Session
):
    user, connections, post = _seed(batch_db)
    first_batch = uuid.uuid4()
    retry_batch = uuid.uuid4()
    now = datetime.now(timezone.utc)
    batch_db.add_all([
        # A successful destination from the original batch must never be
        # offered by recovery.
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[0].id,
            platform=connections[0].platform,
            batch_id=first_batch,
            celery_task_id="x-success",
            status="success",
            created_at=now,
        ),
        # This failure was resolved by the later retry below.
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[1].id,
            platform=connections[1].platform,
            batch_id=first_batch,
            celery_task_id="threads-failed-old",
            status="failed",
            last_error="old failure",
            created_at=now,
        ),
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[1].id,
            platform=connections[1].platform,
            batch_id=retry_batch,
            celery_task_id="threads-success-retry",
            status="success",
            created_at=now + timedelta(seconds=1),
        ),
        # This is the only latest unresolved destination.
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[2].id,
            platform=connections[2].platform,
            batch_id=first_batch,
            celery_task_id="bluesky-failed",
            status="failed",
            last_error="the JSON object must be str, bytes or bytearray, not dict",
            failure_code="retries_exhausted",
            created_at=now,
        ),
    ])
    batch_db.flush()

    response = batch_client.get(
        "/api/publish-tasks/failures",
        headers=auth_headers(user),
    )

    assert response.status_code == 200, response.text
    groups = response.json()["groups"]
    assert len(groups) == 1
    assert groups[0]["post_id"] == str(post.id)
    assert groups[0]["post_status"] == "draft"
    assert [task["connection_id"] for task in groups[0]["tasks"]] == [
        str(connections[2].id)
    ]
    # The code, never the raw exception (the web app words it).
    task = groups[0]["tasks"][0]
    assert task["failure_code"] == "retries_exhausted"
    assert task["error"] == public_delivery_error("retries_exhausted", "x", "failed")
    assert "JSON object" not in response.text

    # A newer in-flight attempt also supersedes the old failure so recovery
    # cannot launch a duplicate while that retry is still running.
    batch_db.add(PublishTask(
        user_id=user.id,
        post_id=post.id,
        social_connection_id=connections[2].id,
        platform=connections[2].platform,
        batch_id=retry_batch,
        celery_task_id="bluesky-pending-retry",
        status="pending",
        created_at=now + timedelta(seconds=2),
    ))
    batch_db.flush()

    response = batch_client.get(
        "/api/publish-tasks/failures",
        headers=auth_headers(user),
    )
    assert response.status_code == 200
    assert response.json() == {"groups": []}


def test_dismiss_clears_failures_without_resurfacing_older_ones(
    batch_client: TestClient, batch_db: Session
):
    """Dismissing is the only exit when a retry is impossible (expired token).

    The older failure for the same target must stay hidden — the failures view
    dedupes to the latest row per (post, account), so hiding only the dismissed
    row would promote its predecessor and the badge would never clear.
    """
    user, connections, post = _seed(batch_db)
    now = datetime.now(timezone.utc)
    batch_db.add_all([
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[2].id,
            platform=connections[2].platform,
            batch_id=uuid.uuid4(),
            celery_task_id="bluesky-failed-old",
            status="failed",
            last_error="403: Account authorization expired",
            created_at=now,
        ),
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=connections[2].id,
            platform=connections[2].platform,
            batch_id=uuid.uuid4(),
            celery_task_id="bluesky-failed-latest",
            status="failed",
            last_error="403: Account authorization expired",
            created_at=now + timedelta(seconds=1),
        ),
    ])
    batch_db.flush()

    response = batch_client.post(
        "/api/publish-tasks/failures/dismiss",
        json={"post_id": str(post.id)},
        headers=auth_headers(user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["dismissed"] == 2

    response = batch_client.get(
        "/api/publish-tasks/failures",
        headers=auth_headers(user),
    )
    assert response.status_code == 200
    assert response.json() == {"groups": []}

    # Rows survive: they are the per-cycle direct-publish meter.
    assert batch_db.query(PublishTask).filter(
        PublishTask.user_id == user.id
    ).count() == 2

    # A fresh failure after the dismissal is shown again.
    batch_db.add(PublishTask(
        user_id=user.id,
        post_id=post.id,
        social_connection_id=connections[2].id,
        platform=connections[2].platform,
        batch_id=uuid.uuid4(),
        celery_task_id="bluesky-failed-after-retry",
        status="failed",
        last_error="network failed",
        created_at=now + timedelta(seconds=2),
    ))
    batch_db.flush()

    response = batch_client.get(
        "/api/publish-tasks/failures",
        headers=auth_headers(user),
    )
    groups = response.json()["groups"]
    assert len(groups) == 1
    # No code (a row failed before failure_code existed): the generic fixed text.
    assert groups[0]["tasks"][0]["failure_code"] is None
    assert groups[0]["tasks"][0]["error"] == GENERIC_ERROR


def test_dismiss_is_scoped_to_the_caller(
    batch_client: TestClient, batch_db: Session
):
    user, connections, post = _seed(batch_db)
    other = make_user(batch_db, email=f"other-{uuid.uuid4().hex[:8]}@example.com")
    batch_db.add(PublishTask(
        user_id=user.id,
        post_id=post.id,
        social_connection_id=connections[0].id,
        platform=connections[0].platform,
        batch_id=uuid.uuid4(),
        celery_task_id="x-failed",
        status="failed",
        last_error="boom",
    ))
    batch_db.flush()

    response = batch_client.post(
        "/api/publish-tasks/failures/dismiss",
        json={"post_id": str(post.id)},
        headers=auth_headers(other),
    )
    assert response.status_code == 200
    assert response.json()["dismissed"] == 0

    response = batch_client.get(
        "/api/publish-tasks/failures",
        headers=auth_headers(user),
    )
    assert len(response.json()["groups"]) == 1


def test_batch_retry_publishes_the_copy_the_user_just_fixed(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """A retry that never posted a part sends the CURRENT post, and the route
    validates that copy — not the frozen snapshot.

    Before this, the preflight validated the snapshot: the user fixed the text
    the platform had refused, hit Retry, and got the identical 400 back for copy
    that no longer existed. The worker (publisher.snapshot_wins) already
    re-resolves such a row, so the route also has to refresh the row's record or
    it disagrees with what actually went out.
    """
    user, connections, post = _seed(batch_db)
    threads = connections[1]
    failed = make_publish_task(
        batch_db,
        user,
        connection=threads,
        platform="threads",
        post=post,
        status="failed",
        batch_id=uuid.uuid4(),
        last_error="Threads text exceeds 500 characters",
        # The copy that failed: too long for Threads. Nothing of it is live.
        resolved_parts=[{"text": "x" * 600, "media_ids": []}],
        published_part_count=0,
    )
    # The first attempt was an AI app's. The retry below is the user's, by hand,
    # with copy they just edited — so the row must stop claiming to be the
    # app's work before the publisher notifies anyone about it.
    from app.models.mcp_oauth import McpOAuthGrant

    grant = McpOAuthGrant(
        id=uuid.uuid4(),
        user_id=user.id,
        client_id=f"client-{uuid.uuid4().hex[:8]}",
        scopes=["postory:read", "postory:publish"],
        token_version=user.token_version or 0,
    )
    batch_db.add(grant)
    batch_db.flush()
    failed.created_via = "mcp"
    failed.mcp_grant_id = grant.id
    batch_db.flush()
    calls = []
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id="retry-task"),
    )
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(threads.id)],
            "retry_task_ids": [str(failed.id)],
        },
    )

    assert response.status_code == 200, response.text
    assert calls[0]["text"] == "Shared version"
    batch_db.refresh(failed)
    assert [part["text"] for part in failed.resolved_parts] == ["Shared version"]
    # A hand retry is a web delivery: otherwise the success notification says
    # "An AI app published to @threads" (and can fire the first-agent-publish
    # email) for copy no agent ever previewed.
    assert (failed.created_via, failed.mcp_grant_id) == ("web", None)


def test_batch_retry_validates_media_of_the_edited_post(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """Retries skipped media validation: an edited post could reach X with a refused set."""
    user, connections, post = _seed(batch_db)
    x_conn = connections[0]
    for position in range(2):
        _attach(batch_db, user, post, "video", position)
    failed = make_publish_task(
        batch_db,
        user,
        connection=x_conn,
        platform="x",
        post=post,
        status="failed",
        batch_id=uuid.uuid4(),
        last_error="network",
        resolved_parts=[{"text": "X version", "media_ids": []}],
        published_part_count=0,
    )
    batch_db.commit()  # a refused batch rolls back (see db_locks.py); keep the arrangement
    dispatched = []
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **kwargs: dispatched.append(kwargs),
    )

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(x_conn.id)],
            "retry_task_ids": [str(failed.id)],
        },
    )

    assert response.status_code == 400, response.text
    assert "X supports at most 1 video" in response.text
    assert dispatched == []
    batch_db.refresh(failed)
    assert failed.status == "failed"


def test_batch_retry_refuses_a_target_a_scheduled_delivery_already_published(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """The failure row goes stale when the post later went out on its schedule.
    Retrying it posted the same content a second time."""
    user, connections, post = _seed(batch_db)
    conn = connections[1]
    now = datetime.now(timezone.utc)
    failed = make_publish_task(
        batch_db,
        user,
        connection=conn,
        platform="threads",
        post=post,
        status="failed",
        batch_id=uuid.uuid4(),
        last_error="network",
        created_at=now - timedelta(minutes=10),
    )
    batch_db.add(
        ScheduledPost(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=conn.id,
            scheduled_at=now - timedelta(minutes=5),
            status="published",
            published_at=now - timedelta(minutes=5),
            mode="auto",
        )
    )
    batch_db.flush()
    dispatched = []
    monkeypatch.setattr(
        publish_batch.publish_post_task,
        "delay",
        lambda **kwargs: dispatched.append(kwargs),
    )

    # The badge stops offering it at all …
    failures = batch_client.get(
        "/api/publish-tasks/failures", headers=auth_headers(user)
    )
    assert failures.json() == {"groups": []}

    # … and a Retry fired from a stale page is refused rather than double-posting.
    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(conn.id)],
            "retry_task_ids": [str(failed.id)],
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "This post already went out to that account."
    assert dispatched == []


def test_batch_retry_refuses_a_target_a_retried_direct_publish_already_reached(
    batch_db: Session, batch_client: TestClient, monkeypatch
):
    """An older Publish now on the same account, retried after
    this failure and gone out, dates its delivery by ``completed_at`` — not by
    its first try's ``created_at`` — so this Retry would post it twice."""
    user, connections, post = _seed(batch_db)
    conn = connections[1]
    now = datetime.now(timezone.utc)
    make_publish_task(
        batch_db, user, connection=conn, platform="threads", post=post,
        status="success", created_at=now - timedelta(minutes=30),
        attempt_started_at=now - timedelta(minutes=3),
        completed_at=now - timedelta(minutes=2),
    )
    failed = make_publish_task(
        batch_db, user, connection=conn, platform="threads", post=post,
        status="failed", batch_id=uuid.uuid4(), last_error="network",
        created_at=now - timedelta(minutes=10),
    )
    batch_db.flush()
    monkeypatch.setattr(publish_batch.publish_post_task, "delay", lambda **kwargs: None)

    # The badge offers no Retry: the latest attempt at that account went out.
    failures = batch_client.get("/api/publish-tasks/failures", headers=auth_headers(user))
    assert failures.json() == {"groups": []}

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={
            "post_id": str(post.id),
            "connection_ids": [str(conn.id)],
            "retry_task_ids": [str(failed.id)],
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "This post already went out to that account."


def test_failures_report_a_single_publish_and_derive_the_auth_class(
    batch_client: TestClient, batch_db: Session
):
    """Two fixes in one view: a non-batch ("Post to @x") failure is reported at
    all, and ``is_auth_error`` comes from the connection instead of a Redis
    payload that expires after five minutes."""
    user, connections, post = _seed(batch_db)
    dead, healthy = connections[0], connections[1]
    dead.token_status = "expired"
    batch_db.add_all([
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=dead.id,
            platform=dead.platform,
            batch_id=None,  # a single direct publish, not a batch
            celery_task_id="single-failed",
            status="failed",
            last_error="Authentication failed — reconnect your X account",
        ),
        PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=healthy.id,
            platform=healthy.platform,
            batch_id=None,
            celery_task_id="single-failed-2",
            status="failed",
            last_error="Threads is having a moment",
        ),
    ])
    batch_db.flush()

    response = batch_client.get(
        "/api/publish-tasks/failures", headers=auth_headers(user)
    )

    assert response.status_code == 200, response.text
    groups = response.json()["groups"]
    assert len(groups) == 1
    by_connection = {task["connection_id"]: task for task in groups[0]["tasks"]}
    assert by_connection[str(dead.id)]["is_auth_error"] is True
    assert by_connection[str(healthy.id)]["is_auth_error"] is False

def test_a_double_submitted_session_only_post_is_a_409_not_a_500(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """The session-only branch is covered by `uq_publish_tasks_active` too.

    A post the composer never saved has no `posts` row, but the dispatch still
    writes the client's id into `publish_tasks.post_id` (it is not a foreign
    key), so the partial unique index applies exactly as it does for a saved
    post. With the index and no guard it would be an IntegrityError from inside a flush — a 500 where the
    composer knows how to show a 409.
    """
    user = make_user(batch_db, name="Session Only")
    _fund(batch_db, user)
    connection = _connect(batch_db, user, "x")
    session_post_id = uuid.uuid4()
    seed_session_post(batch_db, user.id, session_post_id)

    calls: list[dict] = []

    def fake_delay(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(calls)}")

    monkeypatch.setattr(route.publish_post_task, "delay", fake_delay)
    monkeypatch.setattr(route, "try_acquire_publish_task", lambda *_args: True)
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set())

    body = {
        "post_id": str(session_post_id),
        "connection_id": str(connection.id),
        "text": "from the composer, never saved",
        "platform": "x",
    }
    first = batch_client.post(
        "/api/publish-tasks/", headers=auth_headers(user), json=body
    )
    assert first.status_code == 200, first.text

    second = batch_client.post(
        "/api/publish-tasks/", headers=auth_headers(user), json=body
    )
    assert second.status_code == 409, second.text
    assert "already being published" in second.json()["detail"]
    assert second.json()["code"] == "delivery_claimed"

    rows = (
        batch_db.query(PublishTask)
        .filter(PublishTask.post_id == session_post_id)
        .all()
    )
    assert len(rows) == 1
    assert rows[0].created_via == "session"
    assert len(calls) == 1


# ─── LinkedIn Personal ───────────────────────────────────────────────


def _seed_linkedin(db: Session, **conn_kw):
    user = make_user(db, name="Batch LinkedIn")
    _fund(db, user, slots=1)
    x = _connect(db, user, "x")
    linkedin = _connect(db, user, "linkedin")
    for key, value in conn_kw.items():
        setattr(linkedin, key, value)
    post = Post(id=uuid.uuid4(), user_id=user.id, content="One post for both", status="draft")
    db.add(post)
    db.flush()
    return user, x, linkedin, post


def _dispatch_spy(monkeypatch):
    calls = []
    monkeypatch.setattr(
        publish_batch.publish_post_task, "delay",
        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id=f"celery-{len(calls)}"),
    )
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set())
    return calls


def test_batch_publishes_now_to_linkedin_beside_x(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, x, linkedin, post = _seed_linkedin(
        batch_db, token_expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    calls = _dispatch_spy(monkeypatch)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={"post_id": str(post.id), "connection_ids": [str(x.id), str(linkedin.id)]},
    )

    assert response.status_code == 200, response.text
    assert len(calls) == 2
    rows = batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).all()
    assert sorted(row.platform for row in rows) == ["linkedin", "x"]


def test_batch_refuses_a_linkedin_token_past_its_expiry(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    """No refresh grant: a token past ``token_expires_at`` needs a reconnect,
    before anything is queued, though its status still reads valid."""
    user, x, linkedin, post = _seed_linkedin(
        batch_db, token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    calls = _dispatch_spy(monkeypatch)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={"post_id": str(post.id), "connection_ids": [str(x.id), str(linkedin.id)]},
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "reconnect_required"
    assert calls == []
    assert batch_db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == 0


def test_batch_refuses_images_mixed_with_a_video_for_linkedin(
    batch_client: TestClient, batch_db: Session, monkeypatch
):
    user, _x, linkedin, post = _seed_linkedin(batch_db)
    _attach(batch_db, user, post, "image", 0)
    _attach(batch_db, user, post, "video", 1)
    calls = _dispatch_spy(monkeypatch)

    response = batch_client.post(
        "/api/publish-tasks/batch",
        headers=auth_headers(user),
        json={"post_id": str(post.id), "connection_ids": [str(linkedin.id)]},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "LinkedIn supports up to 20 images or 1 video, not mixed media"
    assert calls == []
