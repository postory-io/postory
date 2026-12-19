"""The Plan tab opens on the week of this chat's first post (``studio_plan.chat_first_at``).

The chat's earliest delivery or dated draft at or after the window's start, on the
chat's accounts, however far ahead; None when it has none there. Another chat's
posts, an undated draft, a cancelled delivery and anything before the start do not
count. No model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.api.routes.sessions_plan import _plan
from app.services.studio_plan import chat_first_at
from tests.factories import make_bluesky_connection, make_post, make_scheduled_post, make_user, make_x_connection

pytestmark = pytest.mark.db

D = timedelta(days=1)


def _monday() -> datetime:
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=today.weekday())


def test_the_first_post_of_this_chat_however_far_ahead(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    week = _monday()
    ours_late = make_post(db, user, social_connection_id=conn.id, status="draft", event_date=week + 30 * D)
    ours = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, ours, conn, scheduled_at=week + 9 * D)
    other_chat = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, other_chat, conn, scheduled_at=week + 1 * D)
    cancelled = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, cancelled, conn, scheduled_at=week + 2 * D, status="cancelled")
    past = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, past, conn, scheduled_at=week - 3 * D)
    db.commit()

    mine = [str(p.id) for p in (ours_late, ours, cancelled, past)]
    assert chat_first_at(db, user, [conn.id], week, mine) == week + 9 * D
    # A dated draft earlier than the delivery wins.
    ours_late.event_date = week + 8 * D
    db.commit()
    assert chat_first_at(db, user, [conn.id], week, mine) == week + 8 * D


def test_none_without_a_dated_or_scheduled_post_on_the_chats_accounts(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    bsky = make_bluesky_connection(db, user)
    week = _monday()
    at = week + 2 * D
    undated = make_post(db, user, social_connection_id=conn.id, status="draft", event_date=at, created_at=at)
    elsewhere = make_post(db, user, social_connection_id=bsky.id, status="draft", event_date=week + 3 * D)
    db.commit()
    mine = [str(undated.id), str(elsewhere.id)]
    assert chat_first_at(db, user, [conn.id], week, mine) is None
    assert chat_first_at(db, user, [conn.id], week, []) is None
    assert chat_first_at(db, user, [bsky.id], week, mine) == week + 3 * D


def test_the_plan_response_carries_it(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    week = _monday()
    post = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, post, conn, scheduled_at=week + 10 * D)
    db.commit()
    state = {"posts": [{"id": "p1", "saved_draft_id": str(post.id)}]}

    plan = _plan(db, user, state, [str(conn.id)], week, 7)
    assert plan.chat_first_at == week + 10 * D
    assert not any(item.post_id == str(post.id) for item in plan.items)
    assert _plan(db, user, {"posts": []}, [str(conn.id)], week, 7).chat_first_at is None


def test_any_chats_first_post_ahead_when_none_is_named(db):
    """Sunday night the tab showed the empty week ending while a post (from
    another chat) went out on Thursday. ``None``: any post on the chat's accounts."""
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    week = _monday()
    other_chat = make_post(db, user, social_connection_id=conn.id, status="draft")
    make_scheduled_post(db, user, other_chat, conn, scheduled_at=week + 10 * D)
    db.commit()

    assert chat_first_at(db, user, [conn.id], week, []) is None
    assert chat_first_at(db, user, [conn.id], week, None) == week + 10 * D
