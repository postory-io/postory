"""One stream's walk: the page loop, the seen budget, the new-row ceiling.

Split out of ``x_data/execute.py``, when items replaced pages as
the unit of the target and the file crossed the 500-line cap.
The seam is the one the module already drew
with its own section rules: **this file walks one stream**, ``execute.py``
decides which streams a run walks and how the run lands. What stayed behind is
the whole run half — ``_selected_streams``, ``_run_target``, ``_execute``, the
landing, and the connect entry point.

Two rules, and they are the whole semantics:

* **The unit is ITEMS, never pages.** How many provider requests a walk took is
  a diagnostic, never a price (``pricing.settle_amount``).
* **A refresh's budget is items LOOKED AT** inside its 90-day window
  (``max_seen`` + ``window_since``, ``execute._execute``). Nothing resumes from
  a cursor: every walk starts at the head.

``execute`` re-exports every name here, so ``execute.<name>`` — which the tests
and the package façade use — keeps working.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services import x_read_capacity
from app.services.guest_guard_core import AtCapacity

from . import ingest, metrics_refresh, pages, profile, prune, runs
from .classify import KEEP, classify_post, classify_reply, parse_ts

logger = logging.getLogger(__name__)

#: A page walker's stops that mean the FEED itself ended (``pages``,
#: ``pages_platform``): nothing older exists to read. Not ``cursor_stalled``:
#: a response that repeats its cursor may still have older posts behind it,
#: so it proves only what the walk reached — never a whole window, never a
#: prune past it (review r2).
FEED_END = frozenset({"empty_page", "no_cursor"})

#: The ladder the welcome wizard reads off `processing_stage`;
#: `runs.set_progress` writes `progress_step` from the same map for every kind,
#: so every stream has to be in it.
_STAGE = {
    "posts": "fetching_posts",
    "replies": "fetching_replies",
    "received_replies": "fetching_received_replies",
}

#: How often a long walk re-asks the provider wall. The wall is checked at
#: create and again at dequeue, and nowhere in between — so a 100-page import
#: could run past a spent read allowance without ever looking up. Every tenth
#: page is cheap (the check is a local counter read) and bounds the overrun at
#: ten pages.
QUOTA_CHECK_EVERY_PAGES = 10


def _lands_connection(run: XImportRun, connection) -> bool:
    """Whether this run owns the connection's connect state (wizard ladder,
    ``processing_status``): X's connect-time refresh only. A Threads or Bluesky
    connect is landed by its own background analysis, which then chains the
    refresh (``connectors/background_analysis``, ``bluesky/analysis``)."""
    return "connect" in (run.kind, run.trigger) and connection.platform == "x"


@dataclass
class StreamOutcome:
    stream: str
    pages: int = 0
    new_rows: int = 0
    #: Items that survived classification — what an import's budget is spent on.
    seen: int = 0
    status: str = "complete"
    stop_reason: Optional[str] = None
    attempted: bool = False
    notes: list[str] = field(default_factory=list)
    #: A stream's own diagnostics beyond the common keys — the received-replies
    #: walk records calls per endpoint, anchors and search state here.
    details: dict = field(default_factory=dict)
    #: A window walk's proven floor (``window_since`` walks only): every own
    #: post from here up to the head was read. The window's start when the walk
    #: read it whole; the oldest own post reached when only reposts proved the
    #: window's end; None when nothing contiguous was proven (a cap, a failed
    #: page, a stalled cursor). What the dated prune and coverage stand on.
    proven_since: Optional[datetime] = None

    def as_json(self) -> dict:
        out = {
            **self.details,
            "pages": self.pages,
            "new": self.new_rows,
            "seen": self.seen,
            "status": self.status,
        }
        if self.stop_reason:
            out["stop_reason"] = self.stop_reason
        if self.notes:
            out["notes"] = self.notes
        return out


def _proven_floor(
    outcome: StreamOutcome, window: prune.SeenWindow, since: datetime,
    *, entry_end: bool = False,
) -> Optional[datetime]:
    """Where a window walk's contiguous own-post stretch starts, or None.

    Only a walk that stopped at the window's end (``window_end``) or the feed's
    own end (:data:`FEED_END`), with no page failed and nothing cut by the post
    cap, proves one — :func:`prune.dated_floor`: the window's start, or the
    oldest own post reached when reposts alone proved the end; the window's
    start too when X's entry position proved the end (``entry_end``,
    :func:`_past_window`), whatever the dates of the items shown. Any other stop —
    the cap (``count_met``), the page budget, the provider wall, a failed page,
    a stalled cursor — proves nothing past what the archive rows show."""
    if outcome.pages == 0 or outcome.status != "complete":
        return None
    if outcome.stop_reason != "window_end" and outcome.stop_reason not in FEED_END:
        return None
    proven_end = outcome.stop_reason in FEED_END or entry_end
    return prune.dated_floor(window, since, feed_end=proven_end)


def _past_window(page, items_past: bool, since: datetime) -> tuple[bool, bool]:
    """``(the page is wholly past the window, proven by its entry position)``.

    On X the page's ENTRY floor (``pages.Page.floor_id``) decides, never its
    items' dates: a self-thread module can show a months-old root while its
    newest tweet, the continuation the posts parser drops, is inside the
    window — so the next pages still hold window posts (review
    r3). Entries run newest-first by their newest tweet, so a floor older than
    ``since`` proves every later page is too. Threads and Bluesky carry no
    floor: their items' dates decide (``metrics_refresh.in_window``)."""
    floor = getattr(page, "floor_id", None)
    if floor is None:
        return items_past, False
    past = floor < prune.snowflake_at(since)
    return past, past


