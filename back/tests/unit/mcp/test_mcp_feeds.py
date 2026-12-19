"""RSS feeds on MCP and ``/api/v1``: the web's
Settings → Feeds through its own service (``mcp/feed_ops.py`` over
``services/feeds/sources.py``).

* the flow: preview → create → list / get (items with what became of each, never
  a summary) → update → check (drafting enqueued) → delete; refusals in our
  codes (``feed_unreadable`` with ``reason``, ``feed_exists`` with the feed's id,
  another user's feed ``not_found``);
* publishing needs ``postory:publish``: an auto-publish feed is the grant's,
  its draft's delivery is bound to the grant, the grant's revoke turns the feed
  off (still the grant's) and cancels it; an item finishing after the grant's
  revoke or publish-scope removal (the real paths, also landing mid-finish) is a
  plain ``app_disconnected`` draft, never the user's own delivery; a feed off by
  then is a plain draft; the user's own web change takes the feed over;
* the web's hourly bounds hold (p/h);
* ``/api/v1/feeds`` runs the same operations with the same statuses.
The fetch is patched; no network, no model.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.feed import FeedEntry, FeedSource
from app.models.mcp_oauth import McpOAuthGrant
from app.models.scheduled_post import ScheduledPost
from app.services.feeds import drafts, ingest, sources, studio
from app.services.feeds.fetch import FeedFetchError, FetchResult
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

URL = "https://blog.example.com/feed"


def rss(*slugs: str) -> bytes:
    items = "".join(
        f"<item><title>T {s}</title><link>https://blog.example.com/{s}</link><guid>{s}</guid>"
        f"<description>Summary of {s}</description></item>"
        for s in slugs
    )
    return f"<rss><channel><title>Blog</title><link>https://blog.example.com/</link>{items}</channel></rss>".encode()


@pytest.fixture()
def feed(monkeypatch):
    state = {"body": rss("a", "b", "c"), "error": None, "enqueued": [], "polls": []}

    def fake(url, *, etag=None, last_modified=None):
        if state["error"]:
            raise FeedFetchError(state["error"])
        return FetchResult(modified=True, body=state["body"])

    monkeypatch.setattr(sources, "fetch_feed", fake)
    monkeypatch.setattr(ingest, "fetch_feed", fake)
    monkeypatch.setattr("app.tasks.feeds.draft_feed.delay", lambda feed_id: state["enqueued"].append(feed_id))
    monkeypatch.setattr("app.tasks.feeds.poll_feed.delay", lambda feed_id: state["polls"].append(feed_id))
    return state


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _source(db, feed_id) -> FeedSource:
    db.expire_all()
    return db.get(FeedSource, feed_id)


# --------------------------------------------------------------------------- #
# the flow and its refusals
# --------------------------------------------------------------------------- #
async def test_refusals_are_codes(db, fake_redis, feed, monkeypatch, solo):
    from app.mcp.tools_feeds import create_feed, get_feed, preview_feed, update_feed
    from tests.factories import make_user, make_x_connection

    user, x, _grant = solo
    feed["body"] = b"<html>no feed</html>"
    for call in (preview_feed(url=URL), create_feed(url=URL, connection_ids=[str(x.id)])):
        with pytest.raises(ToolError) as raised:
            await call
        assert (_error(raised)["code"], _error(raised)["reason"]) == ("feed_unreadable", "not_a_feed")
    feed["error"] = "timeout"  # the feed's site timed out, not our call
    with pytest.raises(ToolError) as raised:
        await preview_feed(url=URL)
    assert (_error(raised)["code"], _error(raised)["reason"]) == ("feed_unreadable", "timeout")
    feed["error"], feed["body"] = None, rss("a")

    feed_id = (await create_feed(url=URL, connection_ids=[str(x.id)]))["feed"]["id"]
    with pytest.raises(ToolError) as raised:
        await create_feed(url=URL, connection_ids=[str(x.id)])  # a retried create resolves to the feed
    assert (_error(raised)["code"], _error(raised)["feed_id"]) == ("feed_exists", feed_id)
    with pytest.raises(ToolError) as raised:
        await update_feed(feed_id=feed_id)
    assert _error(raised)["code"] == "invalid_argument"

    other = make_user(db)
    theirs = make_x_connection(db, other, platform_user_id="2", platform_username="other")
    with pytest.raises(ToolError) as raised:
        await create_feed(url="https://other.example.com/feed", connection_ids=[str(theirs.id)])
    assert (_error(raised)["code"], _error(raised)["max"]) == ("invalid_argument", sources.MAX_ACCOUNTS)

    as_caller(monkeypatch, db, other)
    with pytest.raises(ToolError) as raised:
        await get_feed(feed_id=feed_id)
    assert _error(raised)["code"] == "not_found"


async def test_the_feed_cap_says_its_number(db, fake_redis, feed, solo):
    from app.mcp.tools_feeds import create_feed

    user, x, _grant = solo
    for n in range(sources.MAX_SOURCES):
        db.add(FeedSource(user_id=user.id, url=f"https://blog{n}.example.com/feed", connection_ids=[str(x.id)]))
    db.commit()
    with pytest.raises(ToolError) as raised:
        await create_feed(url=URL, connection_ids=[str(x.id)])
    assert (_error(raised)["code"], _error(raised)["max"]) == ("feed_limit", sources.MAX_SOURCES)


async def test_preview_is_bounded_as_the_web(db, fake_redis, feed, solo):
    from app.mcp import feed_ops
    from app.mcp.tools_feeds import preview_feed

    for _ in range(feed_ops.PREVIEW_PER_HOUR):
        await preview_feed(url=URL)
    with pytest.raises(ToolError) as raised:
        await preview_feed(url=URL)
    assert _error(raised)["code"] == "rate_limited"


# --------------------------------------------------------------------------- #
# publishing: the publish scope and the grant's feed
# --------------------------------------------------------------------------- #
async def test_arming_auto_publish_needs_the_publish_scope(db, fake_redis, feed, monkeypatch, solo):
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.mcp.tools_feeds import check_feed, create_feed, delete_feed, update_feed

    user, x, _grant = solo
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])
    with pytest.raises(ToolError) as raised:
        await create_feed(url=URL, connection_ids=[str(x.id)], mode="auto_publish")
    assert _error(raised)["code"] == "scope_required"
    assert db.query(FeedSource).count() == 0

    feed_id = (await create_feed(url=URL, connection_ids=[str(x.id)]))["feed"]["id"]
    with pytest.raises(ToolError) as raised:
        await update_feed(feed_id=feed_id, mode="auto_publish")
    assert _error(raised)["code"] == "scope_required"

    source = _source(db, feed_id)
    source.mode = "auto_publish"  # set by the user in the web app
    db.commit()
    for call in (check_feed(feed_id=feed_id), update_feed(feed_id=feed_id, is_active=True)):
        with pytest.raises(ToolError) as raised:
            await call
        assert _error(raised)["code"] == "scope_required"
    # Off, back to drafts, renamed, removed: drafts alone.
    await update_feed(feed_id=feed_id, is_active=False, title="Quiet")
    assert (await update_feed(feed_id=feed_id, mode="draft"))["feed"]["mode"] == "draft"
    assert (await delete_feed(feed_id=feed_id))["deleted"] is True


async def test_a_grants_feed_is_turned_off_by_its_revoke_and_the_users_change_takes_it_over(db, fake_redis, feed, solo):
    from app.mcp.tools_feeds import create_feed, update_feed
    from app.services.publish.mcp_cancel import cancel_grant_deliveries

    user, x, grant_id = solo
    feed_id = (await create_feed(url=URL, connection_ids=[str(x.id)], mode="auto_publish"))["feed"]["id"]
    assert _source(db, feed_id).mcp_grant_id == grant_id
    await update_feed(feed_id=feed_id, title="Renamed")  # a rename keeps whose it is
    assert _source(db, feed_id).mcp_grant_id == grant_id

    sources.update_source(db, user.id, feed_id, {"is_active": True})  # the web app's turn-on
    assert _source(db, feed_id).mcp_grant_id is None
    cancel_grant_deliveries(db, user, grant_id, reason="user")
    assert _source(db, feed_id).is_active is True  # the user's own feed survives the revoke

    await update_feed(feed_id=feed_id, connection_ids=[str(x.id)])  # the app arms it again
    assert _source(db, feed_id).mcp_grant_id == grant_id
    cancel_grant_deliveries(db, user, grant_id, reason="user")
    db.commit()
    stopped = _source(db, feed_id)  # off, and still the grant's: its late item meets the stopped grant
    assert (stopped.is_active, stopped.mcp_grant_id, stopped.mode) == (False, grant_id, "auto_publish")

    await update_feed(feed_id=feed_id, mode="queue")  # a queue feed is the user's setting
    assert _source(db, feed_id).mcp_grant_id is None


async def test_a_revoked_grant_arms_nothing(db, fake_redis, feed, solo):
    from app.mcp.tools_feeds import create_feed

    user, x, grant_id = solo
    db.get(McpOAuthGrant, grant_id).revoked_at = datetime.now(timezone.utc)  # past the verified call
    db.commit()
    with pytest.raises(ToolError) as raised:
        await create_feed(url=URL, connection_ids=[str(x.id)], mode="auto_publish")
    assert _error(raised)["code"] in ("app_disconnected", "unauthorized", "grant_revoked")
    assert db.query(FeedSource).count() == 0


@pytest.fixture()
def turns(monkeypatch):
    """The Studio turn: each started turn 'writes' one post; no model."""
    started: list = []

    async def fake_start(db, user, source, entry, connection_id):
        started.append(entry.id)
        return studio.TurnStarted(session_id=f"sess-{len(started)}", task_id=None)

    async def fake_posts(user_id, session_id):
        return [{"id": "p1", "post": f"Post written in {session_id}", "parts": None, "model": None,
                 "social_connection_id": None, "per_connection_settings": {}}]

    monkeypatch.setattr(studio, "start_turn", fake_start)
    monkeypatch.setattr(studio, "session_posts", fake_posts)
    return started


def _grant_feed_entry(db, user, x, grant_id, *more):
    source = FeedSource(user_id=user.id, url=URL, connection_ids=[str(c.id) for c in (x, *more)],
                        mode="auto_publish", mcp_grant_id=grant_id)
    db.add(source)
    db.commit()
    entry = FeedEntry(source_id=source.id, guid_hash="g1".ljust(64, "0"), guid="g1", title="Title",
                      url="https://blog.example.com/g1", summary="Summary", status="new",
                      published_at=datetime.now(timezone.utc) - timedelta(hours=1))
    db.add(entry)
    db.commit()
    return source, entry


async def test_a_grants_feed_draft_queues_a_delivery_bound_to_the_grant_and_the_revoke_cancels_it(
    db, fake_redis, turns, monkeypatch, solo,
):
    from app.services.publish.mcp_authorization import mcp_delivery_denial
    from app.services.publish.mcp_cancel import cancel_grant_deliveries

    user, x, grant_id = solo
    at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)
    monkeypatch.setattr("app.services.publish.queue.next_slot", lambda db_, c, **kw: at)

    async def no_probe(db_, connections):  # the network probe only: its private loop runs for real
        return None

    # The token check's own loop (`run_coroutine_blocking`) refuses to start inside
    # the finisher's: the schedule must run off the loop, as a sync route does.
    monkeypatch.setattr("app.services.schedule_token_check._verify_live", no_probe)
    source, entry = _grant_feed_entry(db, user, x, grant_id)

    await drafts.draft_next(db, source.id)
    await drafts.finish_entry(db, entry.id)
    db.expire_all()
    done = db.get(FeedEntry, entry.id)
    assert done.status == "drafted" and done.error is None
    row = db.query(ScheduledPost).filter(ScheduledPost.post_id == done.post_id).one()
    assert (row.mcp_grant_id, row.mode, row.status, row.scheduled_at) == (grant_id, "auto", "pending", at)
    assert mcp_delivery_denial(db, row) is None  # the publisher's check passes while the grant is healthy

    cancelled = cancel_grant_deliveries(db, user, grant_id, reason="user")
    db.commit()
    assert row.id in cancelled.scheduled_ids
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    assert _source(db, source.id).is_active is False


def _stop(db, user, grant_id, how: str) -> None:
    """The grant's real stop paths: the user's disconnect (``revoke_row``, which a
    key revoke and a reconnect take too) or unticking Publish & schedule."""
    from app.services import mcp_grants
    from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_READ

    if how == "revoke":
        mcp_grants.revoke_grant(db, user, grant_id)
    else:
        mcp_grants.update_grant_scopes(db, user, grant_id, [SCOPE_READ, SCOPE_DRAFTS])


@pytest.fixture()
def slot(monkeypatch):
    """A free slot three hours ahead and no live token probe."""
    at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)
    monkeypatch.setattr("app.services.publish.queue.next_slot", lambda db_, c, **kw: at)
    monkeypatch.setattr("app.services.schedule_token_check.verify_schedule_tokens", lambda db_, conns: None)
    return at


def _finished(db, entry_id):
    db.expire_all()
    done = db.get(FeedEntry, entry_id)
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == done.post_id).all() if done.post_id else []
    return done, rows


@pytest.mark.parametrize("how", ["revoke", "scope"])
async def test_an_item_finishing_after_the_grants_stop_is_a_plain_draft(db, fake_redis, turns, slot, how, solo):
    user, x, grant_id = solo
    source, entry = _grant_feed_entry(db, user, x, grant_id)
    await drafts.draft_next(db, source.id)
    _stop(db, user, grant_id, how)  # while the turn runs
    stopped = _source(db, source.id)
    assert (stopped.is_active, stopped.mcp_grant_id) == (False, grant_id)

    await drafts.finish_entry(db, entry.id)
    done, rows = _finished(db, entry.id)
    assert (done.status, done.error) == ("drafted", drafts.APP_DISCONNECTED) and done.post_id is not None
    assert rows == []


@pytest.mark.parametrize("how", ["revoke", "scope"])
async def test_a_stop_landing_between_the_owner_read_and_the_queueing_queues_nothing(
    db, fake_redis, turns, monkeypatch, how, solo,
):
    """The finisher has read the feed on and the grant's (the early check), then
    the stop commits while it picks the slot: the locked read before the insert
    meets it."""
    user, x, grant_id = solo
    source, entry = _grant_feed_entry(db, user, x, grant_id)
    at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)

    def slot_then_stop(db_, connection, **kw):
        _stop(db_, user, grant_id, how)
        return at

    monkeypatch.setattr("app.services.publish.queue.next_slot", slot_then_stop)
    monkeypatch.setattr("app.services.schedule_token_check.verify_schedule_tokens", lambda db_, conns: None)
    await drafts.draft_next(db, source.id)

    await drafts.finish_entry(db, entry.id)
    done, rows = _finished(db, entry.id)
    assert (done.status, done.error) == ("drafted", drafts.APP_DISCONNECTED)
    assert rows == []


@pytest.mark.parametrize("owner", ["grant", "user"])
async def test_a_feed_turned_off_while_its_item_drafts_leaves_a_plain_draft(
    db, fake_redis, turns, slot, owner, solo,
):
    user, x, grant_id = solo
    source, entry = _grant_feed_entry(db, user, x, grant_id if owner == "grant" else None)
    await drafts.draft_next(db, source.id)
    sources.update_source(db, user.id, source.id, {"is_active": False})  # the user's switch, mid-turn

    await drafts.finish_entry(db, entry.id)
    done, rows = _finished(db, entry.id)
    assert (done.status, done.error) == ("drafted", None) and done.post_id is not None
    assert rows == []


async def test_the_user_turning_a_stopped_grants_feed_back_on_makes_its_items_theirs(
    db, fake_redis, turns, slot, solo,
):
    user, x, grant_id = solo
    source, entry = _grant_feed_entry(db, user, x, grant_id)
    await drafts.draft_next(db, source.id)
    _stop(db, user, grant_id, "revoke")
    sources.update_source(db, user.id, source.id, {"is_active": True})  # the web app's turn-on
    assert _source(db, source.id).mcp_grant_id is None

    await drafts.finish_entry(db, entry.id)
    done, rows = _finished(db, entry.id)
    assert (done.status, done.error) == ("drafted", None)
    assert [(r.mcp_grant_id, r.mode, r.status, r.scheduled_at) for r in rows] == [(None, "auto", "pending", slot)]


def _land(db, user, grant_id, source_id, event: str) -> None:
    """What lands between two of the finisher's commits: the user's switch, the
    grant's stop (the real revoke path) or the feed's removal."""
    if event == "off":
        sources.update_source(db, user.id, source_id, {"is_active": False})
    elif event == "stop":
        _stop(db, user, grant_id, "revoke")
    else:
        sources.delete_source(db, user.id, source_id)


def _after(monkeypatch, point: str, action) -> None:
    """Run ``action`` once, right after the finisher's commit at ``point``: the
    draft's save, the item's ``drafted`` mark, or the Nth ``schedule_post``
    (each is one commit)."""
    from app.services import studio_drafts
    from app.services.publish import schedule as schedule_mod

    def once(real, nth=1):
        calls = []

        def wrapped(*args, **kwargs):
            result = real(*args, **kwargs)
            calls.append(1)
            if len(calls) == nth:
                action()
            return result
        return wrapped

    if point == "save":
        monkeypatch.setattr(studio_drafts, "save_session_post", once(studio_drafts.save_session_post))
    elif point == "drafted":
        real_mode = drafts._feed_mode

        def mode_after(db_, source_id):
            action()
            return real_mode(db_, source_id)
        monkeypatch.setattr(drafts, "_feed_mode", mode_after)
    else:
        monkeypatch.setattr(schedule_mod, "schedule_post", once(schedule_mod.schedule_post, int(point[-1])))


def _outcome(owner: str, point: str, event: str):
    """(rows left, the item's error) — None for the error when the item went with its feed."""
    error = None if event == "delete" else ("" if event == "off" else drafts.APP_DISCONNECTED)
    if owner == "user":
        if event == "stop" or point == "insert1":  # not the grant's / after its one insert
            return "pending", None if event == "delete" else ""
        return "none", error
    if point == "insert2":  # after the last insert: queued; a stop cancels its grant's rows
        return ("cancelled" if event == "stop" else "pending"), None if event == "delete" else ""
    return "none", error


@pytest.mark.parametrize("event", ["off", "stop", "delete"])
@pytest.mark.parametrize("point", ["save", "drafted", "insert1", "insert2"])
@pytest.mark.parametrize("owner", ["grant", "user"])
async def test_a_turn_off_stop_or_delete_after_any_commit_leaves_no_delivery_it_forbids(
    db, fake_redis, turns, slot, monkeypatch, owner, point, event, solo,
):
    """X + LinkedIn: a grant's feed is one ``schedule_post`` commit per account, the
    user's one for both. Whatever lands after any commit, the next insert sees
    it (the guard is inside each insert's transaction) and the rows an earlier
    one made are taken back; the finisher never crashes on a removed feed."""
    from app.models.post import Post
    from tests.factories.connections import make_linkedin_connection

    if owner == "user" and point == "insert2":
        pytest.skip("the user's rows are one insert")
    user, x, grant_id = solo
    li = make_linkedin_connection(db, user)
    db.commit()
    monkeypatch.setattr("app.config.settings.plan_enforcement_enabled", False)  # two accounts usable
    source, entry = _grant_feed_entry(db, user, x, grant_id if owner == "grant" else None, li)
    source_id, entry_id = source.id, entry.id
    await drafts.draft_next(db, source_id)
    _after(monkeypatch, point, lambda: _land(db, user, grant_id, source_id, event))

    assert await drafts.finish_entry(db, entry_id) == "done"
    db.expire_all()
    post = db.query(Post).filter(Post.idempotency_key == entry_id).one()  # the draft always stays
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).all()
    want_rows, want_error = _outcome(owner, point, event)
    if want_rows == "none":
        assert rows == [] and post.status == "draft"
    else:
        assert sorted(str(r.social_connection_id) for r in rows) == sorted([str(x.id), str(li.id)])
        assert {r.status for r in rows} == {want_rows}
        assert {r.mcp_grant_id for r in rows} == {grant_id if owner == "grant" else None}
    done = db.get(FeedEntry, entry_id)
    if event == "delete":
        assert done is None
    else:
        assert (done.status, done.error or "") == ("drafted", want_error)


