"""A draft whose own account is on a PAUSED network is the user's own data, never
hidden as foreign: a read shows it, an edit, a publish or a
schedule refuses 409 ``network_paused`` — never 404 ``not_found``. A preview
network its owner may no longer use keeps ``network_not_available``; a platform
off the registry keeps ``not_found``. During an outage the user can still STOP a
pending post there (cancel 200), and a delivered post keeps its handle and link.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp.scopes import SCOPE_PUBLISH
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import api_keys
from app.services.networks.registry import NETWORK_NOT_AVAILABLE, PROVIDERS
from tests.factories import (
    make_connection, make_credit_purchase, make_post, make_scheduled_post, make_threads_connection, make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db


def _soon(minutes: int = 60) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


async def _v1(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        return await http.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


def _slot(db, user) -> None:
    grant_channels(db, user)


@pytest.fixture()
def owner(db):
    """An X and a Threads account: the X one is the 'sole other account' a schedule
    must never fall through to when the draft's own network is paused."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    _slot(db, user)
    x = make_x_connection(db, user, platform_user_id=f"x-{user.id}", platform_username="me")
    threads = make_threads_connection(db, user, platform_user_id=f"th-{user.id}", platform_username="me.th")
    db.commit()
    return user, x, threads


async def test_v1_reads_a_paused_networks_draft_and_refuses_its_schedule(fastapi_app, db, fake_redis, owner, monkeypatch):
    user, _x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    made = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                     {"parts": [{"text": "on threads"}], "connection_ids": [str(threads.id)]})
    assert made.status_code == 201, made.text
    post_id = made.json()["draft"]["id"]

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    got = await _v1(fastapi_app, "GET", f"/api/v1/drafts/{post_id}", key)
    assert got.status_code == 200, got.text
    assert got.json()["draft"]["id"] == post_id
    listed = await _v1(fastapi_app, "GET", "/api/v1/drafts", key)
    assert post_id in {d["id"] for d in listed.json()["items"]}
    scheduled = await _v1(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon()})
    assert scheduled.status_code == 409, scheduled.text
    assert scheduled.json()["code"] == "network_paused"
    assert scheduled.json()["platform"] == "threads"

    monkeypatch.setattr(PROVIDERS["threads"], "paused", False)
    assert (await _v1(fastapi_app, "GET", f"/api/v1/drafts/{post_id}", key)).status_code == 200
    resumed = await _v1(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon()})
    assert resumed.status_code == 201, resumed.text


async def test_mcp_reads_a_paused_networks_draft_and_refuses_its_writes(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_drafts import create_draft, get_draft, list_drafts, update_draft
    from app.mcp.tools_publish import schedule_draft

    user, _x, threads = owner
    as_caller(monkeypatch, db, user)
    post_id = (await create_draft(parts=[{"text": "on threads"}], connection_ids=[str(threads.id)]))["draft"]["id"]

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    assert (await get_draft(post_id=post_id))["draft"]["id"] == post_id
    assert post_id in {d["id"] for d in (await list_drafts())["items"]}
    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=post_id, scheduled_at=_soon())
    assert error(raised)["code"] == "network_paused"
    with pytest.raises(ToolError) as raised:
        await update_draft(post_id=post_id, parts=[{"text": "edited"}])
    assert error(raised)["code"] == "network_paused"
    db.expire_all()
    assert db.get(Post, uuid.UUID(post_id)).status == "draft"


