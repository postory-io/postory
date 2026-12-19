"""A failed delivery a later one replaced reads as history.

Made a failure *superseded* once the same post reached the same
account later (``services/delivery_supersede``); the web calendar draws it grey
"posted later" with no Retry. The AI apps and ``/api/v1`` read it as a plain
failure, so a model told the user the post did not go out. Every MCP read that
shows a delivery's status now keeps ``status: failed`` and adds
``superseded: true`` (``mcp/superseded``); a live failure carries no key.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.publish_task import PublishTask
from app.services import publish_failure_codes as failure_codes
from tests.factories import make_post, make_publish_task, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import _token, dispatched, solo  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

T0 = datetime.now(timezone.utc) - timedelta(hours=6)


def _failed(db, user, connection, post, at, **extra):
    return make_scheduled_post(
        db, user, post, connection, status="failed", scheduled_at=at,
        created_at=at - timedelta(hours=1), failure_code=failure_codes.AUTH,
        last_error="token expired", **extra,
    )


def _two_failures(db, user, connection):
    """One failure the account got later (a published row after it), one live."""
    went = make_post(db, user, status="archived")
    replaced = _failed(db, user, connection, went, T0)
    later = make_scheduled_post(
        db, user, went, connection, status="published", scheduled_at=T0 + timedelta(hours=2),
        created_at=T0 + timedelta(hours=1), published_at=T0 + timedelta(hours=2),
    )
    stuck = make_post(db, user, status="scheduled")
    live = _failed(db, user, connection, stuck, T0 + timedelta(minutes=30))
    db.commit()
    return went, replaced, later, stuck, live


async def test_list_scheduled_flags_a_replaced_failure_and_failed_lists_only_live(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    _went, replaced, later, _stuck, live = _two_failures(db, user, connection)

    every = {item["id"]: item for item in (await list_scheduled(status="all"))["items"]}
    assert every[str(replaced.id)]["status"] == "failed"
    assert every[str(replaced.id)]["superseded"] is True
    assert "superseded" not in every[str(live.id)]
    assert "superseded" not in every[str(later.id)]

    failed = await list_scheduled(status="failed")
    assert [item["id"] for item in failed["items"]] == [str(live.id)]


async def test_get_publish_status_flags_it_and_offers_no_reconnect_for_its_code(db, fake_redis, solo):
    from app.mcp.tools_publish import get_publish_status

    user, connection, _grant = solo
    _went, replaced, _later, _stuck, live = _two_failures(db, user, connection)

    history = await get_publish_status(task_id=str(replaced.id))
    assert history["status"] == "failed" and history["superseded"] is True
    # The account is fine; the failure's auth code is history.
    assert "reconnect_url" not in history and not history.get("needs_reconnect")

    current = await get_publish_status(task_id=str(live.id))
    assert "superseded" not in current
    assert current["needs_reconnect"] is True and current["reconnect_url"]


async def test_get_draft_schedules_flag_the_replaced_failure(db, fake_redis, solo):
    from app.mcp.tools_drafts import get_draft

    user, connection, _grant = solo
    went, replaced, later, stuck, live = _two_failures(db, user, connection)

    rows = {row["id"]: row for row in (await get_draft(post_id=str(went.id)))["draft"]["schedules"]}
    assert rows[str(replaced.id)]["superseded"] is True
    assert "superseded" not in rows[str(later.id)]
    [only] = (await get_draft(post_id=str(stuck.id)))["draft"]["schedules"]
    assert only["id"] == str(live.id) and "superseded" not in only


def _direct_failure(db, user, connection, post, at):
    # The attempt's moment under both readings of ``task_attempt_time``.
    stamps = {"attempted_at": at} if hasattr(PublishTask, "attempted_at") else {}
    return make_publish_task(
        db, user, post=post, connection=connection, status="failed", created_at=at,
        attempt_started_at=at, last_error="upload failed", **stamps,
    )


async def test_a_direct_publish_failure_a_later_delivery_replaced_is_flagged(db, fake_redis, solo):
    from app.mcp.tools_publish import get_publish_status

    user, connection, _grant = solo
    by_schedule = make_post(db, user, status="archived")
    first = _direct_failure(db, user, connection, by_schedule, T0)
    make_scheduled_post(
        db, user, by_schedule, connection, status="published", scheduled_at=T0 + timedelta(hours=1),
        created_at=T0 + timedelta(minutes=30), published_at=T0 + timedelta(hours=1),
    )
    by_publish = make_post(db, user, status="archived")
    second = _direct_failure(db, user, connection, by_publish, T0)
    make_publish_task(db, user, post=by_publish, connection=connection, status="success",
                      created_at=T0 + timedelta(hours=1), completed_at=T0 + timedelta(hours=1))
    alone = make_post(db, user, status="draft")
    third = _direct_failure(db, user, connection, alone, T0)
    db.commit()

    for task in (first, second):
        body = await get_publish_status(task_id=str(task.id))
        assert body["kind"] == "publish" and body["status"] == "failed" and body["superseded"] is True
    assert "superseded" not in await get_publish_status(task_id=str(third.id))


def test_a_delivery_before_the_failure_does_not_supersede_it(db):
    """The module's own "later": a row published before the attempt leaves it live."""
    from app.mcp.superseded import delivery_superseded
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    connection = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(
        db, user, post, connection, status="published", scheduled_at=T0 - timedelta(hours=2),
        created_at=T0 - timedelta(hours=3), published_at=T0 - timedelta(hours=2),
    )
    failed = _failed(db, user, connection, post, T0)
    task = _direct_failure(db, user, connection, post, T0)
    db.commit()
    assert delivery_superseded(db, failed) is False
    assert delivery_superseded(db, task) is False


