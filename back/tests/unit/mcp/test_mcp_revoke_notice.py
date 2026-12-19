"""A grant change that cancels an AI app's queued post tells the user.

Every path that revokes a grant or takes its publish scope cancels the rows the
app queued before the scheduled worker reaches them, so the worker's own
"not published" notice never fired: a Kimi user's post, revoked from inside
Kimi, silently did not go out. The cancel path now sends the same notice, with
the worker's dedup key, so a row is told about once.
"""
import pytest

from app.mcp import grant_store
from app.models.notification import Notification
from app.models.scheduled_post import ScheduledPost
from app.services.publish.notify import TYPE_SCHEDULE_SKIPPED
from app.utils.posts_list_url import posts_list_post_path
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401
from tests.unit.tasks.test_mcp_delivery_security import queued
from tests.unit.tasks.test_publish_attempt_clock import platform  # noqa: F401

pytestmark = pytest.mark.db


def _notes(db, user):
    db.expire_all()
    return db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == TYPE_SCHEDULE_SKIPPED,
    ).all()


def _change(db, user, grant, reason):
    if reason == "user":
        from app.services.mcp_grants import revoke_grant
        return revoke_grant(db, user, grant)["cancelled_schedules"]
    if reason == "scope_removed":
        from app.services.mcp_grants import update_grant_scopes
        return update_grant_scopes(
            db, user, grant, ["postory:read", "postory:drafts"])["cancelled_schedules"]
    if reason == "reconsent":
        from app.models.mcp_oauth import McpOAuthGrant
        old = db.get(McpOAuthGrant, grant)
        _, replaced, cancelled = grant_store.create_grant_replacing_with_counts(
            user.id, old.client_id, list(old.scopes), user.token_version or 0)
        assert replaced
        return cancelled
    return grant_store.revoke_grant(grant, reason)["cancelled_schedules"]


@pytest.mark.parametrize(
    "reason", ["client_revoke", "refresh_reuse", "reconsent", "scope_removed", "user"])
def test_cancelled_schedule_notifies_once(db, solo, fake_redis, platform, reason):
    from app.services.publish import notify
    from app.tasks.publisher import publish_scheduled_post

    user, _, grant = solo
    post, row = queued(db, solo, scheduled=True)
    row_id, post_id = row.id, post.id

    assert _change(db, user, grant, reason) == 1

    db.expire_all()
    assert db.get(ScheduledPost, row_id).status == "cancelled"
    (note,) = _notes(db, user)
    assert note.dedup_key == str(row_id)
    assert note.title == "A scheduled AI-app post to @me was not published"
    assert "no longer has permission" in note.body
    assert note.data["cta"] == posts_list_post_path(post_id)
    assert note.data["i18n"]["params"]["handle"] == "me"

    # The scheduled worker meets the cancelled row and stops; even its own
    # notice for the row lands on the same dedup key.
    publish_scheduled_post.apply(args=[str(row_id)])
    notify.notify_mcp_schedule_skipped(
        db, user_id=user.id, post_id=post_id, dedup_key=row_id,
        grant_id=grant, handle="me")
    assert len(_notes(db, user)) == 1
    assert platform == []


def test_revoke_with_nothing_queued_notifies_no_one(db, solo):
    user, _, grant = solo
    assert grant_store.revoke_grant(grant, "client_revoke")["cancelled_schedules"] == 0
    assert _notes(db, user) == []


def test_notify_cancelled_is_callable_for_one_grant(db, solo):
    """The backfill shape: one grant id and its already-cancelled row ids. A
    row of another grant is never notified through this grant."""
    from app.services.publish.mcp_cancel import notify_cancelled

    user, _, grant = solo
    _, row = queued(db, solo, scheduled=True)
    row.status = "cancelled"
    db.commit()
    import uuid
    assert notify_cancelled(db, uuid.uuid4(), [row.id]) == 0
    assert notify_cancelled(db, grant, [row.id]) == 1
    assert notify_cancelled(db, grant, [row.id]) == 1  # dedup: still one row
    assert len(_notes(db, user)) == 1
