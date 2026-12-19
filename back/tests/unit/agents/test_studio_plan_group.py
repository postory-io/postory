"""GET /plan answers each post whole (``studio_plan_group``): the accounts outside
the chat or the filter, the files, who made it and the exact status; slots off; a disconnected account."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.api.routes.sessions_plan import _plan
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_media,
    make_post_segment,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db

H = timedelta(hours=1)


def _start() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


@pytest.fixture()
def accounts(db):
    user = make_user(db)
    return user, make_x_connection(db, user, platform_user_id="1", platform_username="me"), make_bluesky_connection(db, user)


def _read(db, user, ids, start, state=None):
    db.commit()
    db.expire_all()
    return _plan(db, user, state or {"posts": []}, [str(i) for i in ids], start, 8)


def test_an_x_only_chat_names_the_posts_other_account(db, accounts):
    user, x, bsky = accounts
    at = _start() + 10 * H
    post = make_post(db, user, social_connection_id=x.id, status="scheduled", content="both")
    on_x = make_scheduled_post(db, user, post, x, scheduled_at=at)
    on_bsky = make_scheduled_post(db, user, post, bsky, scheduled_at=at, status="failed", failure_code="token_expired")
    # Another time, a cancel, and a post of the other account alone: none of this card's.
    other = make_post(db, user, social_connection_id=bsky.id, status="scheduled")
    make_scheduled_post(db, user, other, bsky, scheduled_at=at)
    make_scheduled_post(db, user, post, bsky, scheduled_at=at + 3 * H, status="cancelled")

    plan = _read(db, user, [x.id], _start())
    assert [a.id for a in plan.accounts] == [str(x.id)]
    assert [i.id for i in plan.items if i.kind != "slot"] == [str(on_x.id)]
    assert {i.connection_id for i in plan.items if i.kind == "slot"} <= {str(x.id)}
    (row,) = plan.group_items
    assert (row.id, row.connection_id, row.status, row.failure_code) == (
        str(on_bsky.id), str(bsky.id), "failed", "token_expired")
    assert [a.id for a in plan.group_accounts] == [str(bsky.id)]
    # Both accounts asked: both rows are the plan's own.
    both = _read(db, user, [x.id, bsky.id], _start())
    assert both.group_items == [] and both.group_accounts == []


def test_a_dated_draft_names_its_other_targets(db, accounts):
    user, x, bsky = accounts
    gone = str(uuid4())
    draft = make_post(
        db, user, social_connection_id=x.id, status="draft", event_date=_start() + 9 * H, content="d",
        per_connection_settings={str(bsky.id): {"target": True}, gone: {"target": True}},
    )
    plan = _read(db, user, [x.id], _start())
    assert [(i.id, i.connection_id) for i in plan.group_items] == [(f"draft:{draft.id}:{bsky.id}", str(bsky.id))]
    assert plan.group_items[0].at == draft.event_date


def test_each_row_carries_its_files_source_and_exact_status(db, accounts):
    user, x, _bsky = accounts
    at = _start() + 10 * H
    photo = make_post(db, user, social_connection_id=x.id, status="scheduled", content="")
    make_post_media(db, photo, public_url="https://cdn.test/2.jpg", position=1)
    make_post_media(db, photo, public_url="https://cdn.test/1.jpg", position=0)
    make_post_media(db, photo, public_url="https://cdn.test/gone.jpg", position=2, status="removed")
    make_scheduled_post(db, user, photo, x, scheduled_at=at, mode="reminder", created_via="studio")
    thread = make_post(db, user, social_connection_id=x.id, status="draft", event_date=at + H, content="one", created_via="mcp")
    part = make_post_segment(db, thread, position=1, content="two")
    make_post_media(db, thread, segment_id=part.id, media_type="video", public_url="https://cdn.test/v.mp4", duration_seconds=4.0)

    items = [i for i in _read(db, user, [x.id], _start()).items if i.kind != "slot"]
    queued, draft = items
    assert [m.url for m in queued.media] == ["https://cdn.test/1.jpg", "https://cdn.test/2.jpg"]
    assert (queued.mode, queued.created_via, queued.platform_deleted, queued.superseded) == ("reminder", "studio", False, False)
    assert [(m.url, m.media_type, m.duration_seconds) for m in draft.media] == [("https://cdn.test/v.mp4", "video", 4.0)]
    assert (draft.created_via, draft.mode) == ("mcp", None)


def test_a_frozen_copy_shows_the_files_it_sends(db, accounts):
    user, x, _bsky = accounts
    post = make_post(db, user, social_connection_id=x.id, status="scheduled")
    kept = make_post_media(db, post, public_url="https://cdn.test/approved.jpg", position=1)
    make_post_media(db, post, public_url="https://cdn.test/added.jpg", position=0)
    make_scheduled_post(
        db, user, post, x, scheduled_at=_start() + 10 * H, created_via="mcp",
        parts_confirmed_at=datetime.now(timezone.utc), resolved_parts=[{"text": "ok", "media_ids": [str(kept.id)]}],
    )
    (row,) = [i for i in _read(db, user, [x.id], _start()).items if i.kind != "slot"]
    assert [m.url for m in row.media] == ["https://cdn.test/approved.jpg"]


def test_slots_off_and_accounts_gone_are_said(db, accounts):
    user, x, bsky = accounts
    db.add(ConnectionPublishPrefs(connection_id=bsky.id, user_id=user.id, slots_enabled=False))
    state = {"posts": [], "social_connection_id": str(x.id), "social_connection_ids": [str(x.id), str(uuid4())]}
    plan = _read(db, user, [x.id, bsky.id], _start(), state)
    assert plan.slots_off == [str(bsky.id)]
    assert plan.disconnected == 1