async def test_a_demoted_preview_and_a_foreign_platform_are_unchanged(fastapi_app, db, fake_redis, monkeypatch, meta_preview):
    """Instagram put back in preview (public since 2026-12-11)."""
    user = make_user(db, is_app_reviewer=True)
    make_credit_purchase(db, user, credits=100)
    _slot(db, user)
    instagram = make_connection(db, user, platform="instagram", platform_user_id=f"ig-{user.id}")
    foreign = make_connection(db, user, platform="not-a-network", platform_user_id=f"off-{user.id}")
    db.commit()
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    made = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                     {"parts": [{"text": "for the grid"}], "connection_ids": [str(instagram.id)]})
    assert made.status_code == 201, made.text
    ig_post = made.json()["draft"]["id"]
    tt_post = Post(id=uuid.uuid4(), user_id=user.id, content="x", status="draft", social_connection_id=foreign.id)
    db.add(tt_post)
    user.is_app_reviewer = False
    db.commit()

    for paused in (False, True):  # a paused preview network still says it is not open to them
        monkeypatch.setattr(PROVIDERS["instagram"], "paused", paused)
        got = await _v1(fastapi_app, "GET", f"/api/v1/drafts/{ig_post}", key)
        assert got.status_code == 403 and got.json()["code"] == NETWORK_NOT_AVAILABLE, got.text
    hidden = await _v1(fastapi_app, "GET", f"/api/v1/drafts/{tt_post.id}", key)
    assert hidden.status_code == 404 and hidden.json()["code"] == "not_found", hidden.text


async def test_v1_cancels_a_pending_post_on_a_paused_network(fastapi_app, db, fake_redis, owner, monkeypatch):
    user, _x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    made = await _v1(fastapi_app, "POST", "/api/v1/drafts", key,
                     {"parts": [{"text": "on threads"}], "connection_ids": [str(threads.id)]})
    post_id = made.json()["draft"]["id"]
    scheduled = await _v1(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon()})
    assert scheduled.status_code == 201, scheduled.text
    row_id = scheduled.json()["scheduled_post_id"]

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    cancelled = await _v1(fastapi_app, "POST", f"/api/v1/deliveries/{row_id}/cancel", key)
    assert cancelled.status_code == 200, cancelled.text
    db.expire_all()
    assert db.get(Post, uuid.UUID(post_id)).status == "draft"
    assert db.get(ScheduledPost, uuid.UUID(row_id)) is None


