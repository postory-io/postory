"""What a schedule is bound to, and what a cancel may not destroy.

Split off ``test_mcp_schedule.py`` at the 500-line cap. That file covers the
queue itself — one row per account, the grant that binds it, the horizon, the
bucket, the reads. This one covers the three properties the review of the
sending path found missing, each of which is about a delivery that already
exists changing under the user:

* **the copy is bound to the call.** The draft stays editable while the row
  waits, so what goes out is the snapshot ``schedule_draft`` validated (
  one call, no token — was: the snapshot the preview showed), not the
  post as it is at send time. The WEB schedule keeps the opposite contract on
  purpose and is pinned here too;
* **the replay key is honoured first** — before the horizon is checked — so a
  retry of a call whose response was lost is answered with the delivery that
  exists, and is told that delivery's REAL status;
* **a time is one instant, not one spelling.** The replay guard compared
  formatted strings, so the same moment sent as ``+02:00`` and as ``Z`` read as
  two different deliveries;
* **a cancel decides on the row's committed state.** The scheduler claims a due
  row without the advisory lock, so a stale ``pending`` would cancel — and
  delete — a delivery a worker is already publishing.
"""

from __future__ import annotations

import uuid

import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import text as sql_text

from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    solo,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# the queued delivery is bound to the copy the user confirmed
# --------------------------------------------------------------------------- #
async def test_a_queued_row_stores_the_confirmed_copy(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user, content="the copy the user approved")
    when = _soon(45)

    await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.resolved_parts == [
        {"text": "the copy the user approved", "media_ids": []}
    ]
    # The stamp is the whole point: a web row also ends up with
    # `resolved_parts`, but written at publish time — a record of what went out,
    # never a confirmation given in advance.
    assert row.parts_confirmed_at is not None


async def test_an_edit_after_scheduling_does_not_change_what_goes_out(
    db, fake_redis, solo
):
    """Queue A, then rewrite the draft to B before the scheduled time: X must
    still receive A. Nobody scheduled B."""
    from app.mcp.tools_publish import schedule_draft
    from app.tasks.publisher.parts import resolve_scheduled_parts

    user, _connection, _grant = solo
    post = make_post(db, user, content="A - what the user saw and approved")
    when = _soon(45)
    await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    post.content = "B - edited after the preview"
    db.commit()
    db.expire_all()
    row = db.query(ScheduledPost).one()

    parts, tail_from_current, start = resolve_scheduled_parts(
        db, row, is_ghost=False, scheduled_post_id=row.id
    )
    assert parts == [("A - what the user saw and approved", [])]
    assert (tail_from_current, start) == (False, 0)


async def test_a_web_schedule_still_publishes_the_current_draft(db, fake_redis, solo):
    """The web's contract is the opposite one, and it must not move."""
    from datetime import datetime, timedelta, timezone

    from app.services.publish.schedule import schedule_entry, schedule_post
    from app.tasks.publisher.parts import resolve_scheduled_parts

    user, connection, _grant = solo
    post = make_post(db, user, content="what the composer queued")

    result = schedule_post(
        db,
        user,
        post,
        [
            schedule_entry(
                connection.id, datetime.now(timezone.utc) + timedelta(hours=1)
            )
        ],
        mode="auto",
        created_via="web",
        source="web",
    )
    row = result.created[0]
    assert row.parts_confirmed_at is None
    assert row.resolved_parts is None

    post.content = "edited in the composer before it went out"
    db.commit()
    db.expire_all()
    row = db.query(ScheduledPost).one()
    parts, _tail, _start = resolve_scheduled_parts(
        db, row, is_ghost=False, scheduled_post_id=row.id
    )
    assert parts == [("edited in the composer before it went out", [])]


