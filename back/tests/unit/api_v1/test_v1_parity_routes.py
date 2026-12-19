"""Routes added for (the API and the MCP server expose the same
operations), over HTTP with a ``pst_`` key: bulk deliveries and drafts.
Nothing reaches a platform.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_READ
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


async def _call(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


def _soon(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


@pytest.fixture()
def owner(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    return user, key


async def _draft(app, key: str, text: str) -> str:
    response = await _call(app, "POST", "/api/v1/drafts", key, {"parts": [{"text": text}]})
    assert response.status_code == 201, response.text
    return response.json()["draft"]["id"]


async def test_bulk_deliveries_schedule_then_cancel(fastapi_app, db, fake_redis, owner):
    """A cancel item's ``return_to_draft`` default is not sent on by the route:
    the operation refuses fields an action does not take."""
    user, key = owner
    post_id = await _draft(fastapi_app, key, "bulk one")

    scheduled = await _call(fastapi_app, "POST", "/api/v1/deliveries/bulk", key, {
        "action": "schedule", "items": [{"post_id": post_id, "scheduled_at": _soon(90)}],
    })
    assert scheduled.status_code == 200, scheduled.text
    (result,) = scheduled.json()["results"]
    assert result["ok"] is True and scheduled.json()["applied"] == 1
    row_id = result["scheduled_post_id"]

    cancelled = await _call(fastapi_app, "POST", "/api/v1/deliveries/bulk", key, {
        "action": "cancel", "items": [{"scheduled_post_id": row_id}],
    })
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["results"][0]["ok"] is True
    db.expire_all()
    assert db.get(Post, post_id).status == "draft"
    row = db.get(ScheduledPost, row_id)
    assert row is None or row.status != "pending"


async def test_bulk_drafts_archive_answers_per_item(fastapi_app, db, fake_redis, owner):
    _, key = owner
    first, second = [await _draft(fastapi_app, key, t) for t in ("a", "b")]

    response = await _call(fastapi_app, "POST", "/api/v1/drafts/bulk", key, {
        "action": "archive", "items": [{"post_id": first}, {"post_id": second}],
    })

    assert response.status_code == 200, response.text
    assert [r["ok"] for r in response.json()["results"]] == [True, True]
    db.expire_all()
    assert {db.get(Post, first).status, db.get(Post, second).status} == {"archived"}


async def test_bulk_deliveries_need_the_publish_scope(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="drafts", scopes=[SCOPE_READ, SCOPE_DRAFTS])

    response = await _call(fastapi_app, "POST", "/api/v1/deliveries/bulk", key, {
        "action": "cancel", "items": [{"scheduled_post_id": "00000000-0000-0000-0000-000000000001"}],
    })

    assert response.status_code == 403 and response.json()["required_scope"] == SCOPE_PUBLISH
