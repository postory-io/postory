"""Studio retention on real Postgres: 90-day metadata purges and the 7-day text maximum."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.assistant_edit_log import AssistantEditLog
from app.models.assistant_request import AssistantRequest
from app.models.studio_deletion import StudioDeletion
from app.tasks import retention
from tests.factories import make_user

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)


def _tombstone(db, user, age_days):
    row = StudioDeletion(
        user_id=user.id, kind="ai", object_id=f"s-{uuid.uuid4().hex[:12]}", surface="posts",
        created_at=NOW - timedelta(days=age_days + 1), last_activity_at=NOW - timedelta(days=age_days),
        deleted_at=NOW - timedelta(days=age_days), user_turns=2, has_first_message=True, run_count=1,
    )
    db.add(row)
    db.flush()
    return row.id


def _edit_log(db, user, age_days, state="held"):
    request = AssistantRequest(user_id=user.id, status="success")
    db.add(request)
    db.flush()
    held = state == "held"
    db.add(AssistantEditLog(
        request_id=request.id, user_id=user.id, created_at=NOW - timedelta(days=age_days),
        caller="studio_modal", outcome="changed", content_state=state,
        instruction="private ask" if held else None, post_before="private before" if held else None,
        post_after="private after" if held else None, truncated=False,
    ))
    db.flush()
    return request.id


def test_tombstones_older_than_ninety_days_are_purged_in_bounded_batches(db):
    user = make_user(db)
    old = {_tombstone(db, user, 91), _tombstone(db, user, 120)}
    recent = _tombstone(db, user, 89)
    cutoff = NOW - timedelta(days=retention.RETENTION_DAYS)
    assert retention.purge_studio_deletions(db, cutoff, batch=1) == 1
    assert retention.purge_studio_deletions(db, cutoff, batch=1) == 1
    assert retention.purge_studio_deletions(db, cutoff, batch=1) == 0
    db.expire_all()
    assert not [rid for rid in old if db.get(StudioDeletion, rid)]
    assert db.get(StudioDeletion, recent) is not None


def test_edit_logs_older_than_ninety_days_are_purged_in_any_state(db):
    user = make_user(db)
    old = [_edit_log(db, user, 91, state) for state in ("none", "expired", "deleted", "held")]
    recent = _edit_log(db, user, 89, "expired")
    cutoff = NOW - timedelta(days=retention.RETENTION_DAYS)
    assert retention.purge_assistant_edit_logs(db, cutoff, batch=3) == 3
    assert retention.purge_assistant_edit_logs(db, cutoff, batch=3) == 1
    db.expire_all()
    assert not [rid for rid in old if db.get(AssistantEditLog, rid)]
    assert db.get(AssistantEditLog, recent).content_state == "expired"
    assert db.get(AssistantRequest, recent) is not None


def test_nightly_cutoff_expires_text_before_it_turns_seven_days_old(db):
    user = make_user(db)
    aging = _edit_log(db, user, 6.5)
    fresh = _edit_log(db, user, 5)
    assert retention.expire_assistant_edit_content(db, retention.assistant_edit_cutoff(NOW)) == 1
    db.expire_all()
    expired = db.get(AssistantEditLog, aging)
    assert expired.content_state == "expired" and expired.instruction is None and expired.post_after is None
    assert db.get(AssistantEditLog, fresh).content_state == "held"


def test_a_batch_holds_its_bound_whatever_plan_postgres_picks(db):
    """A batch's LIMIT is read once. As `IN (SELECT … LIMIT n FOR UPDATE SKIP LOCKED)` a plan that rescans the
    subquery per row (a nested loop, picked by the table's statistics) skipped the rows it had just deleted and
    took the next ones: the open edition's CI purged four rows with a batch of three, and nothing bounded it."""
    from sqlalchemy import text

    user = make_user(db)
    old_logs = [_edit_log(db, user, 91 + i) for i in range(5)]
    old_tombs = [_tombstone(db, user, 91 + i) for i in range(5)]
    for knob in ("hashjoin", "mergejoin", "material", "hashagg", "sort", "indexscan", "bitmapscan"):
        db.execute(text(f"SET LOCAL enable_{knob} = off"))
    cutoff = NOW - timedelta(days=retention.RETENTION_DAYS)
    assert retention.purge_assistant_edit_logs(db, cutoff, batch=2) == 2
    assert retention.purge_studio_deletions(db, cutoff, batch=2) == 2
    db.expire_all()
    assert sum(db.get(AssistantEditLog, rid) is not None for rid in old_logs) == 3
    assert sum(db.get(StudioDeletion, rid) is not None for rid in old_tombs) == 3