# --------------------------------------------------------------------------- #
# cancelling races the scheduler's claim
# --------------------------------------------------------------------------- #
async def test_cancel_cannot_delete_a_delivery_already_being_published(
    db, fake_redis, solo, monkeypatch
):
    """The claim lands between the tool's read and the cancel.

    The scheduler flips a due row to ``publishing`` with its own UPDATE and
    takes no advisory lock, so a row the tool read as ``pending`` can already be
    at the platform. Deciding on that stale value cancels it and - with
    ``return_to_draft`` - DELETES a row a worker is mid-flight on, while telling
    the agent nothing will go out. The re-read under the lock is what stops it.
    """
    from app.mcp import delivery_ops
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    queued = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )

    real_lock = delivery_ops.lock_post_delivery

    def claim_inside_the_lock(session, user_id, post_id, connection_id):
        locked = real_lock(session, user_id, post_id, connection_id)
        # Exactly what `tasks/scheduler.py` commits, at the only moment that
        # matters: after the tool's own read, before the cancel decision.
        session.execute(
            sql_text(
                "UPDATE scheduled_posts SET status = 'publishing' "
                "WHERE id = CAST(:row_id AS uuid)"
            ),
            {"row_id": queued["scheduled_post_id"]},
        )
        return locked

    monkeypatch.setattr(delivery_ops, "lock_post_delivery", claim_inside_the_lock)

    body = await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])

    assert body["status"] == "cancel_requested"
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.status == "publishing"
    assert row.cancel_requested_at is not None


# --------------------------------------------------------------------------- #
# the idempotency key schedule_draft documents
# --------------------------------------------------------------------------- #
async def test_a_retried_schedule_replays_the_delivery_it_made(
    db, fake_redis, solo
):
    """A retry of a call whose response was lost answers with the delivery that
    exists, and queues no second one."""
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    key = str(uuid.uuid4())

    first = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )
    second = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )

    assert second["scheduled_post_id"] == first["scheduled_post_id"]
    assert second["already_scheduled"] is True
    assert second["replayed"] is True
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1


async def test_a_key_cannot_be_replayed_onto_a_different_delivery(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    other = make_post(db, user)
    when = _soon(45)
    key = str(uuid.uuid4())

    await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )
    with pytest.raises(ToolError) as raised:
        await schedule_draft(
            post_id=str(other.id),
            scheduled_at=when,
            idempotency_key=key,
        )

    assert _error(raised)["code"] == "conflict"
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1


async def test_a_replay_on_a_cancelled_row_reports_the_truth(db, fake_redis, solo):
    """A key whose delivery was cancelled must not answer ``already_scheduled``.

    The row survives a ``cancel_scheduled(return_to_draft=False)``, and
    ``uq_scheduled_posts_idempotency`` means the key can never queue anything
    again — so the old answer ("this post already has a delivery queued for that
    account") described a delivery that will never go out and left the agent no
    way forward. The status is the row's own, as the direct twin's has always
    been (``publish_ops._dispatch_body``).
    """
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    key = str(uuid.uuid4())

    queued = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )
    await cancel_scheduled(
        scheduled_post_id=queued["scheduled_post_id"], return_to_draft=False
    )

    replay = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )

    assert replay["scheduled_post_id"] == queued["scheduled_post_id"]
    assert replay["replayed"] is True
    assert replay["already_scheduled"] is False
    assert replay["status"] == "cancelled"
    assert "NEW idempotency_key" in replay["note"]
    db.expire_all()
    assert db.query(ScheduledPost).one().status == "cancelled"


async def test_a_late_retry_gets_its_own_row_not_a_horizon_error(
    db, fake_redis, solo, monkeypatch
):
    """The horizon bounds a NEW delivery, so the replay is resolved first.

    A retry arriving after its own ``scheduled_at`` has drifted inside the
    minimum lead used to be refused with ``invalid_argument`` about a time the
    agent could no longer change — while the delivery it was retrying sat queued
    and its key could never be used again. Widening ``MCP_MIN_LEAD`` is the same
    condition as the clock moving, without mocking one.
    """
    from datetime import timedelta

    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    other = make_post(db, user)
    when = _soon(45)
    key = str(uuid.uuid4())

    first = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )
    monkeypatch.setattr(
        "app.services.publish.schedule.MCP_MIN_LEAD", timedelta(hours=2)
    )

    replay = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
        idempotency_key=key,
    )

    assert replay["scheduled_post_id"] == first["scheduled_post_id"]
    assert replay["replayed"] is True
    assert replay["already_scheduled"] is True

    # A NEW schedule at that same, now too near time goes out at the earliest
    # one instead (`mcp_time`), and the answer says so.
    late = await schedule_draft(post_id=str(other.id), scheduled_at=when)
    assert late["scheduled_at"] > first["scheduled_at"]
    assert "first one possible" in late["note"] and "first one possible" not in first["note"]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 2


