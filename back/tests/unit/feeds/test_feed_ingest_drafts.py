"""Polling and drafting: first-poll seeding, dedupe, conditional GET,
back-off and the failing pause, one Studio turn per item through the real save
path (the writer stubbed), queue placement, auto-publish off unless chosen,
the zero-credit pause with one notification, the per-hour cap and one turn at a
time per user. The fetch, the Studio turn and the session read are patched."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.feed import FeedEntry, FeedSource
from app.models.notification import Notification
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services import plan_limits
from app.services.feeds import drafts, ingest, studio
from app.services.feeds.fetch import FeedFetchError, FetchResult
from app.services.task_redis import TASK_TTL
from tests.factories import make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.turns import set_turn_state
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)


def rss(*items: tuple[str, str]) -> bytes:
    body = "".join(
        f"<item><title>{title}</title><link>https://blog.example.com/{slug}</link><guid>{slug}</guid>"
        f"<pubDate>Sat, 14 Nov 2026 11:00:00 GMT</pubDate><description>About {title}</description></item>"
        for slug, title in items
    )
    return f"<rss><channel><title>Blog</title><link>https://blog.example.com/</link>{body}</channel></rss>".encode()


class FakeFeed:
    """Stands in for ``fetch_feed``: answers ``body`` (or 304 / an error), records validators."""

    def __init__(self, monkeypatch, body: bytes):
        self.body, self.calls, self.error, self.not_modified = body, [], None, False
        monkeypatch.setattr(ingest, "fetch_feed", self)

    def __call__(self, url, *, etag=None, last_modified=None):
        self.calls.append({"etag": etag, "last_modified": last_modified})
        if self.error:
            raise FeedFetchError(self.error)
        if self.not_modified:
            return FetchResult(modified=False, etag=etag, last_modified=last_modified)
        return FetchResult(modified=True, body=self.body, etag='"v1"', last_modified="Sat, 14 Nov 2026 11:00:00 GMT")


@pytest.fixture()
def credits(monkeypatch):
    """``state.ok`` False = the user is out of credits."""
    state = SimpleNamespace(ok=True)

    def gate(db, user, now=None, *, cost=0.0):
        if not state.ok:
            raise plan_limits.LimitExceeded("credits_exhausted", "credits", 100, 100, "free")

    monkeypatch.setattr(plan_limits, "check_credit_limit", gate)
    return state


@pytest.fixture()
def turns(monkeypatch):
    """The Studio turn and its session: each started turn 'writes' one post."""
    started: list = []

    async def fake_start(db, user, source, entry, connection_id):
        started.append({"entry": entry.id, "connection_id": connection_id, "brief": studio.brief_for(source, entry)})
        return studio.TurnStarted(session_id=f"sess-{len(started)}", task_id=None)

    async def fake_posts(user_id, session_id):
        return [{"id": "p1", "post": f"Post written in {session_id}", "parts": None, "model": None,
                 "social_connection_id": None, "per_connection_settings": {}}]

    monkeypatch.setattr(studio, "start_turn", fake_start)
    monkeypatch.setattr(studio, "session_posts", fake_posts)
    return started


def _source(db, user, conns, **kw) -> FeedSource:
    source = FeedSource(user_id=user.id, url=kw.pop("url", "https://blog.example.com/feed"),
                        connection_ids=[str(c.id) for c in conns], **kw)
    db.add(source)
    db.commit()
    return source


def _entries(db, source):
    return {e.guid: e for e in db.query(FeedEntry).filter(FeedEntry.source_id == source.id).all()}


def _notes(db, user, type_):
    return db.query(Notification).filter(Notification.user_id == user.id, Notification.type == type_).all()


# --------------------------------------------------------------------------- #
# ingest
# --------------------------------------------------------------------------- #
def test_first_poll_seeds_the_back_catalogue_then_only_new_items_are_new(db, monkeypatch):
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    feed = FakeFeed(monkeypatch, rss(("a", "A"), ("b", "B")))

    first = ingest.poll_source(db, source, now=NOW)
    assert (first.status, first.seeded, first.new_entries) == ("ok", 2, 0)
    assert {e.status for e in _entries(db, source).values()} == {"skipped"}
    assert feed.calls[0] == {"etag": None, "last_modified": None}  # a seed fetch is unconditional

    feed.body = rss(("c", "C"), ("a", "A"), ("b", "B"))  # one new item on top, the rest again
    second = ingest.poll_source(db, source, now=NOW + timedelta(hours=1))
    assert (second.new_entries, second.seeded) == (1, 0)
    rows = _entries(db, source)
    assert len(rows) == 3 and rows["c"].status == "new" and rows["c"].summary == "About C"
    assert feed.calls[1] == {"etag": '"v1"', "last_modified": "Sat, 14 Nov 2026 11:00:00 GMT"}

    feed.not_modified = True
    third = ingest.poll_source(db, source, now=NOW + timedelta(hours=2))
    assert third.status == "not_modified" and len(_entries(db, source)) == 3
    db.refresh(source)
    assert source.next_poll_at == NOW + timedelta(hours=3) and source.failure_count == 0


def test_failures_back_off_then_pause_once_with_one_notification(db, monkeypatch):
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    feed = FakeFeed(monkeypatch, b"")
    feed.error = "timeout"
    gaps = []
    for n in range(1, ingest.MAX_FAILURES + 2):
        now = NOW + timedelta(days=n)
        result = ingest.poll_source(db, source, now=now)
        db.refresh(source)
        gaps.append(source.next_poll_at - now)
        assert result.paused is (n == ingest.MAX_FAILURES)
    assert gaps[:3] == [timedelta(hours=1), timedelta(hours=2), timedelta(hours=4)]
    assert source.paused_reason == "failing" and source.last_error == "timeout"
    (note,) = _notes(db, user, "feed_paused")
    assert note.data["reason"] == "failing" and note.data["i18n"]["key"] == "feed_paused"
    assert drafts.due_source_ids(db, NOW + timedelta(days=30), 10) == []


# --------------------------------------------------------------------------- #
# drafting
# --------------------------------------------------------------------------- #
def _buy_slot(db, user) -> None:
    from decimal import Decimal
    from uuid import uuid4


    grant_channels(db, user)
    db.commit()


def _new_entry(db, source, guid, *, published=None):
    entry = FeedEntry(source_id=source.id, guid_hash=guid.ljust(64, "0"), guid=guid, title=f"Title {guid}",
                      url=f"https://blog.example.com/{guid}", summary="Summary", status="new",
                      published_at=published or NOW - timedelta(hours=1))
    db.add(entry)
    db.commit()
    return entry


async def test_a_new_item_becomes_one_draft_through_the_studio_save_path(db, fake_redis, credits, turns):
    user = make_user(db)
    _buy_slot(db, user)  # Free's one slot + one: neither account is plan-suspended
    x, bsky = make_connection(db, user), make_connection(db, user, platform="bluesky")
    source = _source(db, user, [x, bsky], title="Blog")
    entry = _new_entry(db, source, "e1")

    step = await drafts.draft_next(db, source.id, now=NOW)
    assert step.status == "started" and step.finished
    brief = turns[0]["brief"]
    assert "Title e1" in brief and "https://blog.example.com/e1" in brief and "Summary" in brief
    assert turns[0]["connection_id"] == x.id

    assert await drafts.finish_entry(db, entry.id, now=NOW) == "done"
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "done"  # idempotent: still one draft
    db.refresh(entry)
    posts = db.query(Post).filter(Post.user_id == user.id, Post.created_via == "rss").all()
    assert len(posts) == 1 and entry.status == "drafted" and entry.post_id == posts[0].id
    post = posts[0]
    assert post.status == "draft" and post.content == "Post written in sess-1"
    assert post.social_connection_id == x.id
    assert (post.per_connection_settings or {}).get(str(bsky.id), {}).get("target") is True
    # Auto-publish is off by default: nothing is scheduled.
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 0
    (note,) = _notes(db, user, "feed_draft")
    assert note.data["cta"] == f"/calendar?view=list&focus={post.id}" and note.data["i18n"]["params"]["placed"] == "draft"


async def test_queue_mode_saves_the_draft_at_the_next_free_slot(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x], mode="queue")
    entry = _new_entry(db, source, "q1")
    slot = NOW + timedelta(hours=5)
    seen = {}

    def fake_next_slot(db_, connection, *, taken=(), now=None, after=None, horizon_days=60):
        seen["taken"] = list(taken)
        return slot

    monkeypatch.setattr("app.services.publish.queue.next_slot", fake_next_slot)
    await drafts.draft_next(db, source.id, now=NOW)
    await drafts.finish_entry(db, entry.id, now=NOW)
    db.refresh(entry)
    post = db.get(Post, entry.post_id)
    assert post.status == "draft" and post.event_date == slot
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 0
    assert _notes(db, user, "feed_draft")[0].data["i18n"]["params"]["placed"] == "slot"

    second = _new_entry(db, source, "q2")
    await drafts.draft_next(db, source.id, now=NOW)
    await drafts.finish_entry(db, second.id, now=NOW)
    assert seen["taken"] == [slot]  # the first feed draft's slot counts as taken


async def test_auto_publish_schedules_only_when_chosen_and_through_schedule_post(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x], mode="auto_publish")
    entry = _new_entry(db, source, "a1")
    calls = []
    at = NOW + timedelta(hours=3)

    monkeypatch.setattr("app.services.publish.queue.next_slot", lambda db_, c, **kw: calls.append(("slot", kw["after"])) or at)
    monkeypatch.setattr("app.services.schedule_token_check.verify_schedule_tokens", lambda db_, conns: None)

    def fake_schedule(db_, user_, post, entries, **kw):
        calls.append(("schedule", kw["mode"], kw["created_via"], [e.scheduled_at for e in entries]))
        return SimpleNamespace(created=[SimpleNamespace(social_connection_id=x.id, scheduled_at=at)])

    monkeypatch.setattr("app.services.publish.schedule.schedule_post", fake_schedule)
    await drafts.draft_next(db, source.id, now=NOW)
    await drafts.finish_entry(db, entry.id, now=NOW)
    assert calls[0] == ("slot", NOW + drafts.AUTO_PUBLISH_LEAD)
    assert calls[1] == ("schedule", "auto", "rss", [at])
    assert _notes(db, user, "feed_draft")[0].data["i18n"]["params"]["placed"] == "scheduled"


async def test_auto_publish_leaves_tiktok_to_its_creator_and_sends_the_others(db, fake_redis, credits, turns, monkeypatch):
    from tests.factories.credits import grant_channels

    user = make_user(db)
    tiktok, x = make_connection(db, user, platform="tiktok"), make_connection(db, user)
    grant_channels(db, user)
    source = _source(db, user, [tiktok, x], mode="auto_publish")
    entry = _new_entry(db, source, "t1")
    at, sent = NOW + timedelta(hours=3), []
    monkeypatch.setattr("app.services.publish.queue.next_slot", lambda db_, c, **kw: at)
    monkeypatch.setattr("app.services.schedule_token_check.verify_schedule_tokens", lambda db_, conns: None)

    def fake_schedule(db_, user_, post, entries, **kw):
        sent.extend(e.social_connection_id for e in entries)
        return SimpleNamespace(created=[SimpleNamespace(social_connection_id=x.id, scheduled_at=at)])

    monkeypatch.setattr("app.services.publish.schedule.schedule_post", fake_schedule)
    await drafts.draft_next(db, source.id, now=NOW)
    await drafts.finish_entry(db, entry.id, now=NOW)
    assert sent == [x.id]
    assert _notes(db, user, "feed_draft")[0].data["i18n"]["params"]["placed"] == "scheduled"


async def test_a_credit_shortfall_at_auto_schedule_keeps_the_draft_and_finishes(db, fake_redis, credits, turns, monkeypatch):
    """The turn spent the last credits, so schedule_post raises
    CreditShortfall (a LimitExceeded, not a 4xx): the draft stays, marked
    not_scheduled, and the item still notifies and finishes."""
    from app.services.plan_limits.shortfall import CreditShortfall

    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x], mode="auto_publish")
    entry = _new_entry(db, source, "c1")
    monkeypatch.setattr("app.services.publish.queue.next_slot", lambda db_, c, **kw: NOW + timedelta(hours=3))
    monkeypatch.setattr("app.services.schedule_token_check.verify_schedule_tokens", lambda db_, conns: None)

    def short(*_a, **_k):
        raise CreditShortfall(balance=0, cost=1, current=100, limit=100, plan="free")

    monkeypatch.setattr("app.services.publish.schedule.schedule_post", short)
    await drafts.draft_next(db, source.id, now=NOW)
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "done"
    db.refresh(entry)
    assert entry.status == "drafted" and entry.error == "not_scheduled"
    assert db.get(Post, entry.post_id).status == "draft"
    assert _notes(db, user, "feed_draft")[0].data["i18n"]["params"]["placed"] == "draft"


async def test_a_second_finish_of_one_item_makes_no_second_draft(db, fake_redis, credits, turns, monkeypatch):
    """The save commits (the row lock is gone) before the item is marked
    drafted. A finish that died there and is redelivered, or a second finish
    racing it, answers the first draft — one post, one schedule, one note."""
    import app.services.studio_drafts as studio_drafts

    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x])
    entry = _new_entry(db, source, "d1")
    real_save = studio_drafts.save_session_post
    calls = {"n": 0}

    def save_then_die(*a, **kw):
        calls["n"] += 1
        saved = real_save(*a, **kw)
        if calls["n"] == 1:
            raise RuntimeError("worker lost after the save committed")
        return saved

    monkeypatch.setattr(studio_drafts, "save_session_post", save_then_die)
    await drafts.draft_next(db, source.id, now=NOW)
    with pytest.raises(RuntimeError):
        await drafts.finish_entry(db, entry.id, now=NOW)
    db.rollback()
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "done"
    posts = db.query(Post).filter(Post.user_id == user.id, Post.created_via == "rss").all()
    db.refresh(entry)
    assert len(posts) == 1 and entry.status == "drafted" and entry.post_id == posts[0].id

    # A finish whose save lands after another finish already drafted the item
    # stops there: no second schedule or note.
    second = _new_entry(db, source, "d2")
    await drafts.draft_next(db, source.id, now=NOW + timedelta(minutes=1))

    def save_while_other_finishes(*a, **kw):
        saved = real_save(*a, **kw)
        db.query(FeedEntry).filter(FeedEntry.id == second.id).update({"status": "drafted", "post_id": saved.post.id})
        db.commit()
        return saved

    monkeypatch.setattr(studio_drafts, "save_session_post", save_while_other_finishes)
    notes_before = len(_notes(db, user, "feed_draft"))
    assert await drafts.finish_entry(db, second.id, now=NOW + timedelta(minutes=1)) == "done"
    assert len(_notes(db, user, "feed_draft")) == notes_before


async def test_zero_credits_pauses_every_feed_once_with_one_notification(db, fake_redis, credits, turns):
    user = make_user(db)
    x = make_connection(db, user)
    one = _source(db, user, [x])
    two = _source(db, user, [x], url="https://other.example.com/feed")
    e1, e2 = _new_entry(db, one, "c1"), _new_entry(db, two, "c2")
    credits.ok = False

    assert (await drafts.draft_next(db, one.id, now=NOW)).status == "credits"
    assert (await drafts.draft_next(db, two.id, now=NOW)).status == "paused"
    assert (await drafts.draft_next(db, one.id, now=NOW + timedelta(hours=1))).status == "paused"
    db.refresh(one), db.refresh(two), db.refresh(e1), db.refresh(e2)
    assert one.paused_reason == two.paused_reason == "credits"
    assert e1.status == e2.status == "new" and turns == []
    (note,) = _notes(db, user, "feed_paused")
    assert note.data["reason"] == "credits" and note.data["i18n"]["params"]["count"] == 2
    # Still polled while paused for credits, so items keep arriving.
    assert set(drafts.due_source_ids(db, NOW + timedelta(days=1), 10)) == {one.id, two.id}

    credits.ok = True  # bought credits: the next run resumes and drafts
    assert (await drafts.draft_next(db, one.id, now=NOW + timedelta(hours=2))).status == "started"
    db.refresh(two)
    assert two.paused_reason is None


async def test_one_turn_at_a_time_per_user_an_hourly_cap_and_stale_items_skipped(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x])
    stale = _new_entry(db, source, "old", published=NOW - drafts.STALE_AFTER - timedelta(hours=1))
    for n in range(drafts.MAX_DRAFTS_PER_HOUR + 1):
        _new_entry(db, source, f"n{n}")

    async def slow_start(db_, user_, source_, entry, cid):
        turns.append(entry.id)
        return studio.TurnStarted(session_id="s", task_id="t-running")

    monkeypatch.setattr(studio, "start_turn", slow_start)
    first = await drafts.draft_next(db, source.id, now=NOW)
    assert first.status == "started" and not first.finished
    db.refresh(stale)
    assert stale.status == "skipped" and stale.error == "stale"
    assert (await drafts.draft_next(db, source.id, now=NOW)).status == "busy"  # its turn still writes

    fake_redis.set("task:session:s", "t-running", ex=TASK_TTL)
    with patch("celery.result.AsyncResult", return_value=SimpleNamespace(status="STARTED")):
        assert await drafts.finish_entry(db, first.entry_id, now=NOW) == "running"
    fake_redis.delete("task:session:s")
    monkeypatch.setattr(studio, "start_turn", _instant_start(turns))
    assert await drafts.finish_entry(db, first.entry_id, now=NOW) == "done"
    for _ in range(drafts.MAX_DRAFTS_PER_HOUR - 1):
        step = await drafts.draft_next(db, source.id, now=NOW)
        assert step.status == "started"
        await drafts.finish_entry(db, step.entry_id, now=NOW)
    capped = await drafts.draft_next(db, source.id, now=NOW)
    assert capped.status == "capped"
    assert db.query(Post).filter(Post.created_via == "rss").count() == drafts.MAX_DRAFTS_PER_HOUR
    # The waiting item says why, and when the cap lets the next one start.
    started = sorted(e.updated_at for e in db.query(FeedEntry).filter(FeedEntry.status == "drafted"))
    wait = drafts.wait_state(db, source, user)
    assert wait.reason == "capped" and wait.until == started[0] + timedelta(hours=1) == capped.retry_at


async def test_wait_state_names_why_items_wait(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x])
    other = _source(db, user, [x], url="https://other.example.com/feed")
    _new_entry(db, source, "w1")
    _new_entry(db, other, "w2")
    assert drafts.wait_state(db, source, user) == drafts.WaitState()  # it may start now

    async def slow_start(db_, user_, source_, entry, cid):
        return studio.TurnStarted(session_id="s", task_id="t-running")

    monkeypatch.setattr(studio, "start_turn", slow_start)
    assert (await drafts.draft_next(db, other.id, now=NOW)).status == "started"
    assert drafts.wait_state(db, source, user).reason == "in_line"  # the other feed's item is being written

    credits.ok = False
    assert drafts.wait_state(db, source, user).reason == "credits"  # before the worker pauses it
    source.paused_reason = "credits"
    db.commit()
    assert drafts.wait_state(db, source).reason == "credits"
    source.paused_reason = "failing"
    db.commit()
    assert drafts.wait_state(db, source).reason == "failing"
    source.is_active = False
    db.commit()
    assert drafts.wait_state(db, source).reason == "off"


def test_a_capped_source_is_tried_again_when_the_cap_frees(monkeypatch):
    from app.tasks import feeds as tasks

    retry_at = datetime.now(timezone.utc) + timedelta(minutes=20)

    async def capped(db_, source_id):
        return drafts.DraftStep("capped", retry_at=retry_at)

    queued = []
    monkeypatch.setattr(drafts, "draft_next", capped)
    monkeypatch.setattr(tasks, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(tasks.draft_feed, "apply_async", lambda args, countdown: queued.append((args, countdown)))
    assert tasks.draft_feed.run("src-1")["status"] == "capped"
    ((args, countdown),) = queued
    assert args == ["src-1"] and 20 * 60 - 5 <= countdown <= 20 * 60 + tasks.CAP_RETRY_SLACK_S


def _instant_start(log):
    async def start(db_, user_, source_, entry, cid):
        log.append(entry.id)
        return studio.TurnStarted(session_id=f"s-{entry.id}", task_id=None)

    return start


async def test_a_turn_whose_worker_was_killed_finishes_its_item_at_the_next_read(db, fake_redis, credits, turns, monkeypatch):
    """11-16 QA: Crawl4AI OOM-killed the turn's worker 9 s in; Celery recorded FAILURE
    but the task id stayed on the session, so every finish read "running" for ~13 min.
    The finish now reads the turn's status as the chat window does: the dead task is
    reclaimed and the item moves on at once, never redelivering the turn."""
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    entry = _new_entry(db, source, "killed")

    async def started(db_, user_, source_, entry_, cid):
        return studio.TurnStarted(session_id="s-killed", task_id="t-killed")

    async def no_posts(user_id, session_id):
        return []

    monkeypatch.setattr(studio, "start_turn", started)
    monkeypatch.setattr(studio, "session_posts", no_posts)
    await drafts.draft_next(db, source.id, now=NOW)
    fake_redis.set("task:session:s-killed", "t-killed", ex=TASK_TTL)
    # The killed worker's turn record (turn records, no Celery AsyncResult).
    set_turn_state(fake_redis, "t-killed", "failed", "Worker exited prematurely: signal 9 (SIGKILL)")
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "failed"
    assert fake_redis.get("task:session:s-killed") is None  # the chat slot is free again
    db.refresh(entry)
    assert entry.status == "failed" and entry.error == "no_post"


async def test_a_turn_that_wrote_no_post_fails_the_item_and_saves_nothing(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    entry = _new_entry(db, source, "np")

    async def no_posts(user_id, session_id):
        return []

    monkeypatch.setattr(studio, "session_posts", no_posts)
    await drafts.draft_next(db, source.id, now=NOW)
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "failed"
    db.refresh(entry)
    assert entry.status == "failed" and entry.error == "no_post"
    assert db.query(Post).filter(Post.created_via == "rss").count() == 0


async def test_start_turn_runs_the_chat_turn_with_the_brief(db, credits, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x], title="Blog")
    entry = _new_entry(db, source, "real")
    seen = {}

    async def fake_create(db_, user_, data, extra_state=None, elements=True):
        seen["create"] = data
        seen["elements"] = [elements]
        seen["extra_state"] = extra_state
        return "sess-real"

    async def fake_get_session(user_id, session_id, with_events=True):
        return SimpleNamespace(state={})

    async def fake_dispatch(db_, user_, session_id, session, data, elements=True):
        seen["dispatch"] = (session_id, data.message)
        seen["elements"].append(elements)
        return "task-1"

    monkeypatch.setattr("app.services.sessions.create.create_chat_session", fake_create)
    monkeypatch.setattr("app.services.adk_session.get_session", fake_get_session)
    monkeypatch.setattr("app.services.sessions.chat.dispatch_turn", fake_dispatch)
    from app.config import settings

    monkeypatch.setattr(settings, "feeds_stub_studio_turn", False)
    started = await studio.start_turn(db, user, source, entry, x.id)
    assert started == studio.TurnStarted("sess-real", "task-1")
    assert seen["create"].studio_source == "link" and seen["create"].social_connection_id == x.id
    # The item's own words go into the session: its turn writes from them when the
    # article cannot be opened (state_helpers.feed_item_source).
    item = seen["extra_state"]["_feed_item"]
    assert item["url"] == "https://blog.example.com/real" and item["title"] == entry.title
    assert item["url"] in seen["dispatch"][1]  # the link the turn finds in its brief
    assert seen["dispatch"][0] == "sess-real" and "https://blog.example.com/real" in seen["dispatch"][1]
    assert seen["elements"] == [False, False]  # the item's `$` words are never the user's elements
    db.refresh(entry)
    assert entry.session_id == "sess-real"

    credits.ok = False  # refused before any session is written
    seen.clear()
    with pytest.raises(plan_limits.LimitExceeded):
        await studio.start_turn(db, user, source, _new_entry(db, source, "real2"), x.id)
    assert "create" not in seen


async def test_a_preview_network_account_of_a_plain_user_fails_its_item_quietly(
    db, fake_redis, credits, turns, caplog, meta_preview
):
    """(Instagram put back in preview): a feed bound to an Instagram account (a preview network)
    of a user who is no admin or app reviewer fails its item
    ``network_not_available`` — no turn, no ``start_failed``, no error log, no
    credits pause. The same feed of an app reviewer drafts as before."""
    user = make_user(db)
    insta = make_connection(db, user, platform="instagram")
    source = _source(db, user, [insta])
    entry = _new_entry(db, source, "n1")

    with caplog.at_level("ERROR"):
        step = await drafts.draft_next(db, source.id, now=NOW)
    db.refresh(entry), db.refresh(source)
    assert step.status == "failed" and entry.status == "failed" and entry.error == "network_not_available"
    assert turns == [] and source.paused_reason is None
    assert not [r for r in caplog.records if r.levelname == "ERROR"]

    user.is_app_reviewer = True
    db.commit()
    second = _new_entry(db, source, "n2")
    assert (await drafts.draft_next(db, source.id, now=NOW)).status == "started"
    assert turns[0]["connection_id"] == insta.id
    assert await drafts.finish_entry(db, second.id, now=NOW) == "done"
    (post,) = db.query(Post).filter(Post.user_id == user.id, Post.created_via == "rss").all()
    assert post.social_connection_id == insta.id


async def test_a_feed_drafts_only_for_its_accounts_on_networks_the_user_may_use(db, fake_redis, credits, turns, meta_preview):
    """Instagram put back in preview (public since 2026-12-11)."""
    user = make_user(db)
    _buy_slot(db, user)
    insta = make_connection(db, user, platform="instagram", created_at=NOW - timedelta(days=2))
    threads = make_connection(db, user, platform="threads", created_at=NOW - timedelta(days=1))
    source = _source(db, user, [insta, threads])
    entry = _new_entry(db, source, "n3")
    assert drafts.active_connection_ids(db, user, [insta.id, threads.id]) == [threads.id]
    assert (await drafts.draft_next(db, source.id, now=NOW)).status == "started"
    assert turns[0]["connection_id"] == threads.id
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "done"
    (post,) = db.query(Post).filter(Post.user_id == user.id, Post.created_via == "rss").all()
    assert post.social_connection_id == threads.id and str(insta.id) not in (post.per_connection_settings or {})


async def test_an_account_suspended_while_the_turn_ran_saves_no_draft(db, fake_redis, credits, turns, monkeypatch):
    user = make_user(db)
    x = make_connection(db, user)
    source = _source(db, user, [x])
    entry = _new_entry(db, source, "s3")
    assert (await drafts.draft_next(db, source.id, now=NOW)).status == "started"

    monkeypatch.setattr(plan_limits, "suspended_connection_ids", lambda db_, user_: {x.id})
    assert await drafts.finish_entry(db, entry.id, now=NOW) == "failed"
    db.refresh(entry)
    assert entry.status == "failed" and entry.error == "account_suspended"
    assert db.query(Post).filter(Post.created_via == "rss").count() == 0
