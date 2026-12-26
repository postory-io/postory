"""The composer's Repeat and Auto-plug on MCP and ``/api/v1``:
``set_repeat`` / ``set_auto_plug``, ``PUT|DELETE
/api/v1/drafts/{id}/repeat`` and ``PUT …/auto-plug``.

* one engine: the app's ``repeat.set_repeat`` / ``clear_repeat`` and
  ``plugs.config`` / ``runs.save_plug``; its refusals in our codes;
* ``get_draft`` reads both;
* a series or plug an app set keeps its grant: a copy's auto-publish row carries
  the grant bound as an MCP schedule (the publisher's check passes while it is
  healthy), no copy while it is revoked, and the grant's revoke stops the
  series, cancels the copy's row and removes the plug; the user's own write in
  the web app takes either over;
* a plug no delivery would run is refused, never answered as set.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.mcp_oauth import McpOAuthGrant
from app.models.notification import Notification
from app.models.post import Post
from app.models.post_plug_run import CANCELED, WATCHING, PostPlugRun
from app.models.scheduled_post import ScheduledPost
from app.services.plugs import runs as plug_runs
from app.services.posts import repeat
from tests.factories import make_bluesky_connection, make_linkedin_connection, make_post, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _post(db, post_id) -> Post:
    db.expire_all()
    return db.get(Post, post_id)


def _pause_notices(db, user) -> list[Notification]:
    return db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "repeat_paused",
    ).all()


async def _scheduled(db, user, connection, minutes=30):
    """A draft queued by the AI app (its auto row carries the grant)."""
    from app.mcp.tools_publish import schedule_draft

    post = make_post(db, user, social_connection_id=connection.id, content="Weekly tip")
    db.commit()
    at = (_now() + timedelta(minutes=minutes)).replace(microsecond=0)
    await schedule_draft(post_id=str(post.id), scheduled_at=at.isoformat())
    return post, at


# --------------------------------------------------------------------------- #
# set_repeat
# --------------------------------------------------------------------------- #
async def test_repeat_is_set_read_and_stopped(db, fake_redis, solo):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_post_automation import set_repeat

    user, x, grant_id = solo
    post, at = await _scheduled(db, user, x)

    body = await set_repeat(post_id=str(post.id), interval="1w")
    assert body["repeat"]["interval"] == "1w"
    assert body["repeat"]["next_occurrence_at"] == (at + timedelta(weeks=1)).isoformat()
    assert body["repeat"]["next_occurrence_at_local"]
    # X refuses a copy identical to a recent post: said in words, with its code.
    assert body["repeat"]["warnings"][0]["code"] == "x_duplicate_content"
    assert "X refuses" in body["repeat"]["warnings"][0]["message"]
    stored = _post(db, post.id)
    assert (stored.repeat_interval, stored.repeat_mcp_grant_id) == ("1w", grant_id)

    draft = (await get_draft(post_id=str(post.id)))["draft"]
    assert draft["repeat"]["interval"] == "1w" and "auto_plug" not in draft
    # The app's own read answers the same series.
    assert repeat.repeat_state(db, user, post.id).interval == "1w"

    off = await set_repeat(post_id=str(post.id), interval="off")
    assert off["repeat"]["interval"] is None and off["repeat"]["next_occurrence_at"] is None
    stored = _post(db, post.id)
    assert (stored.repeat_interval, stored.repeat_mcp_grant_id) == (None, None)
    assert "repeat" not in (await get_draft(post_id=str(post.id)))["draft"]


async def test_scheduling_a_draft_that_still_repeats_says_so(db, fake_redis, solo):
    """A cancelled schedule keeps the repeat: the next one starts it again, and its answer names it."""
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, x, _grant = solo
    post, at = await _scheduled(db, user, x)
    await set_repeat(post_id=str(post.id), interval="1w")
    row = db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).one()
    await cancel_scheduled(scheduled_post_id=str(row.id))
    assert (await get_draft(post_id=str(post.id)))["draft"]["repeat"]["interval"] == "1w"

    again = await schedule_draft(post_id=str(post.id), scheduled_at=at.isoformat())
    assert again["repeat"]["interval"] == "1w"
    assert again["repeat"]["next_occurrence_at"] == (at + timedelta(weeks=1)).isoformat()
    assert "This post repeats" in again["note"]

    # With no repeat, the answer names none.
    plain = make_post(db, user, social_connection_id=x.id, content="Once")
    db.commit()
    once = await schedule_draft(post_id=str(plain.id), scheduled_at=(at + timedelta(hours=3)).isoformat())
    assert "repeat" not in once and "repeats" not in once["note"]


async def test_a_youtube_account_takes_no_repeat_and_joins_no_series(db, fake_redis, solo):
    """A draft for it, a delivery on it, and a series it would join."""
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import schedule_draft
    from tests.factories import make_connection

    user, x, _grant = solo
    youtube = make_connection(db, user, platform="youtube", platform_username="chan", token_status="valid")
    draft = make_post(db, user, social_connection_id=youtube.id)
    db.commit()

    def refused(raised, message):
        error = _error(raised)
        assert (error["code"], error["capability"], error["network"], error["connection_id"], error["message"]) == (
            "capability_unsupported", "repeat", "youtube", str(youtube.id), message)

    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(draft.id), interval="1w")
    refused(raised, "YouTube doesn't allow repeating posts: this post goes there.")
    make_scheduled_post(db, user, draft, youtube, scheduled_at=_now() + timedelta(hours=1), status="pending")
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(draft.id), interval="1w")
    refused(raised, "YouTube doesn't allow repeating posts: this post has a delivery there.")
    assert _post(db, draft.id).repeat_interval is None

    post, at = await _scheduled(db, user, x)
    await set_repeat(post_id=str(post.id), interval="1w")
    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), connection_id=str(youtube.id), scheduled_at=at.isoformat())
    refused(raised, "YouTube doesn't allow repeating posts, and this post repeats.")


async def test_repeat_refusals_are_the_apps_in_our_codes(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat

    user, x, _grant = solo
    draft = make_post(db, user, social_connection_id=x.id)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(draft.id), interval="1d")
    assert _error(raised)["code"] == "conflict" and _error(raised)["hint_id"] == "schedule_then_repeat"

    post, at = await _scheduled(db, user, x)
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1d", until="2020-01-01T00:00:00Z")
    assert (_error(raised)["code"], _error(raised)["field"]) == ("invalid_argument", "until")
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w", until=(at + timedelta(days=2)).isoformat())
    err = _error(raised)
    assert err["code"] == "repeat_until_before_first"
    assert err["first_occurrence_at"] == (at + timedelta(weeks=1)).isoformat()

    copy = make_post(db, user, social_connection_id=x.id, status="scheduled", repeat_source_id=post.id,
                     repeat_occurrence_at=at + timedelta(days=7))
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(copy.id), interval="1d")
    assert (_error(raised)["code"], _error(raised)["source_post_id"]) == ("conflict", str(post.id))
    assert _post(db, post.id).repeat_interval is None  # a refusal wrote nothing


async def test_another_users_post_is_not_found_and_no_publish_scope_is_refused(db, fake_redis, monkeypatch, solo):
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.mcp.tools_post_automation import set_auto_plug, set_repeat
    from tests.factories import make_user, make_x_connection

    user, x, _grant = solo
    post, _at = await _scheduled(db, user, x)
    other = make_user(db)
    make_x_connection(db, other, platform_user_id="2", platform_username="other")
    as_caller(monkeypatch, db, other)
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1d")
    assert _error(raised)["code"] == "not_found"
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(post.id), min_likes=5, repost=True)
    assert _error(raised)["code"] == "not_found"

    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])
    for call in (set_repeat(post_id=str(post.id), interval="1d"),
                 set_auto_plug(post_id=str(post.id), min_likes=5, repost=True)):
        with pytest.raises(ToolError) as raised:
            await call
        assert _error(raised)["code"] == "scope_required"


# --------------------------------------------------------------------------- #
# a grant's series and plug
# --------------------------------------------------------------------------- #
async def test_a_grants_copy_carries_the_grant_and_its_revoke_stops_everything(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug, set_repeat
    from app.services.publish.mcp_authorization import mcp_delivery_denial
    from app.services.publish.mcp_cancel import cancel_grant_deliveries

    user, x, grant_id = solo
    post, at = await _scheduled(db, user, x)
    await set_auto_plug(post_id=str(post.id), min_likes=3, reply="More in the thread", repost=True)
    await set_repeat(post_id=str(post.id), interval="1d")

    db.commit()  # the tick rolls back on a no-op series; keep the arrangement
    made = repeat.spawn_due(db, now=at + timedelta(hours=1))
    assert len(made) == 1
    copy = _post(db, made[0])
    assert copy.status == "scheduled" and copy.plug_mcp_grant_id == grant_id and copy.plug_min_likes == 3
    row = db.query(ScheduledPost).filter(ScheduledPost.post_id == copy.id).one()
    assert (row.mcp_grant_id, row.mode, row.status, row.scheduled_at) == (grant_id, "auto", "pending",
                                                                         at + timedelta(days=1))
    assert row.parts_confirmed_at is not None and row.mcp_grant_token_version is not None
    assert mcp_delivery_denial(db, row) is None  # the publisher's check passes while the grant is healthy

    # A watching run on the origin, as if it went out.
    origin_row = db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).one()
    origin_row.status, origin_row.platform_post_id, origin_row.published_at = "published", "111", _now()
    db.commit()
    plug_runs.start_for_delivery(db, origin_row)
    db.commit()

    cancelled = cancel_grant_deliveries(db, user, grant_id, reason="user")
    assert row.id in cancelled.scheduled_ids
    origin, copy = _post(db, post.id), db.get(Post, copy.id)
    assert (origin.repeat_interval, origin.repeat_mcp_grant_id) == (None, None)
    assert (origin.plug_min_likes, origin.plug_mcp_grant_id) == (None, None)
    assert (copy.plug_min_likes, copy.plug_mcp_grant_id) == (None, None)
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    run = db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).one()
    assert (run.status, run.error_code) == (CANCELED, "plug_removed")


async def test_no_copy_while_the_grant_is_revoked(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat

    user, x, grant_id = solo
    post, at = await _scheduled(db, user, x)
    await set_repeat(post_id=str(post.id), interval="1d")
    db.get(McpOAuthGrant, grant_id).revoked_at = _now()  # revoked past the lifecycle (a test's shortcut)
    db.commit()
    assert repeat.spawn_due(db, now=at + timedelta(hours=1)) == []


async def test_the_users_own_write_takes_over(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug, set_repeat
    from app.schemas.auto_plug import AutoPlugInput
    from app.services.plugs import config

    user, x, grant_id = solo
    post, _at = await _scheduled(db, user, x)
    await set_repeat(post_id=str(post.id), interval="1d")
    await set_auto_plug(post_id=str(post.id), min_likes=3, repost=True)

    db.expire_all()  # the web route's own session reads the row fresh
    repeat.set_repeat(db, user, post.id, "1w", None)  # the web route's call
    assert _post(db, post.id).repeat_mcp_grant_id is None

    stored = _post(db, post.id)
    config.apply_plug_fields(stored, AutoPlugInput(plug_min_likes=3, plug_repost=True), user=user)  # a resend
    assert stored.plug_mcp_grant_id == grant_id
    config.apply_plug_fields(stored, AutoPlugInput(plug_min_likes=4), user=user)  # a change
    assert stored.plug_mcp_grant_id is None


# --------------------------------------------------------------------------- #
# set_auto_plug
# --------------------------------------------------------------------------- #
async def test_a_drafts_plug_is_set_read_changed_and_removed(db, fake_redis, solo):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, grant_id = solo
    post = make_post(db, user, social_connection_id=x.id)
    db.commit()

    body = await set_auto_plug(post_id=str(post.id), min_likes=10, reply="Link in bio", repost=True)
    plug = body["auto_plug"]
    assert (plug["min_likes"], plug["window_minutes"], plug["reply"], plug["repost"]) == (10, 1440, "Link in bio", True)
    assert plug["accounts"] == [{"connection_id": str(x.id), "label": plug["accounts"][0]["label"], "runs": True}]
    assert _post(db, post.id).plug_mcp_grant_id == grant_id
    assert (await get_draft(post_id=str(post.id)))["draft"]["auto_plug"]["min_likes"] == 10

    changed = await set_auto_plug(post_id=str(post.id), window_minutes=360)
    assert (changed["auto_plug"]["window_minutes"], changed["auto_plug"]["reply"]) == (360, "Link in bio")

    removed = await set_auto_plug(post_id=str(post.id), min_likes=0)
    assert removed["auto_plug"] is None and removed["message"] == "The Auto-plug was removed."
    stored = _post(db, post.id)
    assert (stored.plug_min_likes, stored.plug_reply, stored.plug_repost, stored.plug_mcp_grant_id) == (
        None, None, False, None)


async def test_plug_refusals(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, _grant = solo
    post = make_post(db, user, social_connection_id=x.id)
    bluesky = make_bluesky_connection(db, user)
    sky_post = make_post(db, user, social_connection_id=bluesky.id)
    linkedin = make_linkedin_connection(db, user)
    li_post = make_post(db, user, social_connection_id=linkedin.id)
    reply_post = make_post(db, user, social_connection_id=x.id, reply_to_platform_post_id="999")
    db.commit()

    cases = [
        (dict(post_id=str(post.id), min_likes=5), "auto_plug_no_action"),
        (dict(post_id=str(post.id), min_likes=5, window_minutes=90), "invalid_argument"),
        (dict(post_id=str(li_post.id), min_likes=5, repost=True), "capability_unsupported"),
        (dict(post_id=str(reply_post.id), min_likes=5, repost=True), "auto_plug_unavailable"),
        (dict(post_id=str(post.id), reply="hi"), "invalid_argument"),  # no plug and no min_likes
    ]
    for kwargs, code in cases:
        with pytest.raises(ToolError) as raised:
            await set_auto_plug(**kwargs)
        assert _error(raised)["code"] == code, kwargs
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(sky_post.id), min_likes=5, reply="w" * 400)  # Bluesky: 300
    err = _error(raised)
    assert (err["code"], err["limit"], err["count"]) == ("auto_plug_reply_too_long", 300, 400)
    for checked in (post, sky_post, li_post, reply_post):
        assert _post(db, checked.id).plug_min_likes is None  # a refusal wrote nothing


async def test_a_post_that_went_out_without_a_plug_is_refused(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, _grant = solo
    post = make_post(db, user, social_connection_id=x.id, status="published")
    make_scheduled_post(db, user, post, x, status="published", platform_post_id="1",
                        published_at=_now(), published_part_count=1)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(post.id), min_likes=5, repost=True)
    err = _error(raised)
    assert (err["code"], err["reason"]) == ("auto_plug_unavailable", "already_sent")
    assert _post(db, post.id).plug_min_likes is None


async def test_a_sent_posts_watching_run_follows_then_a_settled_one_refuses(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, _grant = solo
    post = make_post(db, user, social_connection_id=x.id, status="published",
                     plug_min_likes=5, plug_window_minutes=60, plug_repost=True)
    row = make_scheduled_post(db, user, post, x, status="published", platform_post_id="1",
                              published_at=_now(), published_part_count=1)
    db.commit()
    plug_runs.start_for_delivery(db, row)
    db.commit()

    body = await set_auto_plug(post_id=str(post.id), window_minutes=1440)
    assert body["auto_plug"]["runs"][0]["status"] == WATCHING
    run = db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).one()
    assert run.deadline_at == run.started_at + timedelta(minutes=1440)

    run.status = "not_reached"
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(post.id), min_likes=9)
    assert _error(raised)["code"] == "auto_plug_settled"


@pytest.mark.parametrize("tz,until,utc,local", [
    ("Europe/Warsaw", "2027-02-01", "2027-02-01T22:59:59+00:00", "2027-02-01T23:59:59+01:00"),
    ("America/New_York", "2027-02-01", "2027-02-02T04:59:59+00:00", "2027-02-01T23:59:59-05:00"),
    # The days the clocks change: the offset of their last evening.
    ("Europe/Warsaw", "2027-03-28", "2027-03-28T21:59:59+00:00", "2027-03-28T23:59:59+02:00"),
    ("America/New_York", "2027-11-07", "2027-11-08T04:59:59+00:00", "2027-11-07T23:59:59-05:00"),
    (None, "2027-02-01", "2027-02-01T23:59:59+00:00", "2027-02-01T23:59:59+00:00"),
    ("America/New_York", "9999-12-31", "9999-12-31T23:59:59+00:00", "9999-12-31T18:59:59-05:00"),
    # With an offset: as it is. A clock time without one: the user's clock (was UTC).
    ("Europe/Warsaw", "2027-02-01T10:00:00-05:00", "2027-02-01T15:00:00+00:00", "2027-02-01T16:00:00+01:00"),
    ("Europe/Warsaw", "2027-02-01T10:00:00", "2027-02-01T09:00:00+00:00", "2027-02-01T10:00:00+01:00"),
])
async def test_a_bare_until_is_the_users_whole_day(db, fake_redis, solo, tz, until, utc, local):
    """The last moment of that day on the saved clock, as the
    composer and the chat store it; over MCP and over ``/api/v1``."""
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.mcp.tools_post_automation import set_repeat
    from app.services import api_keys

    user, x, _grant = solo
    user.calendar_preferences = {"tz": tz} if tz else {}
    post, _at = await _scheduled(db, user, x)
    repeat_ = (await set_repeat(post_id=str(post.id), interval="1w", until=until))["repeat"]
    assert (repeat_["until"], repeat_["until_local"]) == (utc, local)

    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        put = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1w", "until": until},
                               headers={"Authorization": f"Bearer {secret}"})
    assert put.status_code == 200, put.text
    assert (put.json()["repeat"]["until"], put.json()["repeat"]["until_local"]) == (utc, local)


async def test_a_bare_until_that_is_no_day_is_refused(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat

    user, x, _grant = solo
    post, _at = await _scheduled(db, user, x)
    for bad in ("2027-02-30", "soon"):
        with pytest.raises(ToolError) as raised:
            await set_repeat(post_id=str(post.id), interval="1w", until=bad)
        assert _error(raised)["code"] == "invalid_argument"


def test_the_day_ends_at_the_second_2359_where_the_clock_goes_back_over_it():
    from datetime import date
    from zoneinfo import ZoneInfo

    from app.mcp.user_time import day_end

    # Paraguay, 23 March 2024: 24:00 was 23:00 again.
    assert day_end(date(2024, 3, 23), ZoneInfo("America/Asuncion")).isoformat() == "2024-03-24T03:59:59+00:00"


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
async def test_rest_routes_run_the_same_operations(db, fake_redis, solo, monkeypatch):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys

    user, x, _grant = solo
    post, at = await _scheduled(db, user, x)
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        put = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "2w"}, headers=headers)
        assert put.status_code == 200, put.text
        assert put.json()["repeat"]["interval"] == "2w"
        assert _post(db, post.id).repeat_mcp_grant_id is not None
        bad = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1w", "until":
                               (at + timedelta(days=1)).isoformat()}, headers=headers)
        assert (bad.status_code, bad.json()["code"]) == (422, "repeat_until_before_first")
        gone = await client.delete(f"/api/v1/drafts/{post.id}/repeat", headers=headers)
        assert gone.status_code == 200 and gone.json()["repeat"]["interval"] is None

        plug = await client.put(f"/api/v1/drafts/{post.id}/auto-plug", json={"min_likes": 4, "repost": True},
                                headers=headers)
        assert plug.status_code == 200, plug.text
        assert plug.json()["auto_plug"]["min_likes"] == 4
        none = await client.put(f"/api/v1/drafts/{post.id}/auto-plug", json={"min_likes": 4, "repost": False},
                                headers=headers)
        assert (none.status_code, none.json()["code"]) == (422, "auto_plug_no_action")
        read = await client.get(f"/api/v1/drafts/{post.id}", headers=headers)
        assert read.json()["draft"]["auto_plug"]["repost"] is True

        # A key without the publish scope: refused, nothing written.
        _row, drafts_only = api_keys.create_key(db, user, name="drafts", scopes=[SCOPE_DRAFTS])
        db.commit()
        refused = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"},
                                   headers={"Authorization": f"Bearer {drafts_only}"})
        assert (refused.status_code, refused.json()["code"]) == (403, "scope_required")
        assert _post(db, post.id).repeat_interval is None


# --------------------------------------------------------------------------- #
# a post sent by Publish now (finding 2)
# --------------------------------------------------------------------------- #
def _sent_now(db, user, x, **plug):
    """A post that went out by Publish now: a successful direct delivery, no schedule row."""
    from tests.factories import make_publish_task

    post = make_post(db, user, social_connection_id=x.id, status="published", content="Launch day", **plug)
    task = make_publish_task(db, user, status="success", post=post, connection=x,
                             platform_post_id="555", completed_at=_now())
    db.commit()
    return post, task


async def test_a_publish_now_post_is_told_it_cannot_repeat_and_the_named_remedy_works(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import schedule_draft
    from app.mcp.tools_restore import duplicate_draft

    user, x, grant_id = solo
    post, _task = _sent_now(db, user, x)
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w")
    err = _error(raised)
    assert (err["code"], err["hint_id"]) == ("conflict", "duplicate_then_repeat")
    assert "duplicate_draft" in err["hint"]
    assert _post(db, post.id).repeat_interval is None

    # The remedy it names: duplicate, schedule the copy, repeat the copy.
    copy_id = (await duplicate_draft(post_id=str(post.id)))["draft"]["id"]
    at = (_now() + timedelta(minutes=30)).replace(microsecond=0)
    await schedule_draft(post_id=copy_id, scheduled_at=at.isoformat())
    body = await set_repeat(post_id=copy_id, interval="1w")
    assert body["repeat"]["next_occurrence_at"] == (at + timedelta(weeks=1)).isoformat()
    assert _post(db, copy_id).repeat_mcp_grant_id == grant_id


async def test_a_publish_now_posts_watching_plug_is_changed(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, _grant = solo
    post, task = _sent_now(db, user, x, plug_min_likes=5, plug_window_minutes=60, plug_repost=True)
    plug_runs.start_for_delivery(db, task)
    db.commit()
    body = await set_auto_plug(post_id=str(post.id), min_likes=8, reply="More in the thread")
    assert body["message"] == "The Auto-plug is set."
    (run,) = body["auto_plug"]["runs"]
    assert (run["status"], run["delivery_id"]) == (WATCHING, str(task.id))
    assert body["auto_plug"]["accounts"][0]["runs"] is True
    assert _post(db, post.id).plug_min_likes == 8

    # The same post without a plug: nothing left to send, so refused (not set).
    bare, _task = _sent_now(db, user, x)
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(bare.id), min_likes=5, repost=True)
    assert (_error(raised)["code"], _error(raised)["reason"]) == ("auto_plug_unavailable", "already_sent")


async def test_rest_names_the_publish_now_remedy_in_routes(db, fake_redis, solo):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys

    user, x, _grant = solo
    post, _task = _sent_now(db, user, x)
    draft = make_post(db, user, social_connection_id=x.id)
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        sent = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"}, headers=headers)
        plain = await client.put(f"/api/v1/drafts/{draft.id}/repeat", json={"interval": "1d"}, headers=headers)
    assert sent.status_code == 409 and sent.json()["hint_id"] == "duplicate_then_repeat"
    assert sent.json()["hint"].startswith("POST /api/v1/drafts/")
    assert "/duplicate" in sent.json()["hint"] and "duplicate_draft" not in sent.json()["hint"]
    assert plain.status_code == 409 and plain.json()["hint_id"] == "schedule_then_repeat"


# --------------------------------------------------------------------------- #
# state read at write time
# --------------------------------------------------------------------------- #
def _direct(db, user, x, status, *, parts=0, post=None):
    from tests.factories import make_publish_task

    post = post or make_post(db, user, social_connection_id=x.id, status="draft", content="Launch day")
    make_publish_task(db, user, status=status, post=post, connection=x, published_part_count=parts,
                      platform_post_id="555" if status == "success" else None,
                      completed_at=_now() if status in ("success", "failed") else None)
    db.commit()
    return post


@pytest.mark.parametrize("status,parts", [("pending", 0), ("publishing", 0), ("publishing", 1)])
async def test_a_publish_now_still_going_is_named_in_progress_never_sent(db, fake_redis, solo, status, parts):
    from app.mcp.tools_post_automation import set_repeat
    from app.models.publish_task import PublishTask

    user, x, _grant = solo
    post = _direct(db, user, x, status, parts=parts)
    task = db.query(PublishTask).filter(PublishTask.post_id == post.id).one()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w")
    err = _error(raised)
    assert (err["code"], err["hint_id"], err["task_id"]) == ("conflict", "poll_task_then_repeat", str(task.id))
    assert "has not finished" in err["message"] and "get_publish_status" in err["hint"]
    assert "duplicate" not in err["hint"]
    assert _post(db, post.id).repeat_interval is None


async def test_each_publish_now_state_gets_its_own_answer(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat

    user, x, _grant = solo
    failed = _direct(db, user, x, "failed")
    sent_and_going = _direct(db, user, x, "pending", post=_direct(db, user, x, "success"))
    sent = _direct(db, user, x, "success")
    for post, hint_id in ((failed, "schedule_then_repeat"), (sent_and_going, "poll_task_then_repeat"),
                          (sent, "duplicate_then_repeat")):
        with pytest.raises(ToolError) as raised:
            await set_repeat(post_id=str(post.id), interval="1d")
        assert _error(raised)["hint_id"] == hint_id, post.id


async def test_rest_words_the_in_progress_answer_in_routes(db, fake_redis, solo):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.models.publish_task import PublishTask
    from app.services import api_keys

    user, x, _grant = solo
    post = _direct(db, user, x, "pending")
    task = db.query(PublishTask).filter(PublishTask.post_id == post.id).one()
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        res = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"},
                               headers={"Authorization": f"Bearer {secret}"})
    body = res.json()
    assert (res.status_code, body["hint_id"]) == (409, "poll_task_then_repeat")
    assert body["hint"] == (f"Poll GET /api/v1/deliveries/{task.id}; once it has ended, "
                            f"PUT /api/v1/drafts/{post.id}/repeat again for what to do next.")


async def test_a_plug_is_set_on_a_post_whose_run_settled_while_a_delivery_is_still_queued(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug
    from app.models.post_plug_run import FIRED

    user, x, _grant = solo
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=x.id, status="scheduled", content="Launch",
                     plug_min_likes=5, plug_window_minutes=60, plug_repost=True)
    out = make_scheduled_post(db, user, post, x, status="published", platform_post_id="111",
                              platform_post_ids=["111"], published_part_count=1, published_at=_now())
    queued = make_scheduled_post(db, user, post, bsky, status="pending",
                                 scheduled_at=_now() + timedelta(hours=2))
    db.commit()
    plug_runs.start_for_delivery(db, out)
    db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).update({"status": FIRED})
    db.commit()

    body = await set_auto_plug(post_id=str(post.id), min_likes=9)
    assert body["message"] == "The Auto-plug is set." and _post(db, post.id).plug_min_likes == 9

    # Nothing left to go out: the settled plug is read-only, as the app's own save says.
    db.get(ScheduledPost, queued.id).status = "published"
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_auto_plug(post_id=str(post.id), min_likes=4)
    assert _error(raised)["code"] == "auto_plug_settled"


async def test_an_app_disconnected_while_the_call_ran_sets_nothing(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_auto_plug, set_repeat

    user, x, grant_id = solo
    post, _at = await _scheduled(db, user, x)
    db.get(McpOAuthGrant, grant_id).revoked_at = _now()  # its revoke landed after the call was verified
    db.commit()
    for call in (lambda: set_repeat(post_id=str(post.id), interval="1d"),
                 lambda: set_auto_plug(post_id=str(post.id), min_likes=3, repost=True)):
        with pytest.raises(ToolError) as raised:
            await call()
        assert _error(raised)["code"] == "app_disconnected"
    stored = _post(db, post.id)
    assert (stored.repeat_interval, stored.repeat_mcp_grant_id, stored.plug_min_likes) == (None, None, None)


async def test_a_copys_rows_are_not_queued_once_its_grant_was_revoked_after_the_copy(db, fake_redis, solo, monkeypatch):
    from app.mcp.tools_post_automation import set_repeat
    from app.services.publish.mcp_cancel import cancel_grant_deliveries

    user, x, grant_id = solo
    post, at = await _scheduled(db, user, x)
    await set_repeat(post_id=str(post.id), interval="1d")
    db.commit()

    def revoke_then_copy(db_, origin, copy_id):
        # The Disconnect lands between the copy's commit and its rows.
        db_.get(McpOAuthGrant, grant_id).revoked_at = _now()
        cancel_grant_deliveries(db_, user, grant_id, reason="user")
        return True

    monkeypatch.setattr(repeat, "_copy_media", revoke_then_copy)
    (copy_id,) = repeat.spawn_due(db, now=at + timedelta(hours=1))
    queued = db.query(ScheduledPost).filter(
        ScheduledPost.post_id == copy_id, ScheduledPost.status == "pending",
    ).all()
    assert queued == []
    assert _post(db, copy_id).status == "draft"
    assert _post(db, post.id).repeat_interval is None
    assert _pause_notices(db, user) == []  # the revoke stopped the series: nothing waits on the user


async def test_a_copy_its_grant_may_not_queue_pauses_the_series_and_says_so(db, fake_redis, solo, monkeypatch):
    """The app still holds the series, so its draft blocks it: the user is told, and every read says it."""
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_post_automation import set_repeat

    user, x, _grant_id = solo
    post, at = await _scheduled(db, user, x)
    body = await set_repeat(post_id=str(post.id), interval="1d")
    assert body["repeat"]["paused_by_post_id"] is None
    db.commit()

    def refuse(*_a, **_k):
        raise repeat.GrantRefused("AI publishing is off")

    monkeypatch.setattr(repeat, "hold_delivery_grant", refuse)
    (copy_id,) = repeat.spawn_due(db, now=at + timedelta(hours=1))
    (note,) = _pause_notices(db, user)
    assert (note.data["post_id"], note.data["reason"]) == (str(copy_id), "grant_refused")

    read = (await get_draft(post_id=str(post.id)))["draft"]["repeat"]
    assert (read["paused_by_post_id"], read["next_occurrence_at"]) == (str(copy_id), None)
    again = await set_repeat(post_id=str(post.id), interval="1d")
    assert again["repeat"]["paused_by_post_id"] == str(copy_id) and "paused" in again["message"]


async def test_a_copy_skips_a_plug_whose_app_lost_publish_before_its_removal_ran(db, fake_redis, solo):
    from app.mcp.registry import SCOPE_PUBLISH
    from app.mcp.tools_post_automation import set_auto_plug

    user, x, grant_id = solo
    post, at = await _scheduled(db, user, x)
    await set_auto_plug(post_id=str(post.id), min_likes=3, repost=True)
    repeat.set_repeat(db, user, post.id, "1d", None)  # the user's own series
    grant = db.get(McpOAuthGrant, grant_id)
    grant.scopes = [s for s in grant.scopes if s != SCOPE_PUBLISH]  # committed before its cancellation runs
    db.commit()
    (copy_id,) = repeat.spawn_due(db, now=at + timedelta(hours=1))
    copy = _post(db, copy_id)
    assert (copy.plug_min_likes, copy.plug_mcp_grant_id, copy.plug_repost) == (None, None, False)


# --------------------------------------------------------------------------- #
# every named next call is one the server takes
# --------------------------------------------------------------------------- #
def _no_series_post(db, user, x, case):
    """A post the repeat engine finds no scheduled delivery of: ``case`` is
    ``(table, status, parts)`` (one delivery row) or ``("post", status, 0)``."""
    from tests.factories import make_publish_task

    table, status, parts = case
    post = make_post(db, user, social_connection_id=x.id, content="Launch day",
                     status=status if table == "post" else ("archived" if status == "success" else "draft"))
    if table == "publish":
        make_publish_task(db, user, status=status, post=post, connection=x, published_part_count=parts,
                          platform_post_id="555" if status == "success" or parts else None,
                          platform_post_ids=["555"] if parts else None,
                          completed_at=_now() if status in ("success", "failed") else None)
    elif table == "schedule":
        make_scheduled_post(db, user, post, x, status=status, published_part_count=parts,
                            platform_post_ids=["555"] if parts else None,
                            scheduled_at=_now() - timedelta(hours=1))
    db.commit()
    return post


async def _follow(db, post_id: str, err: dict) -> str:
    """Make the call ``err`` names and see it accepted; ``set_repeat`` then
    repeats the post (or its copy). Answers how it ended."""
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import get_publish_status, schedule_draft
    from app.mcp.tools_restore import duplicate_draft, restore_draft

    at = (_now() + timedelta(minutes=30)).replace(microsecond=0).isoformat()
    for _step in range(4):
        hint_id = err.get("hint_id")
        if hint_id == "poll_task_then_repeat":
            await get_publish_status(task_id=err["task_id"])  # named, answered
            return "polled"
        if err.get("code") == "no_account":
            return "no_account"  # the user connects one; no call to make
        if hint_id == "restore_archived":
            await restore_draft(post_id=post_id)
        elif hint_id == "schedule_then_repeat":
            scheduled = await schedule_draft(post_id=post_id, scheduled_at=at)
            assert scheduled.get("scheduled_post_id"), scheduled
        elif hint_id == "duplicate_then_repeat":
            post_id = (await duplicate_draft(post_id=post_id))["draft"]["id"]
            await schedule_draft(post_id=post_id, scheduled_at=at)
        else:
            raise AssertionError(f"unfollowed answer {err}")
        try:
            body = await set_repeat(post_id=post_id, interval="1w")
        except ToolError as refused:
            err = json.loads(str(refused))
            continue
        if "repeat" not in body:  # a refusal the guard returns (no_account)
            err = body
            continue
        assert body["repeat"]["interval"] == "1w"
        return "repeats"
    raise AssertionError(f"no end after {err}")


_CASES = [
    # (table, status, published_part_count) -> how set_repeat answers
    (("post", "draft", 0), "schedule_then_repeat"),
    (("post", "archived", 0), "draft_archived"),
    (("publish", "pending", 0), "poll_task_then_repeat"),
    (("publish", "publishing", 1), "poll_task_then_repeat"),
    (("publish", "success", 0), "duplicate_then_repeat"),
    (("publish", "failed", 0), "schedule_then_repeat"),
    (("publish", "failed", 1), "partial_delivery"),
    (("schedule", "cancelled", 0), "schedule_then_repeat"),
    (("schedule", "cancelled", 1), "partial_delivery"),
    (("schedule", "skipped", 0), "schedule_then_repeat"),
    (("schedule", "skipped", 1), "partial_delivery"),
]


@pytest.mark.parametrize("case,answer", _CASES, ids=["-".join(map(str, c)) for c, _a in _CASES])
async def test_every_answer_with_no_schedule_names_a_call_the_server_takes(db, fake_redis, solo, case, answer):
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import schedule_draft

    user, x, _grant = solo
    post = _no_series_post(db, user, x, case)
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w")
    err = _error(raised)
    assert answer in (err["code"], err.get("hint_id")), err
    assert _post(db, post.id).repeat_interval is None
    if err["code"] == "partial_delivery":
        # No call to make: the original delivery resumes in Postory, and the
        # schedule set_repeat once named is refused with the same facts.
        assert (err["connection_id"], err["published_part_count"]) == (str(x.id), 1)
        assert "Postory" in err["hint"] and "schedule_draft" not in err["hint"]
        at = (_now() + timedelta(minutes=30)).replace(microsecond=0).isoformat()
        with pytest.raises(ToolError) as refused:
            await schedule_draft(post_id=str(post.id), scheduled_at=at, allow_republish=True)
        assert (_error(refused)["code"], _error(refused)["task_id"]) == ("partial_delivery", err["task_id"])
        return
    assert await _follow(db, str(post.id), err) == ("polled" if answer == "poll_task_then_repeat" else "repeats")


async def test_rest_answers_a_partial_delivery_in_its_own_words(db, fake_redis, solo):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys

    user, x, _grant = solo
    post = _no_series_post(db, user, x, ("publish", "failed", 1))
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        res = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"}, headers=headers)
        again = await client.post(f"/api/v1/drafts/{post.id}/schedule", headers=headers, json={
            "scheduled_at": (_now() + timedelta(minutes=30)).isoformat(), "allow_republish": True})
    body = res.json()
    assert (res.status_code, body["code"]) == (409, "partial_delivery")
    assert body["recovery_url"] and "hint_id" not in body and "/schedule" not in body["hint"]
    assert (again.status_code, again.json()["code"]) == (409, "partial_delivery")


async def test_a_two_account_draft_names_the_account_whose_delivery_has_live_parts(db, fake_redis, solo):
    from app.mcp.tools_post_automation import set_repeat
    from tests.factories import make_publish_task

    user, x, _grant = solo
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=x.id, content="Launch day",
                     per_connection_settings={str(bsky.id): {"target": True}})
    task = make_publish_task(db, user, status="failed", post=post, connection=bsky, published_part_count=1,
                             platform_post_ids=["at://1"], completed_at=_now())
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w")
    err = _error(raised)
    assert (err["code"], err["task_id"], err["connection_id"]) == ("partial_delivery", str(task.id), str(bsky.id))
    assert err["post_id"] == str(post.id) and err["account"]


# --------------------------------------------------------------------------- #
# a post with no account of its own takes schedule_draft's account choice
# --------------------------------------------------------------------------- #
async def _refusal(call) -> dict:
    """A refusal as the MCP guard answers it: raised, or (``no_account``, a
    setup step for the user) returned."""
    try:
        body = await call
    except ToolError as raised:
        return json.loads(str(raised))
    assert "code" in body and "repeat" not in body and "scheduled_post_id" not in body, body
    return body


@pytest.mark.parametrize("accounts,status,answer", [
    ("one_x", "archived", "draft_archived"),
    ("none", "archived", "draft_archived"),  # then, restored: no_account
    ("none", "draft", "no_account"),
    ("two_x", "draft", "account_choice_required"),
    ("two_x:schedule", "draft", "account_choice_required"),
    ("one_x", "draft", "schedule_then_repeat"),
])
async def test_a_post_with_no_account_answers_the_account_choice_schedule_draft_makes(
        db, fake_redis, monkeypatch, accounts, status, answer):
    accounts, _, remedy = accounts.partition(":")
    remedy = remedy or "default"
    from app.mcp.tools_post_automation import set_repeat
    from app.mcp.tools_publish import schedule_draft
    from tests.factories import make_credit_purchase, make_user, make_x_connection

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    for n in range({"none": 0, "one_x": 1, "two_x": 2}[accounts]):
        make_x_connection(db, user, platform_user_id=str(n + 1), platform_username=f"me{n}")
    as_caller(monkeypatch, db, user)
    post = make_post(db, user, social_connection_id=None, content="Launch day", status=status)
    db.commit()
    err = await _refusal(set_repeat(post_id=str(post.id), interval="1w"))
    assert answer in (err["code"], err.get("hint_id")), err
    assert _post(db, post.id).repeat_interval is None
    at = (_now() + timedelta(minutes=30)).replace(microsecond=0).isoformat()
    if answer in ("no_account", "account_choice_required"):
        # The schedule it would have named is refused the same way.
        refused = await _refusal(schedule_draft(post_id=str(post.id), scheduled_at=at))
        assert refused["code"] == err["code"] and err.get("hint")
        if answer == "account_choice_required":
            # Its own remedy (set_repeat takes no connection_id), the accounts kept.
            assert err["hint_id"] == "account_choice_then_repeat" and len(err["accounts"]) == 2
            assert "set_default_account" in err["hint"] and "schedule_draft with its connection_id" in err["hint"]
            if remedy == "default":
                from app.mcp.tools_accounts import set_default_account

                await set_default_account(connection_id=err["accounts"][0]["connection_id"])
                with pytest.raises(ToolError) as raised:
                    await set_repeat(post_id=str(post.id), interval="1w")
                assert await _follow(db, str(post.id), _error(raised)) == "repeats"
            else:
                await schedule_draft(post_id=str(post.id), scheduled_at=at,
                                     connection_id=err["accounts"][0]["connection_id"])
                body = await set_repeat(post_id=str(post.id), interval="1w")
                assert body["repeat"]["interval"] == "1w"
        return
    assert await _follow(db, str(post.id), err) == ("no_account" if accounts == "none" else "repeats")


async def test_rest_words_the_account_choice_remedy_in_routes(db, fake_redis, monkeypatch):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys
    from tests.factories import make_user, make_x_connection

    user = make_user(db)
    for n in range(2):
        make_x_connection(db, user, platform_user_id=str(n + 1), platform_username=f"me{n}")
    post = make_post(db, user, social_connection_id=None, content="Launch day")
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        res = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"},
                               headers={"Authorization": f"Bearer {secret}"})
    body = res.json()
    assert (res.status_code, body["code"], body["hint_id"]) == (409, "account_choice_required",
                                                                "account_choice_then_repeat")
    assert len(body["accounts"]) == 2 and "set_default_account" not in body["hint"]
    assert f"POST /api/v1/drafts/{post.id}/schedule" in body["hint"]
    assert f"PUT /api/v1/drafts/{post.id}/repeat again" in body["hint"]


# --------------------------------------------------------------------------- #
# the schedule path's account gates answer from their one home (2)
# --------------------------------------------------------------------------- #
def _gate(db, monkeypatch, user, x, gate):
    """Put the account ``schedule_draft`` would queue (``x``, or the one
    returned) behind ``gate``, a code of ``preflight.account_issues``."""
    from tests.factories import make_connection, make_x_connection

    if gate == "reconnect_required":
        x.token_status = "expired"
    elif gate == "reauth_required":
        x.auth_version = "oauth1"
    elif gate == "connection_suspended":
        # The plan's cap keeps the oldest account: a later one is suspended.
        return make_x_connection(db, user, platform_user_id="2", platform_username="spare",
                                 created_at=_now() + timedelta(days=1))
    elif gate == "network_paused":
        from app.services.networks.registry import get_provider

        monkeypatch.setattr(get_provider("x"), "paused", True)
    elif gate == "unsupported_platform":
        return make_connection(db, user, platform="pinterest", platform_user_id="9", platform_username="other")
    return x


#: Every account gate ``preflight`` has (``services/publish/preflight.account_issues``).
_GATES = ["network_paused", "connection_suspended", "unsupported_platform",
          "reauth_required", "reconnect_required"]


def test_the_table_covers_every_account_gate_preflight_has():
    import inspect
    import re

    from app.services.publish import preflight

    source = inspect.getsource(preflight.account_issues)
    named = set(re.findall(r'"connection_id",\s*"(\w+)"', source)) | {preflight.NETWORK_PAUSED}
    assert named == set(_GATES)


async def _schedule_answer(post_id: str, connection_id) -> dict:
    """What ``schedule_draft`` (no connection_id) answers for that account."""
    from app.mcp.tools_publish import schedule_draft

    at = (_now() + timedelta(minutes=30)).replace(microsecond=0).isoformat()
    body = await _refusal_or_body(schedule_draft(post_id=post_id, scheduled_at=at))
    for line in body.get("deliveries") or []:
        if line.get("connection_id") == connection_id:
            return line.get("error") or line
    return body


async def _refusal_or_body(call) -> dict:
    try:
        return await call
    except ToolError as raised:
        return json.loads(str(raised))


async def test_a_reconnected_account_is_then_scheduled_and_repeats(db, fake_redis, monkeypatch, solo):
    from app.mcp.tools_post_automation import set_repeat

    user, x, _grant = solo
    _gate(db, monkeypatch, user, x, "reconnect_required")
    post = make_post(db, user, social_connection_id=None, content="Launch day")
    db.commit()
    err = await _refusal(set_repeat(post_id=str(post.id), interval="1w"))
    assert (err["code"], [i["code"] for i in err["issues"]]) == ("preflight_failed", ["reconnect_required"])
    assert err["reconnect_url"] and err["connection_id"] == str(x.id)
    x.token_status = "valid"  # the user reconnects it
    db.commit()
    with pytest.raises(ToolError) as raised:
        await set_repeat(post_id=str(post.id), interval="1w")
    assert await _follow(db, str(post.id), _error(raised)) == "repeats"


async def test_rest_answers_an_account_gate_as_its_schedule_route_does(db, fake_redis, solo):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys

    user, x, _grant = solo
    x.token_status = "expired"
    post = make_post(db, user, social_connection_id=None, content="Launch day")
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        res = await client.put(f"/api/v1/drafts/{post.id}/repeat", json={"interval": "1d"}, headers=headers)
        again = await client.post(f"/api/v1/drafts/{post.id}/schedule", headers=headers, json={
            "scheduled_at": (_now() + timedelta(minutes=30)).isoformat()})
    body, scheduled = res.json(), again.json()
    assert (res.status_code, body["code"]) == (again.status_code, scheduled["code"]) == (422, "preflight_failed")
    assert body["reconnect_url"] == scheduled["reconnect_url"] and body["hint"] == scheduled["hint"]
    assert [i["code"] for i in body["issues"]] == ["reconnect_required"]
    assert f"PUT /api/v1/drafts/{post.id}/repeat again" in body["message"] and "set_repeat" not in body["message"]