async def test_a_replayed_publish_of_a_failure_a_later_delivery_replaced_says_it_went_out(
    db, fake_redis, solo, dispatched
):
    """``publish_draft`` replayed with its key after its failed task
    was superseded said "NOT published… Never say it was posted" — false."""
    import uuid

    from app.api.v1_rest_text import rest_text
    from app.mcp.tools_publish import publish_draft

    user, connection, _grant = solo
    post = make_post(db, user)
    key = str(uuid.uuid4())
    first = await publish_draft(post_id=str(post.id), confirmation_token=await _token(post), idempotency_key=key)
    task = db.get(PublishTask, uuid.UUID(first["task_id"]))
    task.status, task.failure_code, task.last_error = "failed", failure_codes.AUTH, "token expired"
    task.created_at = T0
    if hasattr(PublishTask, "attempted_at"):
        task.attempted_at = T0
    db.commit()

    live = await publish_draft(post_id=str(post.id), confirmation_token="spent", idempotency_key=key)
    assert live["replayed"] is True and live["status"] == "failed" and "superseded" not in live
    assert live["note"].startswith("NOT published")

    make_scheduled_post(
        db, user, post, connection, status="published", scheduled_at=T0 + timedelta(hours=1),
        created_at=T0 + timedelta(minutes=30), published_at=T0 + timedelta(hours=1),
    )
    db.commit()
    again = await publish_draft(post_id=str(post.id), confirmation_token="spent", idempotency_key=key)
    assert again["replayed"] is True and again["status"] == "failed" and again["superseded"] is True
    assert "NOT published" not in again["note"] and "went out on X" in again["note"]
    assert again["hint_id"] == "publish_superseded"
    assert "reconnect_url" not in again and "needs_reconnect" not in again
    rest = rest_text(again)["note"]
    assert "GET /api/v1/deliveries/published" in rest and "list_published" not in rest
    assert db.query(PublishTask).count() == 1 and dispatched == [first["task_id"]]


async def test_list_scheduled_failed_names_a_live_failed_publish_now(db, fake_redis, solo):
    """A failed Publish now has no schedule row; ``failed``'s first page
    names it (``publish_now_failed``), the badge's and the web's Failed rule, until a
    later attempt went out or the user dismissed it."""
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    post = make_post(db, user, status="draft")
    task = make_publish_task(db, user, post=post, connection=connection, status="failed",
                             failure_code=failure_codes.AUTH, last_error="token expired",
                             attempt_started_at=T0, attempted_at=T0)
    db.commit()

    failed = await list_scheduled(status="failed")
    [item] = failed["publish_now_failed"]
    assert item["id"] == str(task.id) and item["post_id"] == str(post.id) and item["status"] == "failed"
    assert "publish_now_failed" not in await list_scheduled(status="active")

    # The page's own filters hold: a label it lacks, or one no post carries, names none.
    from app.services import post_labels

    other = make_post(db, user, status="draft")
    make_publish_task(db, user, post=other, connection=connection, status="failed",
                      attempt_started_at=T0, attempted_at=T0)
    db.commit()
    label = post_labels.create_label(db, user.id, "launch")
    post_labels.attach(db, user.id, post.id, label.id)
    tagged = await list_scheduled(status="failed", tag="Launch")
    assert [(i["post_id"], i.get("labels")) for i in tagged["publish_now_failed"]] == [(str(post.id), ["launch"])]
    assert "publish_now_failed" not in await list_scheduled(status="failed", tag="no-such-label")
    assert len((await list_scheduled(status="failed"))["publish_now_failed"]) == 2

    task.dismissed_at = datetime.now(timezone.utc)
    db.commit()
    assert [i["post_id"] for i in (await list_scheduled(status="failed"))["publish_now_failed"]] == [str(other.id)]