async def test_a_delivered_post_on_a_paused_network_keeps_its_link(db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_drafts import get_draft

    user, _x, threads = owner
    post = make_post(db, user, status="posted", social_connection_id=threads.id)
    link = "https://www.threads.net/@me.th/post/t051"
    row = make_scheduled_post(db, user, post, threads, status="published", platform_post_url=link,
                              platform_post_id="t051", published_at=datetime.now(timezone.utc))
    db.commit()
    as_caller(monkeypatch, db, user)

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    schedules = {s["id"]: s for s in (await get_draft(post_id=str(post.id)))["draft"]["schedules"]}
    assert schedules[str(row.id)]["permalink"] == link
    assert schedules[str(row.id)]["handle"] == "me.th"


async def _scheduled(app, key, connection, minutes: int = 60) -> tuple[str, str]:
    """A draft on ``connection`` scheduled through v1: ``(post_id, scheduled_post_id)``."""
    made = await _v1(app, "POST", "/api/v1/drafts", key,
                     {"parts": [{"text": f"on {connection.platform} {uuid.uuid4().hex[:6]}"}],
                      "connection_ids": [str(connection.id)]})
    assert made.status_code == 201, made.text
    post_id = made.json()["draft"]["id"]
    scheduled = await _v1(app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": _soon(minutes)})
    assert scheduled.status_code == 201, scheduled.text
    return post_id, scheduled.json()["scheduled_post_id"]


@pytest.fixture()
def foreign_row(db):
    """Another user's pending delivery on Threads: its id stays 404 everywhere."""
    other = make_user(db)
    threads = make_threads_connection(db, other, platform_user_id=f"th-{other.id}")
    post = make_post(db, other, status="scheduled", social_connection_id=threads.id)
    row = make_scheduled_post(db, other, post, threads, status="pending",
                              scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2))
    db.commit()
    return str(row.id)


async def test_v1_bulk_cancel_on_a_paused_network_keeps_one_account(fastapi_app, db, fake_redis, owner, foreign_row,
                                                                   monkeypatch):
    user, x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    post_id, row_id = await _scheduled(fastapi_app, key, threads)
    _x_post, x_row = await _scheduled(fastapi_app, key, x, minutes=90)

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    answer = await _v1(fastapi_app, "POST", "/api/v1/deliveries/bulk", key, {"action": "cancel", "items": [
        {"scheduled_post_id": row_id, "return_to_draft": True},
        {"scheduled_post_id": x_row, "return_to_draft": True},
        {"scheduled_post_id": foreign_row, "return_to_draft": True},
    ]})
    assert answer.status_code == 200, answer.text
    results = answer.json()["results"]
    assert results[0]["ok"] is True, results[0]
    assert results[1]["ok"] is False and results[1]["error"]["code"] == "invalid_argument", results[1]
    assert results[2]["ok"] is False and results[2]["error"]["code"] == "not_found", results[2]
    db.expire_all()
    assert db.get(ScheduledPost, uuid.UUID(row_id)) is None
    assert db.get(Post, uuid.UUID(post_id)).status == "draft"
    assert db.get(ScheduledPost, uuid.UUID(x_row)).status == "pending"


async def test_mcp_bulk_cancel_on_a_paused_network(fastapi_app, db, fake_redis, owner, monkeypatch):
    from app.mcp.tools_bulk import bulk_deliveries

    user, _x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    post_id, row_id = await _scheduled(fastapi_app, key, threads)
    as_caller(monkeypatch, db, user)

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    answer = await bulk_deliveries(action="cancel", items=[{"scheduled_post_id": row_id, "return_to_draft": True}])
    assert answer["applied"] == 1, answer
    db.expire_all()
    assert db.get(ScheduledPost, uuid.UUID(row_id)) is None
    assert db.get(Post, uuid.UUID(post_id)).status == "draft"


async def test_reschedule_on_a_paused_network_says_paused(fastapi_app, db, fake_redis, owner, foreign_row, monkeypatch):
    user, _x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    _post_id, row_id = await _scheduled(fastapi_app, key, threads)

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    single = await _v1(fastapi_app, "POST", f"/api/v1/deliveries/{row_id}/reschedule", key,
                       {"scheduled_at": _soon(180)})
    assert single.status_code == 409, single.text
    assert single.json()["code"] == "network_paused" and single.json()["platform"] == "threads"
    bulk = await _v1(fastapi_app, "POST", "/api/v1/deliveries/bulk", key, {"action": "reschedule", "items": [
        {"scheduled_post_id": row_id, "scheduled_at": _soon(180)},
        {"scheduled_post_id": foreign_row, "scheduled_at": _soon(240)},
    ]})
    assert bulk.status_code == 200, bulk.text
    results = bulk.json()["results"]
    assert results[0]["error"]["code"] == "network_paused", results[0]
    assert results[1]["error"]["code"] == "not_found", results[1]
    foreign = await _v1(fastapi_app, "POST", f"/api/v1/deliveries/{foreign_row}/reschedule", key,
                        {"scheduled_at": _soon(180)})
    assert foreign.status_code == 404, foreign.text


async def test_v1_reads_a_pending_delivery_on_a_paused_network(fastapi_app, db, fake_redis, owner, foreign_row,
                                                             monkeypatch):
    user, _x, threads = owner
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    _post_id, row_id = await _scheduled(fastapi_app, key, threads)

    monkeypatch.setattr(PROVIDERS["threads"], "paused", True)
    merged = await _v1(fastapi_app, "GET", "/api/v1/deliveries", key)
    assert merged.status_code == 200, merged.text
    assert row_id in {d["id"] for d in merged.json()["items"]}, merged.text
    named = await _v1(fastapi_app, "GET", f"/api/v1/deliveries?connection_id={threads.id}", key)
    assert named.status_code == 200, named.text
    assert row_id in {d["id"] for d in named.json()["items"]}
    got = await _v1(fastapi_app, "GET", f"/api/v1/deliveries/{row_id}", key)
    assert got.status_code == 200, got.text
    assert got.json()["status"] == "pending"
    foreign = await _v1(fastapi_app, "GET", f"/api/v1/deliveries/{foreign_row}", key)
    assert foreign.status_code == 404, foreign.text
