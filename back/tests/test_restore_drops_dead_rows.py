"""A chat restore leaves no cancelled delivery row under the post; a chat duplicate at a full
media library is refused, never an error.

``studio_archive.restore_archived`` re-armed the cancelled rows whose time was ahead and left a passed or
refused one ``cancelled`` under the draft — the Calendar drew the post twice (a Draft card and a
"Cancelled" one), against ``posts.archive.return_to_draft``'s invariant (a draft has zero schedule rows).
``studio_post_ops.duplicate`` caught only ``HTTPException``; ``duplicate_post``'s ``LimitExceeded``
(``media_library_full``) escaped.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.plan_limits import LimitExceeded
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _archived(db, user, *, times):
    """A scheduled post with one pending row per time in ``times`` (offsets from now), archived by the
    chat's path (``archive_with_deliveries``): the post, its rows, the chat card."""
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from tests.factories.adk_sessions import make_session_post

    make_credit_purchase(db, user, credits=50)
    scheduled_day = datetime.now(timezone.utc) + timedelta(days=1)
    post = make_post(db, user, content="hello", status="scheduled")
    post.event_date = scheduled_day + timedelta(days=2)
    rows = []
    for offset in times:
        x = make_x_connection(db, user)
        post.social_connection_id = post.social_connection_id or x.id
        rows.append(make_scheduled_post(db, user, post, x, status="pending",
                                        scheduled_at=scheduled_day))
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(post.social_connection_id),
                             saved_draft_id=str(post.id))
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"]
    for row, offset in zip(rows, times):  # each row's own time, now that the archive cancelled it
        row.scheduled_at = datetime.now(timezone.utc) + offset
    db.commit()
    return post, rows, state["archived_posts"][-1], scheduled_day


def _rows(db, post):
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).all()


def test_a_restore_with_a_passed_row_leaves_a_draft_with_no_cancelled_row(db, user, fake_redis):
    from app.services.studio_archive import restore_card

    post, [row], card, scheduled_day = _archived(db, user, times=[-timedelta(hours=1)])
    row_id = row.id

    result = restore_card(db, user, dict(card))

    assert result.ok and [q["scheduled_post_id"] for q in result.params["passed"]] == [str(row_id)]
    assert _rows(db, post) == []
    back = db.get(Post, post.id)
    assert back.status == "draft"
    # the day it was last scheduled for (set at archive time), never the dropped row's passed time
    assert back.event_date.date() == scheduled_day.date()


def test_a_restore_with_a_refused_row_leaves_a_draft_with_no_cancelled_row(db, user, fake_redis, monkeypatch):
    from app.services import scheduled_posts_write
    from app.services.studio_archive import restore_card

    post, [row], card, _day = _archived(db, user, times=[timedelta(days=1)])

    def at_cap(*_a, **_k):
        raise LimitExceeded("limit_exceeded", "scheduled_posts", 10, 10, "free")

    monkeypatch.setattr(scheduled_posts_write, "check_scheduled_posts_limit", at_cap)
    kept, row_id = dict(card), row.id
    result = restore_card(db, user, kept)

    assert result.ok and [q["scheduled_post_id"] for q in result.params["refused"]] == [str(row_id)]
    assert "cancelled_delivery_ids" not in kept and "cancelled_delivery_post_ids" not in kept  # no retry kept
    assert _rows(db, post) == []
    assert db.get(Post, post.id).status == "draft"


def test_a_re_armed_post_keeps_only_its_live_row(db, user, fake_redis):
    from app.services.studio_archive import restore_card

    post, [live, gone], card, _day = _archived(db, user, times=[timedelta(days=1), -timedelta(hours=1)])
    make_scheduled_post(db, user, post, make_x_connection(db, user), status="cancelled",
                                scheduled_at=datetime.now(timezone.utc) + timedelta(days=2))
    db.commit()

    live_id = live.id
    result = restore_card(db, user, dict(card))

    assert [q["scheduled_post_id"] for q in result.params["rearmed"]] == [str(live_id)]
    assert [(r.id, r.status) for r in _rows(db, post)] == [(live_id, "pending")]  # gone and older dropped
    assert db.get(Post, post.id).status == "scheduled"


def test_a_restore_keeps_a_cancelled_row_that_holds_a_live_thread_part(db, user, fake_redis):
    """``rows_to_keep_clause``: a row whose thread parts went out is the only record of them."""
    from app.services.studio_archive import restore_archived

    x = make_x_connection(db, user)
    post = make_post(db, user, content="hello", status="archived", social_connection_id=x.id)
    part = make_scheduled_post(db, user, post, x, status="cancelled",
                               scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1))
    part.published_part_count = 1
    db.commit()

    part_id = part.id
    restore_archived(db, user, post.id, [part_id])

    assert [r.id for r in _rows(db, post)] == [part_id]


def test_a_chat_duplicate_at_a_full_media_library_is_refused_and_saves_no_draft(db, user, monkeypatch):
    from app.services import studio_post_ops

    source = make_post(db, user, content="hello", status="draft")
    db.commit()
    before = db.query(Post).filter(Post.user_id == user.id).count()

    def full(*_a, **_k):
        raise LimitExceeded("media_library_full", "media_storage_bytes", 10, 10, "free")

    monkeypatch.setattr("app.services.posts.duplicate.copy_post_media", full)
    result, copy = studio_post_ops.duplicate(db, user, source.id)

    assert (result.ok, result.code, copy) == (False, "media_library_full", None)
    assert db.query(Post).filter(Post.user_id == user.id).count() == before


def test_a_chat_duplicate_of_an_unsaved_card_at_a_full_library_adds_no_card(db, user, monkeypatch, fake_redis):
    """The card's shadow copy (its photos) was refused, yet a card without them was added and the
    reply said "duplicated"."""
    from app.agents.graph.pipeline.schedule_ops import _Run
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from tests.factories.adk_sessions import make_session_post

    shadow = make_post(db, user, content="hello", status="session_shadow")
    db.commit()
    card = make_session_post(post="hello", db_post_id=str(shadow.id))
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    before = db.query(Post).filter(Post.user_id == user.id).count()

    def full(*_a, **_k):
        raise LimitExceeded("media_library_full", "media_storage_bytes", 10, 10, "free")

    monkeypatch.setattr("app.services.posts.duplicate.copy_post_media", full)
    run = _Run(db, user, state)
    run.run(ScheduleOp(action="duplicate", list="board", position=1))

    [result] = run.results
    assert (result["ok"], result["code"], result["session_post_id"]) == (False, "media_library_full", card["id"])
    assert [p["id"] for p in state["posts"]] == [card["id"]]  # no copy without its photos
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
