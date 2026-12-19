"""Removing a draft: archive over MCP, a permanent delete only over REST.

Our rule: "remove" / "delete" means ``archive_draft``.
A permanent delete is only by the user's hand —
the REST API may (``DELETE /api/v1/drafts/{post_id}``, the REST-only operation
``delete_draft``), an AI app over MCP may not: no ``delete_draft`` tool, no
``bulk_drafts`` action ``delete``, and every archive answer gives the Archive
link (``archive_url``). Every case here is a line that would be invisible if
it broke:

* an archive lands the post in the web's Archived tab and says so, in the words
  the agent repeats to the user;
* a scheduled post, a queued delivery and a delivery in flight are refused by
  BOTH operations — neither cancels a delivery as a side effect;
* another user's post is ``not_found``, never archived;
* a permanent delete takes an archived post only when nothing of it ever went
  live — a delivered post's row is the only record of that delivery.

Split out of ``test_mcp_drafts.py`` with the tools themselves
(``mcp/tools_removal.py``); the fixtures are that file's, repeated.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import errors
from app.models.post import Post
from tests.factories import (
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp.test_mcp_adversarial_qa import call, wire  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


def _body(result: dict) -> dict:
    """The result without its ``acting_as`` stamp (``mcp/identity.py``).

    Every tool result carries that block now. Dropping it here keeps the
    assertions below EXACT equalities — the point of this file is that these
    two tools answer with these keys and no others.
    """
    return {k: v for k, v in result.items() if k != "acting_as"}


@pytest.fixture()
def solo(db, monkeypatch):
    """A user with exactly one X account, connected as an MCP caller."""
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, connection


def _archived(post_id: str, message: str) -> dict:
    """An archive's exact answer (``removal_ops.archived_answer``)."""
    from app.mcp.links import archive_url

    url = archive_url()
    return {
        "id": post_id,
        "status": "archived",
        "message": message,
        "archive_url": url,
        "note": (
            "restore_draft or the Postory Archive restores it. "
            f"Only the user can delete it permanently, by hand in the Archive: {url}"
        ),
        "hint_id": "delete_in_archive",
    }


async def _delete(post_id: str) -> dict:
    """The REST-only ``delete_draft`` operation, through the guard as
    ``DELETE /api/v1/drafts/{post_id}`` runs it."""
    import app.main  # noqa: F401 — registers the REST-only operations
    from app.api.v1_invoke import run_operation
    from app.mcp.auth import resolve_caller

    return await run_operation("delete_draft", resolve_caller(), post_id=post_id)


async def _delete_refused(post_id: str) -> dict:
    """The refusal's body (an ``McpFailure`` or the posts service's coded 409)."""
    with pytest.raises(Exception) as raised:
        await _delete(post_id)
    return errors.error_body(raised.value)


def _post(db, draft) -> Post:
    db.expire_all()
    return db.query(Post).filter(Post.id == uuid.UUID(draft["id"])).one()


# --------------------------------------------------------------------------- #
# archive
# --------------------------------------------------------------------------- #
async def test_archive_moves_a_draft_to_the_archive(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft
    from app.mcp.tools_removal import archive_draft

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]

    answer = _body(await archive_draft(post_id=created["id"]))
    assert answer == _archived(created["id"], "Post was moved to archive")
    assert answer["archive_url"].endswith("/calendar?view=list&status=archived")
    assert _post(db, created).status == "archived"
    # Still readable: archived is not deleted.
    assert (await get_draft(post_id=created["id"]))["draft"]["status"] == "archived"


