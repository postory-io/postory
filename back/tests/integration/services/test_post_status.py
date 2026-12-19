"""`reconcile_post_scheduled_status` — the draft ⇒ zero-rows invariant.

This helper is the single writer that decides whether a parent Post leaves the
"scheduled" state, and it is what stops the calendar from rendering the same post
twice (once as a schedule card, once as a draft item). The gaps the
existing matrix doesn't cover: the ``lock=True`` Postgres trap (FOR UPDATE + a
``lazy="joined"`` media relation), active-beats-published precedence, the missing
post, and the ``status != "scheduled"`` guard.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.post_status import ACTIVE_STATUSES, reconcile_post_scheduled_status
from tests.factories import (
    make_post,
    make_post_media,
    make_scheduled_post,
    make_x_connection,
)

pytestmark = pytest.mark.db


def test_lock_with_joined_media_does_not_raise(db, user):
    """``lock=True`` on a post that HAS media must not hit Postgres's "FOR UPDATE
    cannot be applied to the nullable side of an outer join" — the ``noload(Post.media)``
    + ``with_for_update(of=Post)`` pair is what keeps the lock path usable, and it's
    invisible until a scheduled post happens to carry an attachment."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_post_media(db, post, media_type="image")  # forces the joined media LEFT JOIN
    make_scheduled_post(db, user, post, conn, status="published")

    changed = reconcile_post_scheduled_status(db, post.id, lock=True)

    assert changed is True
    assert post.status == "archived"


def test_active_row_beats_published_row(db, user):
    """A published row next to a still-pending one must NOT archive the post: an
    active delivery outranks a finished one, or a queued future post vanishes."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    make_scheduled_post(db, user, post, conn, status="published")
    make_scheduled_post(db, user, post, conn, status="pending")

    changed = reconcile_post_scheduled_status(db, post.id)

    assert changed is False
    assert post.status == "scheduled"


def test_missing_post_returns_false_without_raising(db):
    """A post_id that no longer exists is reconciled to a no-op, not a crash — the
    scheduler calls this after deletes race."""
    changed = reconcile_post_scheduled_status(db, uuid.uuid4())
    assert changed is False


def test_non_scheduled_post_is_left_untouched(db, user):
    """The rule only runs while the post is "scheduled"; an already-archived post
    with a published row must not be rewritten (the guard is ``status != "scheduled"``)."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="archived")
    make_scheduled_post(db, user, post, conn, status="published")

    changed = reconcile_post_scheduled_status(db, post.id)

    assert changed is False
    assert post.status == "archived"


def test_active_statuses_constant(
) -> None:
    """``failed`` and ``reminded`` counting as active is load-bearing for both the
    reconciler and ``_finalize_publish_batch`` — pin the exact tuple."""
    assert ACTIVE_STATUSES == ("pending", "publishing", "failed", "reminded")
