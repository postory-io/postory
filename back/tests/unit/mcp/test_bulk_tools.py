"""The batch tools (``mcp/tools_bulk.py``): one call, every item checked,
those that pass applied.

A batch runs in ONE call — no preview, no
token, no yes.
What would be invisible if it broke:

* an eleventh item is refused with the instruction to split;
* a refused item is answered on its own line and the rest still apply;
* a schedule batch counts its own earlier items against the account's pace;
* a schedule batch past the balance is refused whole, nothing queued;
* a cancel batch is one account: an item on a second account is refused alone,
  and a hidden account's item stays ``not_found``;
* browser approval governs publishing only: a batch schedules with it on;
* reschedule moves a queued delivery in place.

The tools open their own ``SessionLocal`` on this test's connection, so
``db.expire_all()`` is how this session sees what they wrote.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_connection, make_post, make_scheduled_post, make_user, make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    dispatched,
    solo,
)

pytestmark = pytest.mark.db


async def _refused(call) -> dict:
    with pytest.raises(ToolError) as raised:
        await call
    return _error(raised)


def _status(db, post) -> str:
    db.expire_all()
    return db.get(Post, post.id).status


async def test_more_than_ten_items_is_refused_with_the_split_instruction(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_drafts

    user, _connection, _grant = solo
    items = [{"post_id": str(make_post(db, user, content=f"p{i}").id)} for i in range(11)]

    body = await _refused(bulk_drafts(action="archive", items=items))

    assert body["code"] == "invalid_argument"
    assert "at most 10" in body["message"]


async def test_archive_batch_refuses_a_scheduled_post_and_applies_the_rest(
    db, fake_redis, solo
):
    from app.mcp.tools_bulk import bulk_drafts

    user, connection, _grant = solo
    free = [make_post(db, user, content="one"), make_post(db, user, content="two")]
    queued = make_post(db, user, content="three", status="scheduled")
    make_scheduled_post(db, user, queued, connection, scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2))

    body = await bulk_drafts(
        action="archive", items=[{"post_id": str(post.id)} for post in (*free, queued)]
    )

    assert [line["ok"] for line in body["results"]] == [True, True, False]
    assert body["results"][2]["error"]["code"] == "conflict"
    assert (body["applied"], body["refused"]) == (2, 1)
    assert "bulk_token" not in body and "confirmation_token" not in body
    assert [_status(db, post) for post in free] == ["archived", "archived"]
    assert _status(db, queued) == "scheduled"


async def test_delete_batch_removes_drafts_in_one_call(db, fake_redis, solo):
    """REST-only (``bulk_delete_drafts``, ``POST
    /api/v1/drafts/bulk`` action ``delete``)."""
    import app.main  # noqa: F401 — registers the REST-only operations
    from app.api.v1_invoke import run_operation
    from app.mcp.auth import resolve_caller

    user, _connection, _grant = solo
    ids = [make_post(db, user, content=f"gone {i}").id for i in range(3)]

    body = await run_operation(
        "bulk_delete_drafts", resolve_caller(), items=[{"post_id": str(i)} for i in ids]
    )

    assert body["applied"] == 3
    db.expire_all()
    assert db.query(Post).filter(Post.id.in_(ids)).count() == 0


async def test_bulk_run_refuses_an_unknown_action_before_touching_a_post(db, fake_redis, solo):
    """Anything but archive used to fall into the permanent delete."""
    from app.mcp import bulk_drafts_ops
    from app.mcp.auth import resolve_caller
    from app.mcp.errors import McpFailure

    user, _connection, _grant = solo
    post = make_post(db, user, content="kept")

    with pytest.raises(McpFailure) as raised:
        bulk_drafts_ops.run(resolve_caller(), {"action": "purge", "post_ids": [post.id]})

    assert raised.value.code == "invalid_argument"
    assert _status(db, post) == "draft"


def _short_user(db, monkeypatch, balance: float):
    """A user with one X account and exactly ``balance`` credits to spend."""
    from app.services.publish_credits import publish_credits_available
    from tests.factories import make_credit_purchase

    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    top_up = balance - publish_credits_available(db, user)
    purchase = make_credit_purchase(db, user, credits=top_up)
    assert publish_credits_available(db, user) == balance
    return user, purchase


def _three_items(db, user) -> list[dict]:
    posts = [make_post(db, user, content=f"credit batch {i}") for i in range(3)]
    # 20 minutes apart: the account's pace never refuses one.
    return [{"post_id": str(p.id), "scheduled_at": _soon(60 + 20 * i)} for i, p in enumerate(posts)]


async def test_browser_approval_does_not_hold_a_schedule_batch(db, fake_redis, solo):
    """The browser approval setting governs publishing now only."""
    from app.mcp.tools_bulk import bulk_deliveries

    user, _connection, _grant = solo
    user.mcp_require_browser_approval = True
    db.commit()
    posts = [make_post(db, user, content=f"approve me {i}") for i in range(2)]

    body = await bulk_deliveries(
        action="schedule",
        items=[{"post_id": str(p.id), "scheduled_at": _soon(60 + 20 * i)} for i, p in enumerate(posts)],
    )

    assert body["applied"] == 2
    assert "approval_url" not in body
    db.expire_all()
    assert db.query(ScheduledPost).count() == 2


async def test_a_cancel_batch_is_one_account(db, fake_redis, solo, meta_preview):
    """Never two accounts in one answer. The first item
    that passes sets the account; a later item on another account is refused
    as its own error, while an item on a platform the tools do not publish to
    (Instagram) still reads as missing, never as "another account"."""
    from app.mcp.tools_bulk import bulk_deliveries

    user, connection, _grant = solo
    other = make_x_connection(db, user, platform_user_id="2", platform_username="beta")
    instagram = make_connection(db, user, platform="instagram", platform_user_id="7")
    at = datetime.now(timezone.utc) + timedelta(hours=3)
    rows = [
        make_scheduled_post(db, user, make_post(db, user, content=f"queued {i}", status="scheduled"),
                            conn, scheduled_at=at + timedelta(minutes=20 * i))
        for i, conn in enumerate((connection, other, connection, instagram))
    ]
    db.commit()

    body = await bulk_deliveries(
        action="cancel",
        items=[{"scheduled_post_id": str(row.id), "return_to_draft": True} for row in rows],
    )

    assert [line["ok"] for line in body["results"]] == [True, False, True, False]
    refused = body["results"][1]["error"]
    assert refused["code"] == "invalid_argument"
    assert (refused["handle"], refused["batch_handle"]) == ("beta", "me")
    assert body["results"][3]["error"]["code"] == "not_found"
    first, second = rows[0].id, rows[1].id
    first_post = rows[0].post_id
    db.expire_all()
    assert db.query(ScheduledPost).filter_by(id=first).first() is None
    assert db.get(ScheduledPost, second).status == "pending"
    assert db.get(Post, first_post).status == "draft"


async def test_a_cancel_past_the_hourly_delete_limit_stays_scheduled(
    db, fake_redis, solo, monkeypatch
):
    """The bucket is taken before the write: a line that says rate_limited is a
    post that is still queued."""
    from app.config import settings
    from app.mcp.tools_bulk import bulk_deliveries

    monkeypatch.setattr(settings, "mcp_delete_hourly_cap", 1)
    user, connection, _grant = solo
    at = datetime.now(timezone.utc) + timedelta(hours=3)
    rows = [
        make_scheduled_post(db, user, make_post(db, user, content=f"queued {i}", status="scheduled"),
                            connection, scheduled_at=at + timedelta(minutes=20 * i))
        for i in range(2)
    ]
    db.commit()
    first, second, second_post = rows[0].id, rows[1].id, rows[1].post_id

    body = await bulk_deliveries(
        action="cancel",
        items=[{"scheduled_post_id": str(row.id), "return_to_draft": True} for row in rows],
    )

    assert [line["ok"] for line in body["results"]] == [True, False]
    assert body["results"][1]["error"]["code"] == "rate_limited"
    assert body["applied"] == 1
    db.expire_all()
    assert db.query(ScheduledPost).filter_by(id=first).first() is None
    assert db.get(ScheduledPost, second).status == "pending"
    assert db.get(Post, second_post).status == "scheduled"


async def test_a_reschedule_batch_moves_deliveries_in_place(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_deliveries

    user, connection, _grant = solo
    at = datetime.now(timezone.utc) + timedelta(hours=3)
    rows = [
        make_scheduled_post(db, user, make_post(db, user, content=f"move {i}", status="scheduled"),
                            connection, scheduled_at=at + timedelta(minutes=20 * i))
        for i in range(2)
    ]
    db.commit()
    later = [at + timedelta(days=1, minutes=20 * i) for i in range(2)]

    body = await bulk_deliveries(
        action="reschedule",
        items=[{"scheduled_post_id": str(r.id), "scheduled_at": t.isoformat()} for r, t in zip(rows, later)],
    )

    assert body["applied"] == 2, body
    db.expire_all()
    assert [db.get(ScheduledPost, r.id).scheduled_at for r in rows] == later