# --------------------------------------------------------------------------- #
# /api/v1/feeds
# --------------------------------------------------------------------------- #
async def test_rest_routes_run_the_same_operations(db, fake_redis, feed, solo):
    import httpx

    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.services import api_keys
    from tests.factories import make_user

    user, x, _grant = solo
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_READ, SCOPE_DRAFTS])
    other = make_user(db)
    _row, theirs = api_keys.create_key(db, other, name="other", scopes=[SCOPE_READ, SCOPE_DRAFTS])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        preview = await client.post("/api/v1/feeds/preview", json={"url": URL}, headers=headers)
        assert preview.status_code == 200, preview.text
        created = await client.post("/api/v1/feeds", json={"url": URL, "connection_ids": [str(x.id)]},
                                    headers=headers)
        assert created.status_code == 201, created.text
        feed_id = created.json()["feed"]["id"]
        dup = await client.post("/api/v1/feeds", json={"url": URL, "connection_ids": [str(x.id)]}, headers=headers)
        assert (dup.status_code, dup.json()["code"], dup.json()["feed_id"]) == (409, "feed_exists", feed_id)
        armed = await client.post("/api/v1/feeds", headers=headers, json={
            "url": "https://news.example.com/feed", "connection_ids": [str(x.id)], "mode": "auto_publish"})
        assert (armed.status_code, armed.json()["code"]) == (403, "scope_required")

        feed["body"] = b"<html>no feed</html>"
        bad = await client.post("/api/v1/feeds/preview", json={"url": URL}, headers=headers)
        assert (bad.status_code, bad.json()["code"], bad.json()["reason"]) == (422, "feed_unreadable", "not_a_feed")
        feed["body"] = rss("n", "a", "b", "c")

        assert (await client.get("/api/v1/feeds", headers=headers)).json()["feeds"][0]["id"] == feed_id
        checked = await client.post(f"/api/v1/feeds/{feed_id}/check", headers=headers)
        assert checked.status_code == 200 and checked.json()["poll"]["new_items"] == 1
        got = await client.get(f"/api/v1/feeds/{feed_id}", headers=headers)
        assert got.status_code == 200 and "summary" not in got.json()["items"][0]
        changed = await client.patch(f"/api/v1/feeds/{feed_id}", json={"mode": "queue"}, headers=headers)
        assert changed.json()["feed"]["mode"] == "queue"
        foreign = await client.get(f"/api/v1/feeds/{feed_id}", headers={"Authorization": f"Bearer {theirs}"})
        assert (foreign.status_code, foreign.json()["code"]) == (404, "not_found")
        gone = await client.delete(f"/api/v1/feeds/{feed_id}", headers=headers)
        assert gone.status_code == 200 and gone.json()["deleted"] is True
