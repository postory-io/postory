"""The attempt clock: who owns a delivery, and what the reaper may touch.

``publish_tasks`` has an ``attempt_started_at`` and every writer of
an active row stamps it. Three things depend on that being right, and all three
fail as a double-post or a burnt paid slot rather than as an error:

* **every execution claims the delivery** — the first run and each Celery retry
  — so a row the reaper already finalised, or a user cancelled, is never
  published on top of;
* **the reaper measures the ATTEMPT, not the row.** ``created_at`` is the
  meter's timestamp and a re-armed row keeps it, so by ``created_at`` an
  hour-old row retried a second ago looked stale;
* **a row that actually delivered is finalised as success**, because "failed"
  with live ``platform_post_ids`` reads as "not published" to the duplicate
  guard.

Plus the snapshot rule the claim protects: what the dispatch resolved (and what
an MCP preflight fingerprinted) is what goes out, from part 1.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.tasks.publisher import publish_post_task, reap_stale_publish_tasks
from app.tasks.publisher.reaper import STUCK_PUBLISH_TASK_SECONDS
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_publish_task,
    make_user,
    make_x_connection,
)
from tests.support.time import NOW, freeze

pytestmark = pytest.mark.db

CUTOFF = timedelta(seconds=STUCK_PUBLISH_TASK_SECONDS)


@pytest.fixture()
def delivery(db):
    """A user, an X account and a single-part draft aimed at it."""
    user = make_user(db)
    # Direct publishing charges before part 1 (require_publish_credits).
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_username="tester")
    post = make_post(
        db, user, content="only part", status="draft",
        social_connection_id=conn.id,
    )
    return user, conn, post


@pytest.fixture()
def platform(monkeypatch):
    """The X connector, recorded instead of called. Returns the call list."""
    import app.services.task_redis as task_redis
    import app.tasks.publisher as publisher

    calls: list[dict] = []

    async def fake_publish_to_x(**kwargs):
        calls.append(kwargs)
        return {
            "tweet_id": f"id{len(calls)}",
            "permalink": f"https://x.com/tester/status/id{len(calls)}",
        }

    monkeypatch.setattr("app.services.x_connector.publish_to_x", fake_publish_to_x)
    monkeypatch.setattr(task_redis, "set_publish_result", lambda *a, **k: None)
    monkeypatch.setattr(task_redis, "clear_publish_task", lambda *a, **k: None)
    monkeypatch.setattr(
        publisher.outcomes, "capture_post_published", lambda **kw: None
    )
    monkeypatch.setattr(
        "app.services.publish_failure_alert.notify_publish_failure",
        lambda *a, **kw: None,
    )
    return calls


def _run(user, conn, post, row):
    return publish_post_task.apply(
        args=[str(user.id), str(post.id), "x", str(conn.id), post.content],
        kwargs={"publish_task_id": str(row.id)},
    )


# --------------------------------------------------------------------------- #
# the claim
# --------------------------------------------------------------------------- #
def test_an_execution_re_stamps_the_attempt_it_claims(db, delivery, platform):
    user, conn, post = delivery
    row = make_publish_task(
        db, user, connection=conn, post=post, status="pending",
        created_at=NOW - timedelta(hours=2),
        attempt_started_at=NOW - timedelta(hours=2),
    )
    db.commit()
    before = row.attempt_started_at

    result = _run(user, conn, post, row)

    assert not result.failed(), result.result
    db.expire_all()
    db.refresh(row)
    assert row.attempt_started_at > before
    assert len(platform) == 1


def test_a_reaped_row_makes_no_platform_call(db, delivery, platform):
    """The late execution of a delivery the reaper already failed. Publishing on
    top of it would post a thread the row no longer describes — and the user has
    already been told it failed, so they may have republished by hand."""
    user, conn, post = delivery
    row = make_publish_task(
        db, user, connection=conn, post=post, status="failed",
        last_error="Reaped: stuck in non-terminal state (worker lost or never started).",
    )
    db.commit()

    result = _run(user, conn, post, row)

    assert result.result == {"status": "skipped"}
    assert platform == []
    db.expire_all()
    db.refresh(row)
    # Untouched: the reaper's verdict stands.
    assert row.status == "failed"
    assert row.last_error.startswith("Reaped:")


def test_a_cancelled_row_makes_no_platform_call(db, delivery, platform):
    user, conn, post = delivery
    row = make_publish_task(
        db, user, connection=conn, post=post, status="cancelled"
    )
    db.commit()

    assert _run(user, conn, post, row).result == {"status": "skipped"}
    assert platform == []


# --------------------------------------------------------------------------- #
# the reaper measures the attempt
# --------------------------------------------------------------------------- #
def test_an_hour_old_row_retried_just_now_survives(db, user):
    """A re-armed row keeps its ``created_at`` (it is the meter's timestamp), so
    reaping by ``created_at`` killed deliveries that were mid-flight."""
    with freeze(NOW):
        pt = make_publish_task(
            db, user, status="pending",
            created_at=NOW - timedelta(hours=1),
            attempt_started_at=NOW - timedelta(seconds=5),
        )
        result = reap_stale_publish_tasks()
        db.refresh(pt)

    assert result == {"reaped": 0, "finalised": 0}
    assert pt.status == "pending"


def test_two_backoffs_do_not_carry_a_live_delivery_past_the_cutoff(db, user):
    """60 s + 300 s of Celery backoff plus two executions put the third attempt
    ~11 minutes after the row was created — past a ``created_at`` cutoff, and
    still claimable by design (see test_publisher_constants)."""
    with freeze(NOW):
        pt = make_publish_task(
            db, user, status="pending",
            created_at=NOW - timedelta(seconds=60 + 300 + 150),
            attempt_started_at=NOW,  # the third execution just claimed it
        )
        result = reap_stale_publish_tasks()
        db.refresh(pt)

    assert result == {"reaped": 0, "finalised": 0}
    assert pt.status == "pending"


def test_a_stalled_attempt_is_still_reaped(db, user):
    with freeze(NOW):
        pt = make_publish_task(
            db, user, status="pending",
            created_at=NOW - timedelta(hours=3),
            attempt_started_at=NOW - CUTOFF - timedelta(minutes=1),
        )
        result = reap_stale_publish_tasks()
        db.refresh(pt)

    assert result == {"reaped": 1, "finalised": 0}
    assert pt.status == "failed"
    assert pt.last_error.startswith("Reaped:")


def test_a_fully_delivered_stale_row_is_finalised_as_success(
    db, delivery, monkeypatch
):
    """The worker died between the last part's commit and the bookkeeping: the
    post IS live, so calling the row "failed" would hide a published post from
    the duplicate guard. It goes through the normal terminal bookkeeping instead.
    """
    user, conn, post = delivery
    recorded: list = []
    monkeypatch.setattr(
        "app.services.x_data.writeback.record_from_task",
        lambda db_, row: recorded.append(row.id) or 0,
    )

    with freeze(NOW):
        pt = make_publish_task(
            db, user, connection=conn, post=post, status="pending",
            created_at=NOW - timedelta(hours=1),
            attempt_started_at=NOW - CUTOFF - timedelta(minutes=1),
            resolved_parts=[{"text": "only part", "media_ids": []}],
            published_part_count=1,
            platform_post_ids=["id1"],
        )
        result = reap_stale_publish_tasks()
        db.expire_all()
        db.refresh(pt)

    assert result == {"reaped": 0, "finalised": 1}
    assert pt.status == "success"
    # The archive write-back the dead worker never ran is re-run from the row.
    assert recorded == [pt.id]


def test_a_row_with_no_snapshot_is_reaped_as_before(db, user):
    """A row dispatched before the snapshot existed is not judged delivered —
    ``published_part_count`` alone cannot say how long the chain was."""
    with freeze(NOW):
        pt = make_publish_task(
            db, user, status="pending",
            attempt_started_at=NOW - CUTOFF - timedelta(minutes=1),
            published_part_count=1,
        )
        result = reap_stale_publish_tasks()
        db.refresh(pt)

    assert result == {"reaped": 1, "finalised": 0}
    assert pt.status == "failed"


# --------------------------------------------------------------------------- #
# the snapshot is authoritative from part 1
# --------------------------------------------------------------------------- #
def test_the_snapshot_publishes_even_when_the_draft_moved(db, delivery, platform):
    """What the user approved in the preview is what goes out. Re-reading the
    mutable draft here would let the content change between the preview and the
    send — which is the whole reason an MCP confirmation fingerprints it."""
    user, conn, post = delivery
    row = make_publish_task(
        db, user, connection=conn, post=post, status="pending",
        resolved_parts=[{"text": "the approved copy", "media_ids": []}],
    )
    post.content = "edited after the preview"
    db.commit()

    _run(user, conn, post, row)

    assert [call["text"] for call in platform] == ["the approved copy"]


def test_the_snapshot_wins_from_the_first_part_of_a_thread(db, delivery, platform):
    user, conn, post = delivery
    post.content = "live part 1"
    post.is_thread = True
    make_post_segment(db, post, content="live part 2", position=1)
    row = make_publish_task(
        db, user, connection=conn, post=post, status="pending",
        resolved_parts=[
            {"text": "snapshot part 1", "media_ids": []},
            {"text": "snapshot part 2", "media_ids": []},
        ],
    )
    db.commit()

    _run(user, conn, post, row)

    assert [call["text"] for call in platform] == [
        "snapshot part 1",
        "snapshot part 2",
    ]


def test_without_a_snapshot_the_current_draft_is_published(db, delivery, platform):
    """The legacy path is unchanged: a row with no snapshot reads the post."""
    user, conn, post = delivery
    row = make_publish_task(
        db, user, connection=conn, post=post, status="pending"
    )
    db.commit()

    _run(user, conn, post, row)

    assert [call["text"] for call in platform] == ["only part"]


# --------------------------------------------------------------------------- #
# the connector refuses to drop an attachment
# --------------------------------------------------------------------------- #
async def test_a_media_id_that_no_longer_resolves_fails_the_delivery(
    db, delivery, monkeypatch
):
    """The snapshot named an attachment that is gone (deleted, expired, re-homed).

    This used to post the text alone. The plan the user APPROVED in the preview
    said the image was coming, so a text-only post is not a smaller version of
    it - it is a different post. The delivery fails instead, and the row's
    ``last_error`` says what to fix.
    """
    import uuid

    from fastapi import HTTPException

    from app.services.x_connector_publish import publish_to_x

    user, conn, post = delivery

    async def fresh(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", fresh)

    with pytest.raises(HTTPException) as raised:
        await publish_to_x(
            db,
            user.id,
            "text the user approved, with an image",
            conn.id,
            post_id=post.id,
            media_ids=[uuid.uuid4()],
        )

    assert raised.value.status_code == 400
    assert "no longer available" in raised.value.detail
    assert "nothing was posted" in raised.value.detail
