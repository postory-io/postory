"""The ``received_replies`` stream: replies OTHER people left on the user's posts.

A stream of the ordinary account-data run, walked LAST by
``execute._execute`` so it can reuse the timeline pages the posts and replies
streams already fetched in the same run. It lands through the run's one
``finalize_run`` like every other stream; this module only walks.

**import (last N)** — the user's posts newest first, ``reply_count > 0``: the
first posts timeline page (the posts stream's items when it ran, else one page
fetched here), then older posts from ``x_imported_posts``. A conversation walk
(newest first) per post, from the head, until N received replies have been LOOKED AT
— the same "items looked at" contract as the other imports — or
:func:`import_walk_cap` posts are walked. A post whose thread is already covered
(``walked >= observed``) makes no call: its STORED direct replies count as
looked at and it takes no walk slot, so a repeat import of
the same N costs the timeline page and bills the floor.

**update (new only)** — "count-delta, then targeted conversation walks" (live probe
2026-09-14). A typical update costs ``2 + K`` calls, plus one search once an
earlier run covered this stream; a quiet account costs 3 — or 0-1 when the
posts/replies streams ran alongside and lent their first pages:

1. **count** — ONE posts and ONE replies timeline page (reused when
   those streams ran). Items inside the window become anchor observations.
2. **delta** — ``due = observed - walked`` (``received_anchors``).
3. **hint** — ONE page of replies to the user since the newest stored; a reply it
   shows that the store lacks forces a walk of its parent. It only ADDS walks
   (``received_search``).
4. **walk** — a conversation walk per due anchor, biggest first, at most
   :data:`MAX_WALKS_PER_UPDATE` walks; stops on ``found_due``, ``nothing_new``,
   the fetcher's own stops, or the hold's new-row ceiling.

In both modes the user's own answers met inside a thread mark their parent
answered and are archived into ``x_imported_replies``. Those rows are FREE and
are counted in ``result_json["received_replies"]["archived_answers"]``, never in
``new_replies``: the replies stream's hold was quoted for its own walk, and one
thread can hold any number of the user's answers. Every call this stream makes itself
bumps ``pages_received_replies`` — ``finalize_run``'s evidence that X was reached.

**Threads and Bluesky** run the same anchors from the user's
posts only — no replies timeline, no search hint — and one walk is
``received_platform.walk_anchor``'s, free; Bluesky also re-reads its newest posts
whatever their lagging count says (``received_platform.recheck_anchors``).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
from sqlalchemy.orm import Session

from app.models.x_import import XImportedPost, XImportRun

from . import ingest, pages, profile, received_fetch, received_parse, received_platform, received_store, runs
from . import received_anchors as anchors_mod
from .classify import RECEIVED_STREAM
from .page_types import snowflake_time
from .received_search import NOT_A_CALL as _NOT_A_CALL
from .received_search import search_hint, settle_search
from .walk import StreamOutcome

logger = logging.getLogger(__name__)

STREAM = RECEIVED_STREAM
STEP = "fetching_received_replies"
#: Conversations one update may walk; the rest stays pending for the next run.
#: A ceiling no real account met in 30 days (the most due at once was 37), not a
#: ration: at 8 one refresh in ten left up to 29 posts' replies unread and said
#: nothing. A walk takes about a second and is free off X.
MAX_WALKS_PER_UPDATE = 40
#: Received replies one post's walk typically yields — sizes an import's walk cap.
REPLIES_PER_WALK = 15
IMPORT_EXTRA_WALKS = 2
_ENDPOINT = {"posts": received_fetch.CALLS["posts"], "replies": received_fetch.CALLS["replies"]}
_KIND = {"posts": "post", "replies": "reply"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def import_walk_cap(requested: int) -> int:
    """How many posts an import of N received replies may walk: ``ceil(N/15) + 2``."""
    return math.ceil(max(int(requested or 0), 0) / REPLIES_PER_WALK) + IMPORT_EXTRA_WALKS


@dataclass
class _Walk:
    db: Session
    run: XImportRun
    connection: object
    client: httpx.AsyncClient
    outcome: StreamOutcome
    is_import: bool
    run_target: int
    done_before: int
    anchors: dict = field(default_factory=dict)
    calls: dict = field(default_factory=lambda: {
        received_fetch.CALLS[kind]: 0 for kind in ("posts", "replies", "search", "conversation")
    })
    timelines: dict = field(default_factory=dict)
    walks: dict = field(default_factory=dict)
    search: dict = field(default_factory=dict)
    counts: dict = field(default_factory=lambda: {"observed": 0, "due": 0, "walked": 0, "pending": 0})
    failed_walks: int = 0
    archived_answers: int = 0
    #: Anchors a search hit forced this check, and the ones a walk landed —
    #: the search high-water mark may only pass a hit whose anchor was walked.
    forced_ids: set = field(default_factory=set)
    walked_ok: set = field(default_factory=set)
    #: The highest id the search page showed, held back until then.
    search_page_max: Optional[int] = None

    def details(self) -> dict:
        out = {
            "calls": dict(self.calls),
            "anchors": dict(self.counts),
            "walks": dict(self.walks),
            "failed_walks": self.failed_walks,
            "archived_answers": self.archived_answers,
        }
        if self.timelines:
            out["timelines"] = dict(self.timelines)
        if self.search:
            out["search"] = dict(self.search)
        return out

    def progress(self, **counters) -> None:
        """Heartbeat + cancellation point, with the stream's share of the bar."""
        done = self.done_before + (self.outcome.seen if self.is_import else self.outcome.new_rows)
        pct = min(99, int(done * 100 / self.run_target)) if self.run_target > 0 else None
        runs.set_progress(self.db, self.run, step=STEP, pct=pct, **counters)


