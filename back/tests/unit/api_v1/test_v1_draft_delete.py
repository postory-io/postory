"""The permanent delete stays on ``/api/v1`` (
"…" — the API may delete for good,
MCP and the agent may not). ``DELETE /api/v1/drafts/{post_id}`` runs the
REST-only operation ``delete_draft`` and ``POST /api/v1/drafts/bulk`` action
``delete`` the REST-only ``bulk_delete_drafts``: the same rules, answers, audit
rows and problem codes as before the MCP tool left. An archive answers the
Archive link (``archive_url``). Over HTTP with a ``pst_`` key; nothing reaches
a platform.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.mcp_oauth import McpAuditEvent
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

ARCHIVE_PATH = "/calendar?view=list&status=archived"


async def _call(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


def _body(response: httpx.Response) -> dict:
    return {k: v for k, v in response.json().items() if k != "acting_as"}


@pytest.fixture()
def owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    return user, connection, key


def _audit(db, user, tool: str) -> list[McpAuditEvent]:
    return db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id, McpAuditEvent.tool == tool).all()


async def test_delete_removes_a_draft_and_audits_it_as_delete_draft(fastapi_app, db, fake_redis, owner):
    user, connection, key = owner
    post_id = make_post(db, user, content="gone", social_connection_id=connection.id).id
    db.flush()

    response = await _call(fastapi_app, "DELETE", f"/api/v1/drafts/{post_id}", key)

    assert response.status_code == 200, response.text
    assert _body(response) == {"deleted": True, "id": str(post_id)}
    db.expire_all()
    assert db.get(Post, post_id) is None
    (audit,) = _audit(db, user, "delete_draft")
    assert (audit.status, audit.transport, audit.tool_class) == ("ok", "rest", "DELETE")
    assert audit.target_post_id == post_id


async def test_archive_answers_the_archive_link_then_delete_removes_it(fastapi_app, db, fake_redis, owner):
    """Archived by hand, never published: "remove it from the archive too"."""
    user, connection, key = owner
    post_id = make_post(db, user, content="put away", social_connection_id=connection.id).id
    db.flush()

    archived = await _call(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/archive", key)
    assert archived.status_code == 200, archived.text
    body = archived.json()
    assert body["status"] == "archived" and body["message"] == "Post was moved to archive"
    assert body["archive_url"].endswith(ARCHIVE_PATH)
    # REST words: the API may delete, so the note names the route (`v1_rest_text`).
    assert f"DELETE /api/v1/drafts/{post_id}" in body["note"]

    response = await _call(fastapi_app, "DELETE", f"/api/v1/drafts/{post_id}", key)

    assert response.status_code == 200, response.text
    assert _body(response) == {"deleted": True, "id": str(post_id)}
    db.expire_all()
    assert db.get(Post, post_id) is None


@pytest.mark.parametrize("delivered_by", ["schedule", "direct"])
async def test_delete_refuses_a_published_archived_post_with_409(
    fastapi_app, db, fake_redis, owner, delivered_by
):
    user, connection, key = owner
    post = make_post(db, user, content="went out", social_connection_id=connection.id, status="archived")
    if delivered_by == "schedule":
        make_scheduled_post(db, user, post, connection, status="published", published_part_count=1)
    else:
        make_publish_task(db, user, post_id=post.id, connection=connection, status="success")
    db.flush()

    response = await _call(fastapi_app, "DELETE", f"/api/v1/drafts/{post.id}", key)

    assert response.status_code == 409, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "conflict"
    db.expire_all()
    assert db.get(Post, post.id).status == "archived"


async def test_delete_refuses_a_published_post_sent_back_to_draft_and_keeps_its_history(
    fastapi_app, db, fake_redis, owner
):
    """Back to Draft makes a published post a draft again; its row and
    delivery history (dropped by the FK cascade) are the only record it went
    out, so the API refuses it as it does an archived one."""
    user, connection, key = owner
    post = make_post(db, user, content="went out", social_connection_id=connection.id, status="draft")
    row = make_scheduled_post(db, user, post, connection, status="published", published_part_count=1)
    db.flush()

    single = await _call(fastapi_app, "DELETE", f"/api/v1/drafts/{post.id}", key)
    batch = await _call(fastapi_app, "POST", "/api/v1/drafts/bulk", key, {
        "action": "delete", "items": [{"post_id": str(post.id)}],
    })

    assert single.status_code == 409, single.text
    assert single.json()["code"] == "conflict"
    assert batch.status_code == 200, batch.text
    assert (batch.json()["applied"], batch.json()["refused"]) == (0, 1)
    assert batch.json()["results"][0]["error"]["code"] == "conflict"
    db.expire_all()
    assert db.get(Post, post.id).status == "draft"
    assert db.get(ScheduledPost, row.id) is not None


async def test_bulk_delete_answers_per_item_and_audits_the_batch(fastapi_app, db, fake_redis, owner):
    user, connection, key = owner
    free = [make_post(db, user, content=f"gone {i}").id for i in range(2)]
    queued = make_post(db, user, content="queued", status="scheduled")
    make_scheduled_post(db, user, queued, connection, scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2))
    db.flush()

    response = await _call(fastapi_app, "POST", "/api/v1/drafts/bulk", key, {
        "action": "delete", "items": [{"post_id": str(i)} for i in (*free, queued.id)],
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["action"] == "delete" and (body["applied"], body["refused"]) == (2, 1)
    assert [line["ok"] for line in body["results"]] == [True, True, False]
    assert [line.get("deleted") for line in body["results"][:2]] == [True, True]
    assert body["results"][2]["error"]["code"] == "conflict"
    assert "archive_url" not in body and "note" not in body
    db.expire_all()
    assert [db.get(Post, i) for i in free] == [None, None]
    assert db.get(Post, queued.id).status == "scheduled"
    (audit,) = _audit(db, user, "bulk_delete_drafts")
    assert (audit.status, audit.transport) == ("ok", "rest")
    assert audit.args_summary == {"action": "delete", "items_count": 3, "applied": 2, "refused": 1}


async def test_bulk_archive_still_runs_the_tool_and_answers_the_archive_link(fastapi_app, db, fake_redis, owner):
    user, _connection, key = owner
    posts = [make_post(db, user, content=f"keep {i}") for i in range(2)]
    db.flush()

    response = await _call(fastapi_app, "POST", "/api/v1/drafts/bulk", key, {
        "action": "archive", "items": [{"post_id": str(p.id)} for p in posts],
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] == 2 and body["archive_url"].endswith(ARCHIVE_PATH)
    assert "POST /api/v1/drafts/bulk" in body["note"]
    db.expire_all()
    assert {db.get(Post, p.id).status for p in posts} == {"archived"}
    (audit,) = _audit(db, user, "bulk_drafts")
    assert audit.args_summary["action"] == "archive"
