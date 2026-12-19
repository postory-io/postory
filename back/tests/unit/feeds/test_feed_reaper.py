"""Lost feed turns (11-16 QA): a worker killed mid-turn (an OOM, a restart) can take
the item's finish chain with it, and the item stayed ``drafting``, holding the
user's feed queue until a manual Check now. The beat's reaper finishes it — the
post saved when its turn wrote one, a turn still running past its bound failed —
and starts the source's next item. The Studio turn and the session read are patched."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.feed import FeedEntry
from app.models.post import Post
from app.services.feeds import drafts, studio
from app.services.task_redis import TASK_TTL
from tests.factories import make_connection, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.feeds.test_feed_ingest_drafts import _new_entry, _source, credits, turns  # noqa: F401

pytestmark = pytest.mark.db


def _drafting(db, source, guid, *, started: datetime, task_id: str | None = None) -> FeedEntry:
    entry = _new_entry(db, source, guid)
    entry.status, entry.session_id, entry.task_id, entry.updated_at = "drafting", f"s-{guid}", task_id, started
    db.commit()
    return entry


def _still_running(fake_redis, entry):
    """The turn's task id still holds its chat slot and reads as a live task."""
    fake_redis.set(f"task:session:{entry.session_id}", entry.task_id, ex=TASK_TTL)
    return patch("celery.result.AsyncResult", return_value=SimpleNamespace(status="STARTED"))


async def test_a_lost_chain_whose_turn_wrote_its_post_is_saved_and_the_queue_moves_on(db, fake_redis, credits, turns):
    now = datetime.now(timezone.utc)
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    lost = _drafting(db, source, "lost", started=now - drafts.REAP_AFTER - timedelta(seconds=30), task_id="t-done")
    # Dated from this test's clock: the helper's fixed NOW turns stale (STALE_AFTER) two days on.
    waiting = _new_entry(db, source, "next", published=now - timedelta(hours=1))
    assert (await drafts.draft_next(db, source.id, now=now)).status == "busy"  # the lost item holds the queue

    assert drafts.reapable_entry_ids(db, now, 10) == [lost.id]
    assert await drafts.reap_entry(db, lost.id, now=now) == "done"
    db.refresh(lost)
    post = db.query(Post).filter(Post.user_id == user.id, Post.created_via == "rss").one()
    assert lost.status == "drafted" and lost.post_id == post.id
    assert (await drafts.draft_next(db, source.id, now=now)).status == "started"
    db.refresh(waiting)
    assert waiting.status == "drafting"


async def test_a_turn_still_running_past_its_bound_fails_and_a_young_one_is_left(db, fake_redis, credits, turns):
    now = datetime.now(timezone.utc)
    user = make_user(db)
    source = _source(db, user, [make_connection(db, user)])
    young = _drafting(db, source, "young", started=now - timedelta(minutes=5), task_id="t-young")
    with _still_running(fake_redis, young):
        assert await drafts.reap_entry(db, young.id, now=now) == "running"
    db.refresh(young)
    assert young.status == "drafting"

    young.status = "failed"  # out of the way: one drafting item per user
    old = _drafting(db, source, "old", started=now - drafts.TURN_LOST_AFTER - timedelta(minutes=1), task_id="t-old")
    with _still_running(fake_redis, old):
        assert await drafts.reap_entry(db, old.id, now=now) == "failed"
    db.refresh(old)
    assert (old.status, old.error) == ("failed", "timeout")
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


def test_the_beat_task_reaps_and_starts_each_moved_source_once(db, fake_redis, credits, turns, monkeypatch):
    from app.tasks import feeds as tasks

    now = datetime.now(timezone.utc)
    user = make_user(db)
    account = make_connection(db, user)
    source = _source(db, user, [account])
    lost = _drafting(db, source, "lost", started=now - timedelta(minutes=20))
    fresh = _drafting(db, _source(db, user, [account], url="https://b.example.com/feed"), "fresh", started=now)

    started = []
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)
    monkeypatch.setattr(tasks.draft_feed, "delay", started.append)
    assert tasks.reap_lost_feed_drafts.run() == {"moved": 1}
    assert started == [str(source.id)]
    db.refresh(lost)
    db.refresh(fresh)
    assert lost.status == "drafted" and fresh.status == "drafting"  # a fresh turn is its chain's