# --------------------------------------------------------------------------- #
# One stream
# --------------------------------------------------------------------------- #
async def _walk_stream(
    db: Session,
    run: XImportRun,
    connection,
    stream: str,
    *,
    max_items: Optional[int] = None,
    max_seen: Optional[int] = None,
    max_requests: Optional[int] = None,
    run_target: int,
    done_before: int = 0,
    stop_on_overlap: bool,
    rewrite: bool,
    items_stop_reason: str = "target_met",
    collect: Optional[list] = None,
    window_since: Optional[datetime] = None,
    metrics_only: bool = False,
    page_context: Optional[dict] = None,
) -> StreamOutcome:
    """Fetch pages from the HEAD until one of this stream's budgets is spent.

    Two budgets, each optional, each with its own stop reason:

    * ``max_seen`` — items LOOKED AT. The import walk's whole contract; it stops
      with ``count_met``. Items already stored count against it, which is what
      makes "the last N posts" mean what the user read.
    * ``max_items`` — genuinely NEW rows. The update walk's ceiling, derived from
      its hold (``pricing.update_items_per_stream``); it stops with
      ``items_stop_reason`` — ``budget_met`` when the owner's balance is what
      shortened the ceiling, ``target_met`` otherwise.

    ``max_requests`` is the third, and it is a PROVIDER budget rather than a
    user-facing one: a free walk (connect, voice refresh) buys exactly one page
    per stream and stops with ``page_budget``. It exists because a 20-item page
    rarely yields 20 originals, so a ``max_items = PAGE_SIZE`` ceiling alone made
    every connect fetch a second page nobody asked for. None means the runaway
    guard (``pages.MAX_PROVIDER_REQUESTS_PER_STREAM``) and nothing else.

    ``max_seen`` is never overshot: the page that reaches it is cut right after
    the last item it allows (``_within_allowance``), before anything is saved,
    collected (the comment anchors) or counted as seen by the prune — the
    refresh promises at most 200 posts. ``max_items`` may still be overshot by
    the last page: its rows are kept, the settlement is flat.

    ``run_target`` is the WHOLE run's item target and ``done_before`` what the
    run's earlier streams contributed to it; both exist only to draw the
    progress bar, and neither is ever money. The progress unit follows the
    budget — seen for an import, new rows for an update — so a deep import does
    not sit at 2% for minutes and then jump to done.

    ``collect``, when given, receives every RAW parser dict this walk fetched, in
    page order (the timeline's, newest-first). It exists for ``last_posts``: the
    archive row keeps only the columns the Data page needs, so re-serialising it
    drops ``views_available``, ``author_username``, ``possibly_sensitive`` and the
    platform label that the audit fetcher and the detail endpoint read. Only the
    caller that wants them passes a list, and only for the posts stream.

    ``window_since`` makes this the metrics refresh (``metrics_refresh.py``):
    only items posted since then are saved, stored rows get their counts
    rewritten (``details["refreshed"]``, each id once per walk, placeholders
    excluded) and the first page whose newest item is past the window ends the
    walk with ``window_end``.

    ``metrics_only`` makes a rewrite walk counts-only; without it a rewrite
    re-saves every provider column.

    ``page_context`` is merged into a Threads/Bluesky page fetcher's context
    (``pages_threads``: which old posts keep their stored counts this time).
    """
    outcome = StreamOutcome(stream=stream, attempted=True)
    # The welcome wizard reads the ladder off the CONNECTION, not off the run
    # row — and only `run_connect_ingestion` ever wrote it, once, as
    # `fetching_posts`. So the wizard never saw `fetching_replies` for any
    # account. One small commit per stream, before its first page.
    if _lands_connection(run, connection) and connection.processing_stage != _STAGE[stream]:
        connection.processing_stage = _STAGE[stream]
        db.commit()
    known = ingest.existing_ids(db, connection.id, stream)
    counter = "pages_posts" if stream == "posts" else "pages_replies"
    new_counter = "new_posts" if stream == "posts" else "new_replies"
    count_seen = max_seen is not None
    profile_applied = False
    # What this walk proved X still shows — fed only after a page's save passed
    # the cancellation point below, so a refused page never counts (`prune`).
    window = prune.SeenWindow(stream)
    # Every id this walk re-read, inserted or upgraded, for the refreshed count.
    walked_ids: set[str] = set()
    refreshed = 0
    metrics_only = metrics_only or window_since is not None
    rewrite = rewrite or metrics_only
    # The window's end was proven by X's entry position (`_past_window`).
    entry_end = False

    # No cursor argument at all: every walk starts at the head. No cursor
    # is stored — a run whose depth
    # depended on where the previous one stopped is invisible state, and it is
    # what made "≈ 1–2 credits" unreadable.
    is_x = connection.platform == "x"
    async for item in _page_source(
        connection, stream, max_requests or pages.MAX_PROVIDER_REQUESTS_PER_STREAM,
        page_size=max_seen, page_context=page_context,
    ):
        if isinstance(item, pages.WalkResult):
            outcome.status = item.status
            outcome.stop_reason = outcome.stop_reason or item.stop_reason
            break
        if getattr(item, "provider", None) not in (None, pages.USUAL_PROVIDER):
            # Another source than the walker's usual one served the page: it
            # saves and refreshes, but proves no miss — nothing is pruned.
            outcome.details["provider"] = item.provider

        # Fetch evidence is distinct from saved rows. Record the page even if
        # cancellation now refuses its archive write: the provider was reached
        # and the existing per-run minimum still applies. Terminal runs remain
        # guarded by set_progress and cannot be revived by this late worker.
        runs.set_progress(db, run, step=_STAGE[stream], **{counter: 1})
        # Cut to what the seen budget still allows BEFORE anything is saved or
        # collected: a 100-item page must not carry a 200-post refresh to 270.
        page, trimmed = _within_allowance(
            item, stream, max_seen - outcome.seen if max_seen is not None else None,
            window_since,
        )
        page_items, past_window = page.items, False
        if window_since is not None:
            page_items, past_window = metrics_refresh.in_window(page.items, window_since)
            past_window, entry_end = _past_window(page, past_window, window_since)
        counts = await ingest.ingest_items(
            db, connection, stream=stream, items=page_items, run_id=run.id,
            rewrite=rewrite, known_ids=known, metrics_only=metrics_only,
        )
        # A conversation module can list an id on two pages: count it once,
        # and never as a re-read when this walk inserted or upgraded it.
        refreshed += len(counts.refreshed_ids - counts.written_ids - walked_ids)
        walked_ids.update(counts.refreshed_ids, counts.written_ids)
        if window_since is not None:
            outcome.details[metrics_refresh.REFRESHED] = refreshed
        outcome.pages += 1
        outcome.new_rows += counts.new
        outcome.seen += counts.seen
        if collect is not None:
            collect.extend(page.items)
        if not profile_applied and profile.apply_timeline_profile(connection, item.items):
            profile_applied = True
            # The account's profile and follower count rode in on this page
            # (X's author object); a refresh reads it as "the profile landed".
            outcome.details["profile"] = True
            db.commit()
        # Heartbeat + cancellation point. Raises XDataRunCancelled, which the
        # caller turns into a settled `cancelled` landing. Capped at 99 because
        # only `finalize_run` writes 100.
        done = done_before + (outcome.seen if count_seen else outcome.new_rows)
        runs.set_progress(
            db, run, step=_STAGE[stream],
            pct=min(99, int(done * 100 / run_target)) if run_target > 0 else None,
            **{new_counter: counts.new},
        )
        window.add_page(page)
        if past_window and not trimmed:
            outcome.stop_reason = "window_end"
            break
        if max_seen is not None and outcome.seen >= max_seen:
            outcome.stop_reason = "count_met"
            break
        if max_items is not None and outcome.new_rows >= max_items:
            outcome.stop_reason = items_stop_reason
            break
        elif (
            stop_on_overlap
            and counts.new == 0
            and counts.upgraded == 0
            and counts.seen > 0
        ):
            # The head overlapped what we already hold. Pinned tweets are not in
            # TimelineAddEntries, and one known item on an otherwise new page
            # still leaves new > 0, so this is not trigger-happy.
            #
            # `counts.seen > 0` is what makes it an OVERLAP rather than an empty
            # page: reposts and id-less entries are dropped by `classify_post` /
            # the walker's own parser before the walk ever sees them, so a
            # repost-heavy head yields `new == 0` with nothing overlapping at
            # all. Without this clause a reposter's "New only", every autoupdate
            # tick and their first connect stopped on page one, imported nothing
            # and billed the 1-credit floor — for ever.
            #
            # `counts.upgraded == 0` is the same argument for the other
            # placeholder: a head page of Postory-published
            # PROVISIONAL rows is progress — the provider's metrics and text
            # just landed on rows that had neither — so the walk must continue
            # to the older provisional rows and the externally published posts
            # behind them, inside the run's existing page ceiling. An upgrade is
            # still not billed: only `new` reaches `new_posts`/`new_replies`.
            outcome.stop_reason = "known_overlap"
            break
        if is_x and outcome.pages % QUOTA_CHECK_EVERY_PAGES == 0:
            # The provider wall, mid-walk. Checked at create and at dequeue only,
            # so a deep import could spend the whole read allowance without
            # noticing. Landing `partial` keeps every row already archived and
            # settles them; it is not a failure.
            try:
                x_read_capacity.ensure_available()
            except AtCapacity:
                logger.warning(
                    "x_data: %s walk stopped at the provider wall after %d pages",
                    stream, outcome.pages,
                    extra={"failure_kind": "x_data_at_capacity", "platform": "x"},
                )
                outcome.status = "partial"
                outcome.stop_reason = "at_capacity"
                break
    # A cancel raised out of the loop above, and a failed first page left no
    # window, so neither reaches here with anything to prune. Rows inside the
    # stretch the walk saw that the network no longer shows are deleted
    # (on the first miss). X bounds the stretch by its
    # time-ordered ids. Threads, Bluesky and TikTok ids carry no order (the
    # providers' ``archive_prune_by_date``), so a deleted
    # post is told from one not reached only by date, and only when the walk
    # proved a contiguous stretch (`_proven_floor`), down to its floor;
    # Instagram and Facebook are pruned nowhere yet.
    if window_since is not None:
        outcome.proven_since = _proven_floor(
            outcome, window, window_since, entry_end=entry_end,
        )
    if (
        is_x and outcome.status in ("complete", "partial") and window.has_own
        and "provider" not in outcome.details
    ):
        outcome.details["removed"] = prune.remove_missing(
            db, connection, stream, run, window, floor=outcome.proven_since,
        )
    elif connection.platform in prune.DATED_PLATFORMS and outcome.proven_since is not None:
        outcome.details["removed"] = prune.remove_missing_dated(
            db, connection, stream, run, window, low=outcome.proven_since,
        )
    return outcome