async def walk_received(
    db: Session,
    run: XImportRun,
    connection,
    *,
    is_import: bool,
    requested: int = 0,
    max_new: Optional[int] = None,
    items_stop_reason: str = "target_met",
    run_target: int = 0,
    done_before: int = 0,
    timeline_items: Optional[dict] = None,
    posts_only: bool = False,
) -> StreamOutcome:
    """Walk this stream once. ``timeline_items`` is ``{stream: parser dicts}`` for
    every content stream that already ran in this run — reused, never re-fetched.

    ``posts_only`` (a refresh): anchors are the user's posts alone; the
    user's answers are read off the same comment pages (``mark_answered``).
    """
    if is_import and requested <= 0:
        return StreamOutcome(stream=STREAM)
    if connection.platform == "threads" and connection.reply_permission is False:
        # Never granted reading replies: skipped, as the replies stream is.
        from .pages_platform import REPLY_PERMISSION_MISSING

        return StreamOutcome(stream=STREAM, attempted=True, stop_reason=REPLY_PERMISSION_MISSING)
    outcome = StreamOutcome(stream=STREAM, attempted=True)
    async with httpx.AsyncClient(timeout=30.0) as client:
        walk = _Walk(
            db=db, run=run, connection=connection, client=client, outcome=outcome,
            is_import=is_import, run_target=run_target, done_before=done_before,
        )
        walk.anchors = anchors_mod.load(db, connection.id)
        if is_import:
            await _import(walk, requested, timeline_items or {})
        else:
            await _update(
                walk, max_new, items_stop_reason, timeline_items or {}, posts_only=posts_only,
            )
    failed_timelines = [s for s, state in walk.timelines.items() if state == "failed"]
    if walk.failed_walks or failed_timelines:
        # Nothing landed at all -> failed (`execute` then says "could not reach
        # X" when no other stream got through); something landed -> partial.
        outcome.status = "failed" if outcome.pages == 0 else "partial"
    outcome.details = walk.details()
    return outcome


