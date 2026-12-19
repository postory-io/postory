"""The day a restored post sits on: ``return_to_draft`` — the web's
Restore / Back to Draft, MCP ``restore_draft``, ``POST /api/v1/drafts/{id}/restore`` — and
the Postory Agent's ``restore_archived`` by the same rule.

* rows dropped: the earliest dropped schedule time (only ``return_to_draft`` drops; the
  agent's restore keeps its cancelled rows for re-arm and never takes their time);
* nothing dropped, the post's own day today or later: kept (a planned future day was moved
  to today);
* nothing dropped, its day past: now (the 08-31 audit's case).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.scheduled_post import ScheduledPost
from app.services.posts import return_to_draft
from app.services.studio_archive import restore_archived
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection

pytestmark = pytest.mark.db


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _close(a: datetime, b: datetime) -> bool:
    return abs(_utc(a) - _utc(b)) < timedelta(seconds=5)


def test_dropped_rows_anchor_at_the_earliest_dropped_time(db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="archived", event_date=datetime.now(timezone.utc) + timedelta(days=30))
    first = datetime.now(timezone.utc) + timedelta(days=2)
    make_scheduled_post(db, user, post, conn, status="cancelled", scheduled_at=first + timedelta(hours=5))
    make_scheduled_post(db, user, post, conn, status="cancelled", scheduled_at=first)
    db.flush()

    post = return_to_draft(db, user, post)

    assert post.status == "draft"
    assert _close(post.event_date, first)


def test_nothing_dropped_keeps_a_future_day(db):
    user = make_user(db)
    planned = datetime.now(timezone.utc) + timedelta(days=19)
    post = make_post(db, user, status="archived", event_date=planned)
    db.flush()

    post = return_to_draft(db, user, post)

    assert post.status == "draft"
    assert _close(post.event_date, planned)


def test_nothing_dropped_keeps_today_even_an_earlier_hour(db):
    user = make_user(db)
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=1, second=0, microsecond=0)
    post = make_post(db, user, status="archived", event_date=today)
    db.flush()

    post = return_to_draft(db, user, post)

    assert _close(post.event_date, today)


def test_nothing_dropped_moves_a_past_day_to_now(db):
    user = make_user(db)
    post = make_post(db, user, status="archived", event_date=datetime.now(timezone.utc) - timedelta(days=21))
    db.flush()

    post = return_to_draft(db, user, post)

    assert post.status == "draft"
    assert _close(post.event_date, datetime.now(timezone.utc))


@pytest.mark.parametrize("offset, kept", [(timedelta(days=19), True), (timedelta(days=-21), False)])
def test_the_agents_restore_dates_by_the_same_rule(db, offset, kept):
    user = make_user(db)
    own = datetime.now(timezone.utc) + offset
    post = make_post(db, user, status="archived", event_date=own)
    db.flush()

    result = restore_archived(db, user, post.id)

    assert result.ok and result.code == "restored"
    db.refresh(post)
    assert post.status == "draft"
    assert _close(post.event_date, own if kept else datetime.now(timezone.utc))


@pytest.mark.parametrize("offset, kept", [(timedelta(days=25), True), (timedelta(days=-40), False)])
def test_the_agents_restore_never_takes_a_kept_rows_time(db, offset, kept):
    # Post history's Restore kept a cancelled row for re-arm; the draft moved onto its day. A row
    # not re-armed now leaves the post, and its time never moves the draft either.
    user = make_user(db)
    conn = make_x_connection(db, user)
    own = datetime.now(timezone.utc) + offset
    post = make_post(db, user, status="archived", event_date=own)
    row = make_scheduled_post(db, user, post, conn, status="cancelled",
                              scheduled_at=datetime.now(timezone.utc) + timedelta(days=4))
    db.flush()
    row_id = row.id

    result = restore_archived(db, user, post.id)

    assert result.ok
    db.refresh(post)
    assert db.query(ScheduledPost).filter(ScheduledPost.id == row_id).count() == 0  # no dead row under the draft
    assert _close(post.event_date, own if kept else datetime.now(timezone.utc))
