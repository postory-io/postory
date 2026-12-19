"""Polling a feed: fetch, parse, store the items it has not shown before.

* **First poll seeds.** Until a source's first successful poll
  (``last_success_at`` NULL) every item it shows is stored ``skipped``, so adding
  a blog never drafts its back catalogue; later polls store new items ``new``.
* **Dedupe** is the ``(source_id, guid_hash)`` unique key, inserted with
  ``ON CONFLICT DO NOTHING`` — a re-poll, a reordered feed or two polls racing
  store an item once.
* **Conditional GET**: the source keeps the ``ETag`` / ``Last-Modified`` its
  last 200 carried; a 304 is a success that stores nothing.
* **Back-off**: a failed poll moves ``next_poll_at`` out 2^n hours (at most a
  day); :data:`MAX_FAILURES` in a row pause the source (``paused_reason
  failing``) with one notification. A success clears the count.

No transaction stays open across the fetch: the source's fields are read into
locals and the session committed first.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.feed import FeedEntry, FeedSource
from app.services.feeds import notify
from app.services.feeds.fetch import FeedFetchError, fetch_feed
from app.services.feeds.parse import FeedParseError, ParsedFeed, parse_feed

logger = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(hours=1)
#: Failed polls in a row before the source pauses.
MAX_FAILURES = 5
MAX_BACKOFF = timedelta(hours=24)


@dataclass
class PollResult:
    #: ``ok`` | ``not_modified`` | ``failed``.
    status: str
    #: Items stored ``new`` (they will be drafted).
    new_entries: int = 0
    #: Items stored ``skipped`` by the first poll.
    seeded: int = 0
    error: Optional[str] = None
    paused: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def backoff(failures: int) -> timedelta:
    """How long after its ``failures``-th failure in a row a source is polled again."""
    return min(timedelta(hours=2 ** max(failures - 1, 0)), MAX_BACKOFF)


def store_entries(db: Session, source_id, parsed: ParsedFeed, *, seed: bool) -> int:
    """Insert the parsed items the source has not stored yet; how many were new.

    Does not commit."""
    if not parsed.entries:
        return 0
    rows = [
        {
            "source_id": source_id,
            "guid_hash": entry.guid_hash,
            "guid": entry.guid,
            "title": entry.title,
            "url": entry.url,
            "summary": entry.summary,
            "published_at": entry.published_at,
            "status": "skipped" if seed else "new",
            "error": "seeded" if seed else None,
        }
        for entry in parsed.entries
    ]
    stmt = (
        pg_insert(FeedEntry)
        .values(rows)
        .on_conflict_do_nothing(index_elements=[FeedEntry.source_id, FeedEntry.guid_hash])
        .returning(FeedEntry.id)
    )
    return len(db.execute(stmt).fetchall())


def record_failure(db: Session, source: FeedSource, code: str, now: datetime) -> bool:
    """Count a failed poll and back off; pause at :data:`MAX_FAILURES`. Commits.
    True when this failure paused the source."""
    source.failure_count = (source.failure_count or 0) + 1
    source.last_error = code
    source.last_polled_at = now
    source.next_poll_at = now + backoff(source.failure_count)
    paused = False
    if source.failure_count >= MAX_FAILURES and source.paused_reason is None:
        source.paused_reason = "failing"
        source.paused_at = now
        paused = True
    db.commit()
    if paused:
        notify.feed_paused_failing(db, source)
    return paused


def poll_source(db: Session, source: FeedSource, *, now: Optional[datetime] = None) -> PollResult:
    """Fetch and store one source's items (module docstring). Commits."""
    now = now or _now()
    source_id, url = source.id, source.url
    etag, last_modified = source.etag, source.last_modified
    seed = source.last_success_at is None
    db.commit()  # no transaction across the fetch

    try:
        fetched = fetch_feed(url, etag=None if seed else etag, last_modified=None if seed else last_modified)
        parsed = parse_feed(fetched.body, base_url=url) if fetched.modified else None
    except (FeedFetchError, FeedParseError) as exc:
        db.refresh(source)
        paused = record_failure(db, source, exc.code, now)
        logger.info("[FEEDS] poll failed source=%s code=%s failures=%s", source_id, exc.code, source.failure_count)
        return PollResult(status="failed", error=exc.code, paused=paused)

    db.refresh(source)
    stored = store_entries(db, source_id, parsed, seed=seed) if parsed is not None else 0
    if parsed is not None:
        source.title = source.title or parsed.title
        source.site_url = parsed.site_url or source.site_url
        source.etag = (fetched.etag or "")[:300] or None
        source.last_modified = (fetched.last_modified or "")[:100] or None
    source.failure_count = 0
    source.last_error = None
    source.last_polled_at = now
    source.last_success_at = now
    source.next_poll_at = now + POLL_INTERVAL
    db.commit()
    if parsed is None:
        return PollResult(status="not_modified")
    return PollResult(status="ok", new_entries=0 if seed else stored, seeded=stored if seed else 0)