# --------------------------------------------------------------------------- #
# The two modes
# --------------------------------------------------------------------------- #
async def _import(walk: _Walk, requested: int, reuse: dict) -> None:
    now = _now()
    items = await _timeline(walk, "posts", reuse)
    cap = import_walk_cap(requested)
    fresh = anchors_mod.observations(items, "post", since=datetime.min.replace(tzinfo=timezone.utc))
    fresh_ids = {a.tweet_id for a in fresh}
    older = [a for a in _archived_posts(walk, limit=cap + len(fresh_ids)) if a.tweet_id not in fresh_ids]
    # An archived count is older than the timeline's: it seeds a NEW anchor but
    # never overwrites one a timeline page observed.
    seen = fresh + [a for a in older if a.tweet_id not in walk.anchors]
    anchors_mod.observe(walk.db, walk.connection.id, walk.anchors, seen, now=now)
    # Replies already stored are walked; a post whose thread they fully cover
    # is skipped below instead of re-read.
    anchors_mod.credit_stored(walk.db, walk.connection.id, walk.anchors)
    walk.counts["observed"] = len(seen)
    ordered = sorted(
        (walk.anchors[a.tweet_id] for a in fresh + older if a.tweet_id in walk.anchors),
        key=lambda a: a.tweet_posted_at.timestamp() if a.tweet_posted_at else 0.0,
        reverse=True,
    )
    candidates, taken = [], set()
    for state in ordered:
        if state.tweet_id not in taken and (state.observed is None or state.observed > 0):
            candidates.append(state)
            taken.add(state.tweet_id)
    walk.counts["due"] = len(candidates)
    anchors_mod.save(walk.db, walk.connection, walk.run.id, walk.anchors)
    # A covered thread makes no call: its stored direct
    # replies count as looked at, and it takes no slot under the walk cap.
    covered = {s.tweet_id for s in candidates if s.observed is not None and s.walked >= s.observed}
    stored = anchors_mod.stored_children(walk.db, walk.connection.id, covered)
    walk.counts["covered_skipped"] = 0

    def budget() -> Optional[str]:
        return "count_met" if walk.outcome.seen >= requested else None

    capped = False
    for state in candidates:
        if budget():
            break
        if state.tweet_id in covered:
            walk.outcome.seen += stored.get(state.tweet_id, 0)
            walk.counts["covered_skipped"] += 1
            continue
        if walk.counts["walked"] >= cap:
            capped = True
            break
        target = state.observed if state.observed is not None else state.due
        await _walk_anchor(walk, state, target=target, budget=budget, from_head=True)
    if budget():
        walk.outcome.stop_reason = "count_met"
    elif capped:
        walk.outcome.stop_reason = "walk_cap"
    else:
        walk.outcome.stop_reason = "no_more_posts"
    walk.counts["pending"] = len(anchors_mod.due_anchors(walk.anchors))
    anchors_mod.prune(walk.db, walk.connection, walk.run.id, now=now)


