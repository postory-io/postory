"""Controlled MCP QA probes: one-call removals and safe delivery errors.

All rows are synthetic, Redis is fake, and no publishing task is called.
Failing assertions express the desired safety contract, not expected bugs.
"""

from datetime import datetime, timedelta, timezone

import pytest
from app.models.post import Post
from tests.factories import make_post, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo  # noqa: F401

pytestmark = pytest.mark.db


@pytest.mark.parametrize("action", ["archive", "delete"])
async def test_a_removal_batch_applies_in_one_call(db, fake_redis, solo, action):
    """No preview, so no version for a draft to drift from — the
    preview/apply race (``draft_changed``) these probes covered left with it."""
    import app.main  # noqa: F401 — registers the REST-only operations
    from app.api.v1_invoke import run_operation
    from app.mcp.auth import resolve_caller
    from app.mcp.tools_bulk import bulk_drafts

    user, _connection, _grant = solo
    post_id = make_post(db, user, content="Unchanged disposable draft").id
    items = [{"post_id": str(post_id)}]
    if action == "archive":
        result = await bulk_drafts(action=action, items=items)
    else:  # REST-only
        result = await run_operation("bulk_delete_drafts", resolve_caller(), items=items)
    assert result["applied"] == 1, result
    db.expire_all()
    row = db.query(Post).filter_by(id=post_id).first()
    assert row is None if action == "delete" else row.status == "archived"


@pytest.mark.parametrize("surface", ["list", "status"])
async def test_delivery_error_does_not_echo_secret_query_values(db, fake_redis, solo, surface):
    from app.mcp.tools_publish import get_publish_status, list_scheduled

    user, connection, _grant = solo
    sentinel = "SYNTHETIC_QA_SECRET_DO_NOT_ECHO"
    row = make_scheduled_post(
        db, user, make_post(db, user), connection, status="failed",
        scheduled_at=datetime.now(timezone.utc) + timedelta(days=7),
        last_error=f"Upstream failed at https://example.invalid/upload?access_token={sentinel}",
    )
    db.commit()
    result = (await list_scheduled(status="failed") if surface == "list"
              else await get_publish_status(task_id=str(row.id)))
    assert sentinel not in str(result), result


async def test_delivery_error_has_a_response_size_bound(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    make_scheduled_post(
        db, user, make_post(db, user), connection, status="failed",
        scheduled_at=datetime.now(timezone.utc) + timedelta(days=7),
        last_error="Synthetic upstream exception " + "x" * 20000,
    )
    db.commit()
    result = await list_scheduled(status="failed")
    error = result["items"][0]["last_error"]
    assert len(error) <= 1000, {"returned_error_chars": len(error)}
