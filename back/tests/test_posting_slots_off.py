"""Posting slots turned off for an account.

* the queue: ``next_slot`` raises ``SlotsOff``, ``free_between`` finds nothing, a
  dating walk still reads the saved times, and the saved slots survive off → on;
* ``PUT /api/accounts/{id}/slots/enabled`` and the ``enabled`` answer; the
  connectors list carries ``slots_enabled``;
* the web: a next-slot schedule or plan on a slots-off account (alone or beside a
  slots-on one) is a whole 409 ``slots_off``, nothing written; a time still works;
* MCP ``schedule_draft`` / ``bulk_deliveries`` / ``create_draft``: ``slots_off``,
  nothing queued; ``get_posting_slots`` answers no slots;
* REST ``POST /api/v1/posts`` ``mode: queue``: 409 ``slots_off``;
* the agent: a Studio queue is ``schedule_next_slot`` ``slots_off``, its reply asks for a time.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.publish import queue
from tests.factories import make_bluesky_connection, make_credit_purchase, make_post, make_user, make_x_connection
from tests.factories.users import auth_headers
from tests.support.fakes.redis import fake_redis  # noqa: F401, F811  (fixture import)
from tests.unit.mcp._publish_support import solo  # noqa: F401, F811  (fixture import)

pytestmark = pytest.mark.db

H = timedelta(hours=1)
SAVED = ("10:00", "16:00")


def _prefs(db, user, conn, *, enabled=True, times=SAVED):
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id, slots_enabled=enabled,
        slots=[s.as_dict() for s in queue.every_day(times)],
    ))
    db.flush()


@pytest.fixture()
def off(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_username="quiet")
    _prefs(db, user, conn, enabled=False)
    return user, conn


# --------------------------------------------------------------------------- #
# the queue
# --------------------------------------------------------------------------- #
def test_slots_off_has_no_queue_but_keeps_its_saved_times(db, off):
    user, conn = off
    found = queue.account_slots(db, conn)
    assert found.enabled is False and found.source == queue.SOURCE_USER
    assert found.slots == queue.every_day(SAVED)

    with pytest.raises(queue.SlotsOff) as raised:
        queue.next_slot(db, conn)
    assert raised.value.code == "slots_off" and queue.handles(raised.value.connections) == ["@quiet"]
    with pytest.raises(queue.SlotsOff):
        queue.next_slots(db, conn, 2)
    now = datetime.now(timezone.utc)
    assert queue.free_between(db, conn, now, now + 48 * H) == []
    # A Plan placement only dates drafts: it still walks the saved times.
    assert queue.SlotQueue(db, conn, dating=True).take_next() is not None


def test_require_slots_on_names_every_slots_off_account(db, off):
    user, x = off
    bsky = make_bluesky_connection(db, user)
    queue.require_slots_on(db, [bsky])  # no prefs row: on
    with pytest.raises(queue.SlotsOff) as raised:
        queue.require_slots_on(db, [bsky, x])
    assert [c.id for c in raised.value.connections] == [x.id]


# --------------------------------------------------------------------------- #
# the slots route and the connectors list
# --------------------------------------------------------------------------- #
def test_slots_enabled_route_turns_off_and_back_on_keeping_the_slots(db, client):
    user = make_user(db)
    conn = make_x_connection(db, user)
    _prefs(db, user, conn)
    db.commit()
    url = f"/api/accounts/{conn.id}/slots"
    headers = auth_headers(user)
    before = client.get(url, headers=headers).json()
    assert before["enabled"] is True and before["upcoming"]

    res = client.put(f"{url}/enabled", json={"enabled": False}, headers=headers)
    assert res.status_code == 200, res.text
    now = datetime.now(timezone.utc)
    window = {"free_from": now.isoformat(), "free_to": (now + 48 * H).isoformat()}
    got = client.get(url, params=window, headers=headers).json()
    assert got["enabled"] is False and got["upcoming"] == [] and got["free"] == []
    assert got["slots"] == before["slots"] and got["source"] == "user"
    listed = client.get("/api/accounts", headers=headers).json()["connectors"]
    assert [c["slots_enabled"] for c in listed if c["id"] == str(conn.id)] == [False]

    back = client.put(f"{url}/enabled", json={"enabled": True}, headers=headers).json()
    assert back["enabled"] is True and back["slots"] == before["slots"] and back["upcoming"]
    listed = client.get("/api/accounts", headers=headers).json()["connectors"]
    assert [c["slots_enabled"] for c in listed if c["id"] == str(conn.id)] == [True]

    assert client.put(f"{url}/enabled", json={"enabled": False},
                      headers=auth_headers(make_user(db))).status_code == 404


def test_slots_enabled_route_makes_a_prefs_row_for_a_new_account(db, client, monkeypatch):
    monkeypatch.setattr("app.services.x_data.performance.hour_scores", lambda *a, **k: {})
    user = make_user(db)
    conn = make_x_connection(db, user)
    db.commit()
    body = client.put(f"/api/accounts/{conn.id}/slots/enabled", json={"enabled": False},
                      headers=auth_headers(user)).json()
    assert body["enabled"] is False and body["source"] == "default" and len(body["slots"]) == 14


# --------------------------------------------------------------------------- #
# the web schedule writers
# --------------------------------------------------------------------------- #
def _entry(conn, **extra):
    return {"social_connection_id": str(conn.id), **extra}


def test_web_next_slot_on_a_slots_off_account_is_refused_whole(db, client, off):
    user, x = off
    bsky = make_bluesky_connection(db, user, platform_username="on.bsky")
    _prefs(db, user, bsky)
    post = make_post(db, user)
    db.commit()

    res = client.post("/api/v1/scheduled-posts/", json={
        "post_id": str(post.id), "mode": "reminder",
        "entries": [_entry(bsky, when="next_slot"), _entry(x, when="next_slot")],
    }, headers=auth_headers(user))
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "slots_off" and res.json()["accounts"] == ["@quiet"]
    assert "Pick a time" in res.json()["detail"]

    plan = client.put(f"/api/v1/scheduled-posts/plans/{post.id}", json={"create": [
        _entry(bsky, when="next_slot", mode="reminder"), _entry(x, when="next_slot", mode="reminder"),
    ]}, headers=auth_headers(user))
    assert plan.status_code == 409 and plan.json()["code"] == "slots_off"
    db.expire_all()
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 0

    at = (datetime.now(timezone.utc) + 3 * H).replace(microsecond=0)
    timed = client.post("/api/v1/scheduled-posts/", json={
        "post_id": str(post.id), "mode": "reminder", "entries": [_entry(x, scheduled_at=at.isoformat())],
    }, headers=auth_headers(user))
    assert timed.status_code == 201, timed.text


# --------------------------------------------------------------------------- #
# MCP and REST
# --------------------------------------------------------------------------- #
def _turn_off(db, user, conn):
    _prefs(db, user, conn, enabled=False)
    db.commit()


async def test_mcp_next_slot_paths_answer_slots_off_and_queue_nothing(db, fake_redis, solo):
    from fastmcp.exceptions import ToolError

    from app.mcp.tools_bulk import bulk_deliveries
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_insights import get_posting_slots
    from app.mcp.tools_publish import schedule_draft

    user, conn, _grant = solo
    _turn_off(db, user, conn)
    post = make_post(db, user)
    db.commit()

    for call in (
        schedule_draft(post_id=str(post.id), scheduled_at="next_slot"),
        bulk_deliveries(action="schedule", items=[{"post_id": str(post.id), "scheduled_at": "next_slot"}]),
        create_draft(parts=[{"text": "a queued one"}], scheduled_at="next_slot"),
    ):
        with pytest.raises(ToolError) as raised:
            await call
        body = json.loads(str(raised.value))
        assert body["code"] == "slots_off" and body["accounts"] == ["@me"], body
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1  # create_draft saved none

    slots = await get_posting_slots()
    assert slots["slots"] == [] and slots["slots_enabled"] is False and "off" in slots["note"]
    queued = await get_posting_slots(queue=True)
    assert queued["slots"] == [] and queued["slots_enabled"] is False


async def test_mcp_bulk_with_one_slots_off_account_queues_nothing(db, fake_redis, solo):
    from fastmcp.exceptions import ToolError

    from app.mcp.tools_bulk import bulk_deliveries
    from tests.factories.credits import grant_channels

    user, x, _grant = solo
    grant_channels(db, user)  # a second account needs its slot, or it is suspended
    _prefs(db, user, x)
    bsky = make_bluesky_connection(db, user, platform_username="off.bsky")
    _turn_off(db, user, bsky)
    on, off_post = make_post(db, user, content="on"), make_post(db, user, content="off", social_connection_id=bsky.id)
    db.commit()

    with pytest.raises(ToolError) as raised:
        await bulk_deliveries(action="schedule", items=[
            {"post_id": str(on.id), "scheduled_at": "next_slot"},
            {"post_id": str(off_post.id), "scheduled_at": "next_slot"},
        ])
    assert json.loads(str(raised.value))["code"] == "slots_off"
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


async def test_rest_mode_queue_is_409_slots_off(fastapi_app, db, fake_redis):
    from app.mcp.scopes import SCOPE_PUBLISH
    from app.services import api_keys

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _turn_off(db, user, conn)
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as http:
        res = await http.post("/api/v1/posts", headers={"Authorization": f"Bearer {key}"},
                              json={"parts": [{"text": "q1"}], "mode": "queue"})
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "slots_off" and res.json()["post_id"]


# --------------------------------------------------------------------------- #
# the Postory Agent
# --------------------------------------------------------------------------- #
def test_agent_queue_on_a_slots_off_account_asks_for_a_time(db, off):
    from app.agents.graph.pipeline.schedule_queue import schedule_post
    from app.agents.graph.schedule_refusals import refusal_line

    user, conn = off
    post = make_post(db, user, social_connection_id=conn.id)
    [result] = schedule_post(db, user, post, [str(conn.id)], queue.NEXT_SLOT)
    assert (result["op"], result["ok"], result["code"]) == ("schedule_next_slot", False, "slots_off")
    assert result["params"]["accounts"] == ["@quiet"]
    assert db.query(ScheduledPost).count() == 0
    line = refusal_line({}, result, False)
    assert "@quiet" in line and "time" in line