async def _update(
    walk: _Walk, max_new: Optional[int], items_stop_reason: str, reuse: dict,
    *, posts_only: bool = False,
) -> None:
    now = _now()
    since = now - timedelta(days=anchors_mod.DEFAULT_WINDOW_DAYS)
    seen = []
    # Off X the anchors are the user's posts only (`received_platform`).
    is_x = walk.connection.platform == "x"
    streams = ("posts", "replies") if is_x and not posts_only else ("posts",)
    for stream in streams:
        items = await _timeline(walk, stream, reuse)
        seen.extend(anchors_mod.observations(items, _KIND[stream], since=since))
    if all(walk.timelines.get(s) == "failed" for s in streams):
        walk.outcome.stop_reason = "fetch_failed"
        return
    anchors_mod.observe(walk.db, walk.connection.id, walk.anchors, seen, now=now)
    walk.counts["observed"] = len(seen)
    if is_x:
        await search_hint(walk, now=now)
    # Replies an earlier run's walk of the ROOT already stored count as walked.
    anchors_mod.credit_stored(walk.db, walk.connection.id, walk.anchors)
    anchors_mod.save(walk.db, walk.connection, walk.run.id, walk.anchors)

    def budget() -> Optional[str]:
        if max_new is not None and walk.outcome.new_rows >= max_new:
            return items_stop_reason
        return None

    due = anchors_mod.due_anchors(walk.anchors)
    walk.counts["due"] = len(due)
    for state in due:
        if budget() or walk.counts["walked"] >= MAX_WALKS_PER_UPDATE:
            break
        if state.due <= 0:
            continue  # an earlier walk already rendered its replies
        await _walk_anchor(walk, state, target=state.due, budget=budget, new_only=True)
    for state in received_platform.recheck_anchors(walk, seen, now=now):  # a lagging count
        if budget() or walk.counts["walked"] >= MAX_WALKS_PER_UPDATE:
            break
        await _walk_anchor(walk, state, target=1, budget=budget, new_only=True)
    if is_x:
        settle_search(walk)
    pending = anchors_mod.due_anchors(walk.anchors)
    if budget():
        walk.outcome.stop_reason = budget()
    elif pending and walk.counts["walked"] >= MAX_WALKS_PER_UPDATE:
        walk.outcome.stop_reason = "walk_cap"
    else:
        walk.outcome.stop_reason = "nothing_due" if not due else "caught_up"
    walk.counts["pending"] = len(anchors_mod.due_anchors(walk.anchors))
    anchors_mod.prune(walk.db, walk.connection, walk.run.id, now=now)


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
async def _timeline(walk: _Walk, stream: str, reuse: dict) -> list[dict]:
    """The first page of a user timeline: the sibling stream's, or ONE fetched here.

    A fetched page is archived like any other (``ingest.ingest_items``) — the
    profile refresh included, exactly as ``walk._walk_stream`` does it; its rows
    are billed only if the user also selected that stream.
    """
    if stream in reuse:
        walk.timelines[stream] = "reused"
        return list(reuse[stream] or [])
    endpoint = _ENDPOINT[stream]
    new_counter = "new_posts" if stream == "posts" else "new_replies"
    items: list[dict] = []
    walk.timelines[stream] = "fetched"
    is_x = walk.connection.platform == "x"
    if is_x:
        source = pages.iter_timeline_pages(
            stream, walk.connection.platform_user_id, max_requests=1, client=walk.client,
            connection=walk.connection,
        )
    else:
        from .pages_platform import iter_platform_pages

        # X's page is 20 posts; a Threads page reads insights per post, so
        # the anchor page asks for as many and no more.
        source = iter_platform_pages(
            walk.connection, stream, max_requests=1, client=walk.client, page_size=20
        )
    async for item in source:
        if isinstance(item, pages.WalkResult):
            if item.status != "complete" and not items:
                walk.timelines[stream] = "failed"
                if item.stop_reason not in _NOT_A_CALL:
                    walk.calls[endpoint] += 1
            break
        walk.calls[endpoint] += 1
        walk.outcome.pages += 1
        # Fetch evidence first, as `walk._walk_stream` orders it.
        walk.progress(pages_received_replies=1)
        counts = await ingest.ingest_items(
            walk.db, walk.connection, stream=stream, items=item.items,
            run_id=walk.run.id,
        )
        walk.progress(**{new_counter: counts.new})
        # The page carries the author object, so the account's avatar, name and
        # counters refresh from it here too — a run where only this stream
        # fetched a timeline must not leave the profile behind.
        if is_x and profile.apply_timeline_profile(walk.connection, item.items):
            walk.db.commit()
        items = list(item.items)
    return items


def _archived_posts(walk: _Walk, *, limit: int) -> list[anchors_mod.AnchorState]:
    """Older posts of the user's with replies, from the archive, newest first."""
    rows = (
        walk.db.query(XImportedPost.platform_post_id, XImportedPost.posted_at, XImportedPost.replies)
        .filter(
            XImportedPost.social_connection_id == walk.connection.id,
            XImportedPost.replies > 0,
        )
        .order_by(XImportedPost.posted_at.desc().nulls_last())
        .limit(max(limit, 1))
        .all()
    )
    return [
        anchors_mod.AnchorState(
            tweet_id=str(pid), kind="post", conversation_id=str(pid),
            tweet_posted_at=posted or snowflake_time(pid),
            observed=int(replies or 0),
        )
        for pid, posted, replies in rows
    ]


