"""``archive_post_if_settled`` — the one rule both direct-publish paths share.

A post that has just gone out is archived only when no schedule row still needs
attention; otherwise it stays in Scheduled for the scheduled publisher to finish
and reconcile. Before this guard covered the single-publish path, "Post now,
keep deliveries" archived the post and left its pending rows live — invisible in
the Scheduled tab, still counted on the badge, and still fired.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.tasks.publisher import archive_post_if_settled


@pytest.fixture()
def post(db, test_user: User) -> Post:
    row = Post(
        id=uuid.uuid4(), user_id=test_user.id, content="guard", status="scheduled"
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def connection(db, test_user: User) -> SocialConnection:
    row = SocialConnection(
        id=uuid.uuid4(),
        user_id=test_user.id,
        platform="threads",
        platform_username=f"guard_{uuid.uuid4().hex[:8]}",
        access_token="fake-token",
    )
    db.add(row)
    db.flush()
    return row


def _row(db, post, connection, status):
    row = ScheduledPost(
        post_id=post.id,
        social_connection_id=connection.id,
        user_id=post.user_id,
        scheduled_at=datetime.now(timezone.utc) + timedelta(hours=1),
        status=status,
    )
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize("live", ["pending", "publishing", "failed", "reminded"])
def test_live_row_keeps_post_scheduled(db, post, connection, live):
    _row(db, post, connection, live)
    assert archive_post_if_settled(db, post.id, post.user_id) is False
    db.refresh(post)
    assert post.status == "scheduled"


@pytest.mark.parametrize("settled", ["published", "cancelled", "skipped"])
def test_settled_rows_archive(db, post, connection, settled):
    _row(db, post, connection, settled)
    assert archive_post_if_settled(db, post.id, post.user_id) is True
    db.refresh(post)
    assert post.status == "archived"


def test_no_rows_archives_and_is_idempotent(db, post):
    assert archive_post_if_settled(db, post.id, post.user_id) is True
    assert archive_post_if_settled(db, post.id, post.user_id) is True
    db.refresh(post)
    assert post.status == "archived"


def test_foreign_post_is_untouched(db, post):
    assert archive_post_if_settled(db, post.id, uuid.uuid4()) is False
    db.refresh(post)
    assert post.status == "scheduled"