def _within_allowance(page, stream: str, allowance: Optional[int], window_since):
    """``(page, trimmed)``: the page cut right after the ``allowance``-th item
    the seen budget counts — an own item (``classify``'s KEEP, what
    ``ingest._rows_for`` saves) inside the window — so nothing past the cap is
    saved, collected or proven seen. The page itself when it fits."""
    if allowance is None:
        return page, False
    classify = classify_post if stream == "posts" else classify_reply
    counted = 0
    for index, item in enumerate(page.items):
        if classify(item) != KEEP:
            continue
        if window_since is not None:
            posted = parse_ts(item.get("timestamp"))
            if posted is not None and posted < window_since:
                continue  # `metrics_refresh.in_window` drops it: not counted
        counted += 1
        if counted >= allowance:
            if index + 1 == len(page.items):
                return page, False
            cut = copy.copy(page)
            cut.items = list(page.items[: index + 1])
            return cut, True
    return page, False


def _page_source(connection, stream: str, max_requests: int, *, page_size=None, page_context=None):
    """The page walker for this connection's platform — one contract, two
    sources: X's walker (``pages``, a test seam), the platform's own API for
    every other network (``pages_platform``). They take a page
    size, so "the last 30" asks for 30, not a 100-item page."""
    if connection.platform == "x":
        return pages.iter_timeline_pages(
            stream, connection.platform_user_id, max_requests=max_requests,
            connection=connection, page_size=page_size,
        )
    from .pages_platform import iter_platform_pages

    return iter_platform_pages(
        connection, stream, max_requests=max_requests, page_size=page_size,
        extra_context=page_context,
    )
