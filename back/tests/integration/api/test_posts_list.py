"""GET /api/posts?status=scheduled — the lazy self-heal that reconciles a parent
Post out of ``"scheduled"`` when it has no live schedule row.

The self-heal exists to rescue posts that stranded in ``"scheduled"`` with zero
schedule rows (legacy data, a reconcile path that never fired). It must mirror
``app/services/post_status.py:ACTIVE_STATUSES`` exactly — a post that still has an
active row is NOT orphaned and must survive untouched.

The SQL status list omitted ``'reminded'``, so a reminder-mode post whose
reminder had fired (``scan_reminder_overdue`` flips the row ``pending -> reminded``)
was treated as orphaned. A plain page view then rewrote ``Post.status`` to
``'draft'`` and the same request's ``WHERE status='scheduled'`` filter
dropped the post the user was just reminded to publish. These tests pin both the
narrowed behaviour (reminder rows survive) and the path the self-heal exists for
(genuinely rowless / published posts are still reconciled).
"""

from __future__ import annotations

from app.models.post import Post
from tests.factories import make_post, make_scheduled_post


def _get_scheduled(client, headers):
    resp = client.get("/api/posts?status=scheduled", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["posts"]


def test_scheduled_list_keeps_reminder_only_post(client, db, user, as_user, x_connection):
    """A reminder-mode post whose only row is 'reminded' must survive the
    self-heal — 'reminded' is an ACTIVE status, the post is not orphaned."""
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, x_connection, mode="reminder", status="reminded")
    db.commit()

    ids = [p["id"] for p in _get_scheduled(client, as_user)]
    assert str(post.id) in ids

    db.expire(post)
    assert db.get(Post, post.id).status == "scheduled"


def test_scheduled_list_heals_genuinely_orphaned_post(client, db, user, as_user):
    """The reason the self-heal exists: a post stranded in 'scheduled' with zero
    schedule rows is reconciled to 'draft' and drops out of the tab.
    The narrowing must not weaken this."""
    post = make_post(db, user, status="scheduled")  # no ScheduledPost rows
    db.commit()

    ids = [p["id"] for p in _get_scheduled(client, as_user)]
    assert str(post.id) not in ids

    db.expire(post)
    assert db.get(Post, post.id).status == "draft"


def test_scheduled_list_archives_published_only_post(client, db, user, as_user, x_connection):
    """A post whose only remaining row published is reconciled to 'archived',
    not 'draft' — the CASE branch the self-heal shares with reconcile."""
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, x_connection, status="published")
    db.commit()

    ids = [p["id"] for p in _get_scheduled(client, as_user)]
    assert str(post.id) not in ids

    db.expire(post)
    assert db.get(Post, post.id).status == "archived"


def test_scheduled_list_keeps_pending_post(client, db, user, as_user, x_connection):
    """The normal auto-mode case: a live 'pending' row keeps the post scheduled.
    Guards against the narrowing accidentally dropping the common path."""
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, x_connection, mode="auto", status="pending")
    db.commit()

    ids = [p["id"] for p in _get_scheduled(client, as_user)]
    assert str(post.id) in ids

    db.expire(post)
    assert db.get(Post, post.id).status == "scheduled"


def test_scheduled_list_keeps_cancelled_only_post(client, db, user, as_user, x_connection):
    """A terminal cancelled/skipped row keeps the post visible in the Scheduled
    tab (status chip), so it must survive the self-heal — this path already
    worked and the fix must leave it intact."""
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, x_connection, status="cancelled")
    db.commit()

    ids = [p["id"] for p in _get_scheduled(client, as_user)]
    assert str(post.id) in ids

    db.expire(post)
    assert db.get(Post, post.id).status == "scheduled"