async def test_a_late_run_goes_out_at_once_and_its_retry_is_the_same_delivery(db, fake_redis, solo):
    """A pipeline that asked for 07:30 and arrived at 08:22 posts;
    a day-old time is a mistake and is refused."""
    from datetime import datetime, timedelta, timezone

    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post, key = make_post(db, user), str(uuid.uuid4())
    call = {"post_id": str(post.id), "scheduled_at": _soon(-52), "idempotency_key": key}
    first = await schedule_draft(**call)
    db.expire_all()
    ahead = db.query(ScheduledPost).one().scheduled_at.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)
    assert timedelta(minutes=1) < ahead <= timedelta(minutes=2)
    assert "first one possible" in first["note"]

    replay = await schedule_draft(**call)
    assert replay["replayed"] is True and replay["scheduled_post_id"] == first["scheduled_post_id"]
    # Another late time means the same "as soon as possible": one delivery, its real time answered.
    other_late = await schedule_draft(**{**call, "scheduled_at": _soon(-40)})
    assert other_late["scheduled_post_id"] == first["scheduled_post_id"]
    assert other_late["scheduled_at"] == first["scheduled_at"]
    assert db.query(ScheduledPost).count() == 1
    # The key does not answer for a time still ahead.
    with pytest.raises(ToolError) as raised:
        await schedule_draft(**{**call, "scheduled_at": _soon(300)})
    assert _error(raised)["code"] == "conflict"
    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(make_post(db, user).id), scheduled_at=_soon(-24 * 60))
    assert _error(raised)["code"] == "invalid_argument"


async def test_an_offset_bearing_retry_is_the_same_delivery(db, fake_redis, solo):
    """``+02:00`` and the equivalent ``Z`` are one instant, not two deliveries.

    The replay guard compared formatted strings, and the column is
    ``timestamptz`` — so a retry that spelled its time with an offset read back
    as ``+00:00`` and was refused as somebody else's delivery, with the key
    already spent.
    """
    from datetime import datetime, timedelta, timezone

    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    moment = (datetime.now(timezone.utc) + timedelta(minutes=45)).replace(
        microsecond=0
    )
    as_utc = moment.isoformat()
    as_offset = moment.astimezone(timezone(timedelta(hours=2))).isoformat()
    assert as_utc != as_offset
    key = str(uuid.uuid4())

    first = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=as_utc,
        idempotency_key=key,
    )
    replay = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=as_offset,
        idempotency_key=key,
    )

    assert replay["scheduled_post_id"] == first["scheduled_post_id"]
    assert replay["replayed"] is True
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1


async def test_a_zulu_time_is_stored_as_the_same_instant(db, fake_redis, solo):
    """``Z`` and ``+02:00`` spellings land on the one instant."""
    from datetime import datetime, timedelta, timezone

    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    moment = (datetime.now(timezone.utc) + timedelta(minutes=45)).replace(
        microsecond=0
    )
    as_zulu = moment.isoformat().replace("+00:00", "Z")

    body = await schedule_draft(post_id=str(post.id), scheduled_at=as_zulu)

    assert body["already_scheduled"] is False
    assert body["status"] == "pending"
    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert str(row.id) == body["scheduled_post_id"]
    assert row.scheduled_at.astimezone(timezone.utc) == moment


async def test_after_a_default_cancel_the_same_key_queues_a_new_delivery(db, fake_redis, solo):
    """What ``schedule_draft``'s docstring promises: a default cancel deletes
    the row, so the key replays nothing and the next call queues afresh."""
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when, key = _soon(45), str(uuid.uuid4())

    first = await schedule_draft(post_id=str(post.id), scheduled_at=when, idempotency_key=key)
    await cancel_scheduled(scheduled_post_id=first["scheduled_post_id"])
    again = await schedule_draft(post_id=str(post.id), scheduled_at=when, idempotency_key=key)

    assert again["scheduled_post_id"] != first["scheduled_post_id"]
    assert "replayed" not in again and again["status"] == "pending"
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1


async def test_an_archived_draft_is_refused_until_restored(db, fake_redis, solo):
    """B5b qa: the preflight said "restore it first" while scheduling queued it
    anyway. A draft put away that never went out is refused, on MCP and REST
    alike (``publish_guards.require_schedulable``)."""
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user, content="put away")
    post.status = "archived"
    db.commit()

    with pytest.raises(ToolError) as caught:
        await schedule_draft(post_id=str(post.id), scheduled_at=_soon(45))
    assert _error(caught)["code"] == "draft_archived"
    assert db.query(ScheduledPost).count() == 0
