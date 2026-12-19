"""Confirmed batches share one account queue; floor recovery never hides a cap."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import httpx
import pytest

from app.mcp import reply_plan_ops, reply_send_ops, reply_queue_ops
from app.mcp.errors import RateLimited
from app.mcp.server import build_mcp_http_app
from app.mcp.scopes import MCP_SCOPES
from app.services.publish import pacing, reply_pacing
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token
from tests.unit.mcp.test_mcp_reply_publish import _received, _items, _tasks, _queued
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401

pytestmark = pytest.mark.db


@pytest.fixture()
def wire(db, monkeypatch, fake_redis, dispatched, real_mcp_guards):
    user = make_user(db)
    make_credit_purchase(db, user, credits=200)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="queue_example")
    grant = _make_grant(db, user, scopes=MCP_SCOPES)
    token = _mcp_token(user, grant, extra={"scp": " ".join(MCP_SCOPES)})
    # One clock for preview and send, but pending direct created_at is stamped
    # by Postgres. Start just after it so the next slot includes the actual row.
    clock = datetime.now(timezone.utc) + timedelta(seconds=1)
    monkeypatch.setattr(reply_plan_ops, "now", lambda: clock)
    monkeypatch.setattr(reply_send_ops, "now", lambda: clock)
    captured = []

    async def call(_token=None, _error=False, **args):
        name = "answer_replies"
        app = build_mcp_http_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post("/", headers={
                    "Authorization": f"Bearer {_token or token}", "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": name,
                }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": name, "arguments": {"connection_id": str(conn.id), **args},
                    "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                              "io.modelcontextprotocol/clientCapabilities": {}},
                }})
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        if not _error:
            assert not result.get("isError"), json.dumps(result)
        captured.append({"tool": name, "args": args, "result": result})
        return json.loads(result["content"][0]["text"])

    return user, conn, call, captured


@pytest.mark.parametrize("stride", [60,90])
def test_floor_allocator_handles_pending_chain_and_drift(monkeypatch, stride, real_mcp_guards):
    from types import SimpleNamespace
    at = datetime.now(timezone.utc)
    rows = [reply_pacing.reply_instant(at+timedelta(seconds=i*stride), i) for i in range(12)]
    monkeypatch.setattr(pacing,"account_delivery_instants",lambda _db,_cid,start,end,**kw:[r for r in rows if start<=r.at<=end])
    # Run the actual complete checker, including the FIRST-code behavior.
    target = SimpleNamespace(id=1,platform="x",platform_username="queue_example")
    chosen,_ = reply_queue_ops.slot(None,target,at,texts=["new answer"])
    assert chosen == rows[-1].at + timedelta(seconds=60)


def test_combined_floor_and_daily_cap_is_not_queued_tomorrow(monkeypatch, real_mcp_guards):
    from types import SimpleNamespace
    from app.config import settings
    at = datetime.now(timezone.utc)
    rows = [reply_pacing.reply_instant(at+timedelta(seconds=i*60), i) for i in range(3)]
    monkeypatch.setattr(settings,"mcp_account_reply_daily_cap",3)
    monkeypatch.setattr(pacing,"account_delivery_instants",lambda _db,_cid,start,end,**kw:[r for r in rows if start<=r.at<=end])
    target = SimpleNamespace(id=1,platform="x",platform_username="queue_example")
    with pytest.raises(pacing.PaceRefused) as masked:
        reply_pacing.check_reply_pace(None,target,at,texts=["new answer"])
    assert masked.value.code == "replying_too_often" and masked.value.next_allowed_at >= at+timedelta(hours=24)
    with pytest.raises(RateLimited) as refused:
        reply_queue_ops.slot(None,target,at,texts=["new answer"])
    assert refused.value.code == "reply_daily_limit"
    assert "ban" not in refused.value.message and "+00:" not in refused.value.message


async def test_busy_preview_orders_after_existing_queue_and_partial_crash_replays_only_commits(
    db, fake_redis, solo, dispatched, real_mcp_guards, monkeypatch
):
    from app.mcp.tools_reply import answer_replies
    from fastmcp.exceptions import ToolError
    from app.services.publish_credits import publish_credits_available
    user,conn,_ = solo
    for i in range(4):
        _received(db,conn,str(6000+i))
    initial = await answer_replies(items=_items(("6000","First independent answer")))
    await answer_replies(confirmation_token=initial["confirmation_token"])
    plan = await answer_replies(items=_items(*[(str(6000+i),f"Distinct answer {i}") for i in range(1,4)]))
    assert plan["will_send"] == 3 and plan["refused"] == 0
    assert 0 < plan["items"][0]["offset_seconds"] <= 60
    assert all(b["offset_seconds"]-a["offset_seconds"] >= 60 for a,b in zip(plan["items"],plan["items"][1:]))
    balance = publish_credits_available(db,user)
    db.commit()
    original = reply_send_ops._queue
    inserted = []
    def crash_after_one(*args,**kwargs):
        if inserted:
            raise RuntimeError("simulated process failure")
        result = original(*args,**kwargs)
        inserted.append(result["scheduled_post_id"])
        return result
    monkeypatch.setattr(reply_send_ops,"_queue",crash_after_one)
    with pytest.raises(ToolError):
        await answer_replies(confirmation_token=plan["confirmation_token"])
    monkeypatch.setattr(reply_send_ops,"_queue",original)
    replay = await answer_replies(confirmation_token=plan["confirmation_token"])
    assert replay["replayed"] and replay["queued"] == 1 and replay["sent"] == 0
    assert [r["scheduled_post_id"] for r in replay["results"]] == inserted
    assert len(_queued(db,user)) == 1 and len(dispatched) == 1
    assert publish_credits_available(db,user) == balance


async def test_cancellation_does_not_move_own_next_reply_before_previous_slot(
    db, fake_redis, solo, dispatched, real_mcp_guards, monkeypatch
):
    from app.mcp.tools_reply import answer_replies
    user,conn,_ = solo
    for i in range(7):
        _received(db,conn,str(7000+i))
    first = await answer_replies(items=_items(*[(str(7000+i),f"First batch answer {i}") for i in range(4)]))
    second = await answer_replies(items=_items(*[(str(7000+i),f"Second batch answer {i}") for i in range(4,7)]))
    await answer_replies(confirmation_token=first["confirmation_token"])
    original = reply_send_ops._queue
    count = 0
    def cancel_predecessors_after_first(db,caller,user,record,entry,**kw):
        nonlocal count
        result = original(db,caller,user,record,entry,**kw)
        count += 1
        if count == 1:
            from app.models.scheduled_post import ScheduledPost
            for row in db.query(ScheduledPost).filter(ScheduledPost.user_id==user.id).all():
                if str(row.id) != result["scheduled_post_id"]:
                    row.status = "cancelled"
            db.commit()
        return result
    monkeypatch.setattr(reply_send_ops,"_queue",cancel_predecessors_after_first)
    sent = await answer_replies(confirmation_token=second["confirmation_token"])
    slots = [datetime.fromisoformat(r["scheduled_at"]) for r in sent["results"]]
    assert len(slots) == 3 and sent["failed"] == 0
    assert all(b-a >= timedelta(seconds=60) for a,b in zip(slots,slots[1:]))


async def test_later_cap_refuses_without_auto_deferral_or_new_deliveries(
    db, fake_redis, solo, dispatched, real_mcp_guards, monkeypatch
):
    from app.config import settings
    from app.mcp.tools_reply import answer_replies
    user,conn,_ = solo
    for i in range(3):
        _received(db,conn,str(8000+i))
    a = await answer_replies(items=_items(("8000","Existing reply")))
    b = await answer_replies(items=_items(("8001","Another distinct reply"),("8002","Third different reply")))
    await answer_replies(confirmation_token=a["confirmation_token"])
    monkeypatch.setattr(settings,"mcp_account_reply_daily_cap",1)
    outcome = await answer_replies(confirmation_token=b["confirmation_token"])
    assert (outcome["sent"],outcome["queued"],outcome["failed"]) == (0,0,2)
    assert all(r["error"]["code"] == "reply_daily_limit" for r in outcome["results"])
    assert len(_tasks(db,user)) == 1 and _queued(db,user) == [] and len(dispatched) == 1
    assert "credits" not in outcome


async def test_http_call_1_refuses_only_the_x_reply_past_a_known_free_limit(db, wire):
    """Signal x-reply-over-280-preflight, over the authenticated MCP wire: on an
    account X told us is free (`list_accounts` limits.text_max 280) the long
    item comes back refused with its length and the limit; the batch still mints."""
    user, conn, call, _captured = wire
    conn.subscription_type = "None"  # what X's API stores for a free account
    db.commit()
    _received(db, conn, "7001")
    _received(db, conn, "7002")
    body = await call(items=_items(("7001", "word " * 60), ("7002", "Thanks!")))
    assert (body["will_send"], body["refused"]) == (1, 1)
    error = body["items"][0]["error"]
    assert error["code"] == "preflight_failed"
    assert (error["length"], error["limit"]) == (299, 280)
    assert body["items"][1]["will_send"] is True and body["confirmation_token"]
