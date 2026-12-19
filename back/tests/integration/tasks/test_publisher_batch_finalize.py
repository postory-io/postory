"""`_finalize_publish_batch` — who archives a multi-account direct batch.

A direct batch archives its parent post only when EVERY row is terminal, at least
one succeeded, and no still-active ScheduledPost remains for that post (so a fast
direct publish can't hide a queued future delivery from the calendar). Every branch
here guards the Scheduled tab: a wrong early-return re-offers a published post,
and a missing tenant filter archives another user's post.
"""

from __future__ import annotations

import uuid

import pytest

from app.tasks.publisher import _finalize_publish_batch
from tests.factories import (
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_x_connection,
)

pytestmark = pytest.mark.db


def _batch(db, user, post, conn, statuses):
    batch_id = uuid.uuid4()
    for status in statuses:
        make_publish_task(
            db, user, post=post, connection=conn, status=status, batch_id=batch_id
        )
    return batch_id


def test_all_success_archives(db, user):
    """Every row succeeded, no schedules left — the post archives."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="draft")
    batch_id = _batch(db, user, post, conn, ["success", "success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "archived"


def test_pending_row_blocks_finalize(db, user):
    """A batch that isn't fully terminal returns early — nothing is archived
    until the last row lands."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="draft")
    batch_id = _batch(db, user, post, conn, ["success", "success", "pending"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "draft"


def test_all_failed_does_not_archive(db, user):
    """Nothing published means nothing to archive — an all-failed batch leaves the
    post exactly as it was."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="draft")
    batch_id = _batch(db, user, post, conn, ["failed", "failed", "failed"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "draft"


def test_partial_success_still_archives(db, user):
    """One success among terminal rows is enough to archive — a partially
    successful batch is still a published post."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="draft")
    batch_id = _batch(db, user, post, conn, ["success", "success", "failed"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "archived"


def test_empty_batch_is_a_noop(db, user):
    """A batch id with zero rows must return quietly, not crash."""
    post = make_post(db, user, status="draft")

    _finalize_publish_batch(db, uuid.uuid4(), post.id, user.id)

    assert post.status == "draft"


def test_rows_under_another_user_are_invisible(db, user, second_user):
    """The status query is tenant-scoped: another user's success rows must not
    archive this caller's post."""
    conn_b = make_x_connection(db, second_user)
    post = make_post(db, user, status="draft")
    batch_id = _batch(db, second_user, post, conn_b, ["success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "draft"


def test_active_pending_schedule_blocks_archive(db, user):
    """A queued future delivery must keep the post in Scheduled — the fast direct
    batch may not archive over a pending ScheduledPost."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, conn, status="pending")
    batch_id = _batch(db, user, post, conn, ["success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "scheduled"


def test_failed_schedule_counts_as_active(db, user):
    """``failed`` is in ACTIVE_STATUSES, so a failed ScheduledPost still blocks the
    archive — the user must be able to see and fix it in the Scheduled tab.

    On another account: a success on the failed row's own account after it
    supersedes it (``delivery_supersede``) and the post archives."""
    conn = make_x_connection(db, user)
    other = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, other, status="failed")
    batch_id = _batch(db, user, post, conn, ["success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "scheduled"


def test_cancelled_schedule_does_not_block(db, user):
    """A cancelled schedule is terminal and NOT active, so it can't hold the post
    out of the archive."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, conn, status="cancelled")
    batch_id = _batch(db, user, post, conn, ["success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "archived"


def test_schedule_under_another_user_is_ignored(db, user, second_user):
    """The active-schedule query filters by user_id, so another tenant's pending
    schedule for the same post_id can't block this archive."""
    conn = make_x_connection(db, user)
    conn_b = make_x_connection(db, second_user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, second_user, post, conn_b, status="pending")
    batch_id = _batch(db, user, post, conn, ["success", "success"])

    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert post.status == "archived"


def test_already_archived_is_idempotent(db, user, monkeypatch):
    """Re-finalizing an already-archived post writes nothing (no second commit)."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="archived")
    batch_id = _batch(db, user, post, conn, ["success", "success"])

    commits: list = []
    real_commit = db.commit

    def _spy_commit():
        commits.append(1)
        return real_commit()

    monkeypatch.setattr(db, "commit", _spy_commit)
    _finalize_publish_batch(db, batch_id, post.id, user.id)

    assert commits == []  # archive block skipped, so no write
    assert post.status == "archived"


def test_session_only_post_is_a_quiet_noop(db, user):
    """A direct publish of a session-only post has no ``posts`` row; the archive is
    skipped and nothing crashes."""
    conn = make_x_connection(db, user)
    orphan_post_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    make_publish_task(
        db, user, post_id=orphan_post_id, connection=conn,
        status="success", batch_id=batch_id,
    )

    _finalize_publish_batch(db, batch_id, orphan_post_id, user.id)