async def test_archive_refuses_a_scheduled_post(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    post = _post(db, created)
    row = make_scheduled_post(db, user, post, connection, status="pending")
    post.status = "scheduled"
    db.flush()

    with pytest.raises(ToolError) as raised:
        await archive_draft(post_id=created["id"])
    body = _error(raised)
    assert body["code"] == "conflict"
    assert "cancel_scheduled" in body["hint"]
    db.expire_all()
    # Nothing cancelled behind the user's back: the web's archive would have.
    assert _post(db, created).status == "scheduled"
    assert row.status == "pending"


async def test_archive_is_refused_mid_publish(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    make_publish_task(
        db, user, post_id=uuid.UUID(created["id"]), connection=connection,
        status="pending",
    )

    with pytest.raises(ToolError) as raised:
        await archive_draft(post_id=created["id"])
    assert _error(raised)["code"] == "delivery_publishing"
    assert _post(db, created).status == "draft"


async def test_archive_refuses_another_users_post(db, fake_redis, solo):
    from app.mcp.tools_removal import archive_draft

    other = make_user(db)
    theirs_on = make_x_connection(db, other, platform_user_id="2")
    theirs = make_post(
        db, other, content="not yours", social_connection_id=theirs_on.id
    )
    db.flush()

    with pytest.raises(ToolError) as raised:
        await archive_draft(post_id=str(theirs.id))
    assert _error(raised)["code"] == "not_found"
    db.expire_all()
    assert db.get(Post, theirs.id).status == "draft"


async def test_archive_of_an_archived_post_answers_success_with_the_link(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    await archive_draft(post_id=created["id"])

    assert _body(await archive_draft(post_id=created["id"])) == _archived(
        created["id"], "Post is already in the archive"
    )


# --------------------------------------------------------------------------- #
# no permanent delete over MCP
# --------------------------------------------------------------------------- #
async def test_tools_list_has_no_permanent_delete():
    """``tools/list`` as served: no ``delete_draft``; ``bulk_drafts`` takes
    ``archive`` only."""
    from app.mcp.server import mcp

    served = {
        tool.name: tool.to_mcp_tool().model_dump(mode="json", by_alias=True)
        for tool in await mcp.list_tools()
    }
    assert "delete_draft" not in served
    action = served["bulk_drafts"]["inputSchema"]["properties"]["action"]
    assert action.get("enum", [action.get("const")]) == ["archive"]


async def test_bulk_drafts_refuses_delete_as_invalid_argument(db, wire):
    """Over the wire (the SDK's schema) and in-process (the body's own check)."""
    from app.mcp.tools_bulk import bulk_drafts

    post = make_post(db, wire[1], content="kept")
    db.flush()
    items = [{"post_id": str(post.id)}]

    error, response = await call(wire, "bulk_drafts", {"action": "delete", "items": items})
    assert error and "invalid_argument" in response
    assert "only the user can delete a post that never went out, by hand in the Postory Archive" in response
    with pytest.raises(ToolError) as raised:
        await bulk_drafts(action="delete", items=items)
    assert _error(raised)["code"] == "invalid_argument"
    assert "Postory Archive" in _error(raised)["hint"]
    db.expire_all()
    assert db.get(Post, post.id).status == "draft"


# --------------------------------------------------------------------------- #
# permanent delete — the REST-only operation
# --------------------------------------------------------------------------- #
async def test_delete_is_refused_mid_publish(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    make_publish_task(
        db, user, post_id=uuid.UUID(created["id"]), connection=connection,
        status="pending",
    )

    assert (await _delete_refused(created["id"]))["code"] == "delivery_publishing"
    # Still there: the refusal is not a partial delete.
    assert (await get_draft(post_id=created["id"]))["draft"]["id"] == created["id"]


async def test_delete_is_refused_while_a_delivery_is_queued(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    make_scheduled_post(db, user, _post(db, created), connection, status="pending")

    body = await _delete_refused(created["id"])
    assert body["code"] == "conflict"
    assert body["hint_id"] == "cancel_delivery_first"


@pytest.mark.parametrize("status", ["archived", "draft"])
@pytest.mark.parametrize("delivered_by", ["schedule", "direct"])
async def test_delete_refuses_a_delivered_post(
    db, fake_redis, solo, delivered_by, status
):
    """A delivered post's row is the only record that something went live — no
    client gets to destroy it, whichever path delivered it (a delivered post
    has no ACTIVE row left for the delivery check to catch) and whatever its
    status: a published post sent Back to Draft is a draft again (the
    FK cascade would drop its delivery history with it)."""
    from app.mcp.tools_drafts import create_draft, get_draft
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    post = _post(db, created)
    if delivered_by == "schedule":
        make_scheduled_post(
            db, user, post, connection, status="published", published_part_count=1
        )
    else:
        make_publish_task(
            db, user, post_id=post.id, connection=connection, status="success"
        )
    post.status = status
    db.flush()

    body = await _delete_refused(created["id"])
    assert body["code"] == "conflict"
    # The Archive's delete refuses a post that went out too: no text sends the user there.
    assert body["hint_id"] == "duplicate_to_repost" and "duplicate_draft" in body["hint"]
    assert "archive" not in body["hint"].lower() and "app" not in body["hint"]
    assert (await get_draft(post_id=created["id"]))["draft"]["status"] == status
    db.expire_all()
    history = ScheduledPost if delivered_by == "schedule" else PublishTask
    assert db.query(history).filter(history.post_id == post.id).count() == 1


async def test_delete_removes_an_archived_post_that_never_went_out(
    db, fake_redis, solo
):
    """"Remove it from the archive too": archived by hand, never delivered."""
    from app.mcp.tools_drafts import create_draft, get_draft
    from app.mcp.tools_removal import archive_draft

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    await archive_draft(post_id=created["id"])

    assert _body(await _delete(created["id"])) == {
        "deleted": True,
        "id": created["id"],
    }
    with pytest.raises(ToolError) as raised:
        await get_draft(post_id=created["id"])
    assert _error(raised)["code"] == "not_found"


async def test_delete_removes_one_draft(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft

    user, _connection = solo
    first = (await create_draft(parts=[{"text": "one"}]))["draft"]
    second = (await create_draft(parts=[{"text": "two"}]))["draft"]

    assert _body(await _delete(first["id"])) == {
        "deleted": True,
        "id": first["id"],
    }
    with pytest.raises(ToolError) as raised:
        await get_draft(post_id=first["id"])
    assert _error(raised)["code"] == "not_found"
    # Exactly one.
    assert (await get_draft(post_id=second["id"]))["draft"]["id"] == second["id"]
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1