async def _walk_anchor(
    walk: _Walk, state, *, target: int, budget: Callable[[], Optional[str]],
    new_only: bool = False, from_head: bool = False,
) -> None:
    """Walk one anchor's conversation and land its baseline.

    Starts at ``state.resume_cursor`` when a previous walk was capped, else at
    the head. ``from_head`` (an import) always starts at the head: "last N"
    means the newest replies, and a mid-thread cursor an earlier capped update
    left would skip them. Such a walk keeps no old cursor unless it caps itself.

    ``target`` is met by the direct replies RENDERED (an import, which
    is budgeted in items looked at) or by the ones genuinely INSERTED when
    ``new_only`` — an update looks for ``due`` NEW replies, and a post whose old
    replies outnumber ``due`` would otherwise stop on page one having found
    nothing new.
    """
    db, connection, run = walk.db, walk.connection, walk.run
    if connection.platform != "x":
        return await received_platform.walk_anchor(walk, state, from_head=from_head)
    me_id = str(connection.platform_user_id)
    found: set[str] = set()
    found_new: set[str] = set()
    seen_ids: set[str] = set()
    known: dict = {}
    child_ids: dict[str, set[str]] = {}
    status, stop = "complete", None
    resume_cursor: Optional[str] = None
    start_cursor = None if from_head else state.resume_cursor
    walk.counts["walked"] += 1
    async for item in received_fetch.iter_conversation_pages(
        state.tweet_id, client=walk.client, start_cursor=start_cursor,
        connection=connection, conversation_id=state.conversation_id,
    ):
        if isinstance(item, received_fetch.FetchStop):
            stop = item.stop_reason
            if item.status != "complete" and stop not in _NOT_A_CALL:
                walk.calls[received_fetch.CALLS["conversation"]] += 1
            if item.status == "failed":
                status = "failed"
            elif item.status == "partial" or stop == "page_budget":
                status = "capped"
            break
        walk.calls[received_fetch.CALLS["conversation"]] += 1
        walk.outcome.pages += 1
        walk.progress(pages_received_replies=1)
        page = received_parse.parse_conversation_page(item.payload, state.tweet_id, me_id, known=known)
        fresh = page.tweet_ids - seen_ids
        seen_ids |= page.tweet_ids
        resume_cursor = received_parse.conversation_cursor(item.payload)
        inserted = received_store.upsert_received(db, connection, run.id, page.received)
        received_store.mark_answered(db, connection, run.id, page.answers)
        received_store.mark_unavailable(db, connection, run.id, page.tombstoned)
        if page.my_replies:
            # The user's own answers met inside a thread. They are archived (the
            # voice corpus wants them) but they do NOT move `new_replies`: the
            # replies stream's hold was quoted for its own walk, and a thread
            # can hold any number of answers. `result_json.archived_answers`
            # is where they are counted instead.
            counts = await ingest.ingest_items(
                db, connection, stream="replies", items=page.my_replies,
                run_id=run.id,
            )
            walk.archived_answers += counts.new
        walk.outcome.new_rows += len(inserted)
        walk.outcome.seen += len(page.received)
        walk.progress(new_received_replies=len(inserted))
        found |= page.direct_reply_ids
        found_new |= page.direct_reply_ids & inserted
        for tweet_id, ids in page.child_ids.items():
            child_ids.setdefault(tweet_id, set()).update(ids)
        if len(found_new if new_only else found) >= target:
            stop = "found_due"
            break
        if not fresh:
            stop = "nothing_new"
            break
        spent = budget()
        if spent:
            status, stop = "capped", spent
            break
    land_walk(
        walk, state, status=status, stop=stop, found=len(found), new=len(found_new),
        resume_cursor=resume_cursor, start_cursor=start_cursor, child_ids=child_ids,
    )


def land_walk(
    walk: _Walk, state, *, status: str, stop: Optional[str], found: int, new: int,
    resume_cursor: Optional[str], start_cursor: Optional[str], child_ids: dict,
) -> None:
    """The bookkeeping every walk ends with, X's and ``received_platform``'s."""
    db, connection = walk.db, walk.connection
    anchors_mod.credit_children(walk.anchors, child_ids, skip=state.tweet_id)
    anchors_mod.mark_walked(
        state, status=status, found=found, new=new, now=_now(),
        resume_cursor=resume_cursor, from_cursor=start_cursor is not None,
    )
    # What this walk stored may cover other anchors' replies too (the answers'
    # follow-ups under a post): one grouped count, before the next due check.
    anchors_mod.credit_stored(db, connection.id, walk.anchors)
    anchors_mod.save(db, connection, walk.run.id, walk.anchors)
    if status == "failed":
        walk.failed_walks += 1
    if status != "failed" or state.last_walk_status == anchors_mod.ABANDONED:
        # An abandoned anchor is given up on: the search mark may pass its hit.
        walk.walked_ok.add(state.tweet_id)
    walk.walks[state.tweet_id] = stop
