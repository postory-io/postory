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


def test_scheduled_list_keeps_a_post_with_a_live_or_terminal_row(client, db, user, as_user, x_connection):
    """A reminder-mode post whose only row is 'reminded' must survive the self-heal —
    'reminded' is an ACTIVE status, the post is not orphaned. So must the normal auto-mode
    'pending' one, and a cancelled one, which stays visible in the tab with its status chip."""
    kept = {}
    for mode, status in (("reminder", "reminded"), ("auto", "pending"), ("auto", "cancelled")):
        post = make_post(db, user, status="scheduled")
        make_scheduled_post(db, user, post, x_connection, mode=mode, status=status)
        kept[str(post.id)] = status
    db.commit()

    assert {p["id"] for p in _get_scheduled(client, as_user)} == set(kept)

    db.expire_all()
    for post_id, status in kept.items():
        assert db.get(Post, post_id).status == "scheduled", status


def test_scheduled_list_heals_a_post_with_nothing_left_to_send(client, db, user, as_user, x_connection):
    """The reason the self-heal exists: a post stranded in 'scheduled' with zero schedule
    rows is reconciled to 'draft', one whose only remaining row published to 'archived'
    (the CASE branch the self-heal shares with reconcile), and both drop out of the tab."""
    orphan = make_post(db, user, status="scheduled")  # no ScheduledPost rows
    published = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, published, x_connection, status="published")
    db.commit()

    assert _get_scheduled(client, as_user) == []

    db.expire_all()
    assert db.get(Post, orphan.id).status == "draft"
    assert db.get(Post, published.id).status == "archived"
