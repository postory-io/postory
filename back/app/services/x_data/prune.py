"""Remove archived posts and replies the user deleted on X.

An import that walks a stretch of the user's own timeline
proves what X still shows there. Any stored row of that stream whose numeric id
lies inside the stretch but which X did not return is HARD-DELETED on the first
miss — no per-post lookup, no second strike.

The stretch is a ``SeenWindow`` the walker (``walk._walk_stream``) feeds once per
page, and only after that page was ingested AND passed the cancellation point,
so a page whose save a cancel refused never counts. Its bounds:

* ``high`` — the newest own id on the first page that held one. Every walk
  starts at the head, so a stored row ABOVE it that X did not show is deleted
  too — the newest post is the one a user most often deletes (an MCP test post
  stayed in the archive after every update). Only a row older than
  the walk's start minus ``HEAD_GRACE``: a write-back row for a tweet published
  while (or just before) the walk ran may not be on X's timeline yet, so it
  stays. The bound is a snowflake id built from that time
  (:func:`snowflake_at`), ids being ordered by time.
* ``low`` — the oldest own id on the last page that held one, raised to that
  page's ENTRY floor (``pages.Page.floor_id``) when the provider payload gave
  one: a module shows older context above its newest tweet, so the oldest own
  id on a page can sit far below where the page's contiguous stretch ends.
  Lowered to the walk's proven floor (``floor``: ``walk._proven_floor``, the
  refresh window's start when the feed or the window ended) as a snowflake:
  a feed that ended proves every older own post in the window is gone too —
  8 imported and 14 Postory-published posts the author deleted stayed under
  the oldest post X still showed.

``seen`` is every id the walk saw: own items, every tweet id the page rendered
(``Page.ids``) and the pinned post, which is not in the chronological entries.
A wider ``seen`` only ever keeps rows, never removes one.

Known limits (plan, accepted): a provider page that silently drops an item
deletes that item; a later walk inserts it again as new and bills it.

**Threads and Bluesky** (:func:`remove_missing_dated`): their
ids carry no order, so the stretch is bounded by ``posted_at`` instead — from
:func:`dated_floor` (the refresh window's start, or the oldest own post the
walk reached when its window end was proven by reposts alone) up to the walk's
start minus ``HEAD_GRACE``. The walker calls it only when the walk proved that
stretch (``walk._proven_floor``: a window or feed end, never a stalled cursor);
a provisional (write-back) row is never removed here, as its id may not be the
one the feed lists.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import Numeric, case, cast, delete, update
from sqlalchemy.orm import Session

from .classify import KEEP, MODELS, classify_post, classify_reply, parse_ts
from .run_state import XDataRunCancelled
from .write_fence import lock_connection, require_active_run

logger = logging.getLogger(__name__)

#: Networks whose rows are pruned by date (:func:`remove_missing_dated`).
from app.services.networks.registry import PROVIDERS

DATED_PLATFORMS = tuple(p.platform for p in PROVIDERS.values() if p.archive_prune_by_date)

#: Only an all-digit id is an X snowflake; legacy ``upe:`` stubs never match.
_NUMERIC_ID = r"^[0-9]+$"
#: How new a row above the walk's newest own id may be and still be kept
#: unseen: X's timeline can lag a just-published tweet.
HEAD_GRACE = timedelta(minutes=30)
#: X's snowflake epoch (ms): an id is ``(ms - epoch) << 22 | worker | sequence``.
_SNOWFLAKE_EPOCH_MS = 1288834974657


def snowflake_at(moment: datetime) -> int:
    """The smallest X id minted at ``moment``: every tweet older has a lower id."""
    return max(0, int(moment.timestamp() * 1000) - _SNOWFLAKE_EPOCH_MS) << 22


def _numeric(value) -> Optional[int]:
    text = str(value or "")
    return int(text) if text.isdigit() else None


@dataclass
class SeenWindow:
    """What one walk of one content stream proved X still shows."""

    stream: str
    seen: set[str] = field(default_factory=set)
    high: Optional[int] = None
    low: Optional[int] = None
    #: When the walk read its first (head) page — bounds the stretch above ``high``.
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    #: The oldest dated own item the walk reached, in or past its window.
    oldest_at: Optional[datetime] = None

    @property
    def top(self) -> Optional[int]:
        """The highest id this walk proves: ``high``, raised over the head to
        every tweet older than the walk's start minus ``HEAD_GRACE``."""
        if self.high is None:
            return None
        return max(self.high, snowflake_at(self.started_at - HEAD_GRACE))

    def add_page(self, page) -> None:
        """Count one ingested page. Own ids are read the way ``ingest._rows_for``
        reads them: the parser dict's ``id``, kept by the stream's classifier."""
        classify = classify_post if self.stream == "posts" else classify_reply
        own: list[int] = []
        for item in page.items:
            if item.get("id"):
                self.seen.add(str(item["id"]))
            if classify(item) == KEEP:
                number = _numeric(item["id"])
                if number is not None:
                    own.append(number)
                posted = parse_ts(item.get("timestamp"))
                if posted is not None and (self.oldest_at is None or posted < self.oldest_at):
                    self.oldest_at = posted
        self.seen.update(str(i) for i in (page.ids or ()))
        if getattr(page, "pinned_id", None):
            self.seen.add(str(page.pinned_id))
        if not own:
            # A page with no own item proves nothing about the bounds.
            return
        if self.high is None:
            self.high = max(own)
        low = min(own)
        floor = getattr(page, "floor_id", None)
        self.low = max(low, floor) if floor is not None else low

    @property
    def has_own(self) -> bool:
        return self.high is not None and self.low is not None


def remove_missing(
    db: Session, connection, stream: str, run, window: SeenWindow,
    *, floor: Optional[datetime] = None,
) -> int:
    """Delete this connection's ``stream`` rows inside the window that X did not show.

    ``floor`` is the walk's proven floor, when it proved one: the stretch then
    reaches down to it, below the oldest own id the walk saw.

    Runs under the same write fence as ``ingest._insert_batch``: the lineage
    advisory lock, then ``require_active_run``. A run cancelled, finished or
    reset in between raises ``XDataRunCancelled`` with nothing changed, exactly
    like a refused archive batch. Deletion and its side effects commit once.
    """
    if stream not in MODELS:
        raise ValueError(f"not a content stream: {stream!r}")
    if not window.seen:
        # The same guard as `relations.mark_departed`: an empty observation
        # proves nothing, and "nothing seen" must never read as "all deleted".
        logger.warning(
            "x_data: prune refused for %s — the walk saw no ids (run %s)", stream, run.id,
        )
        return 0
    if not window.has_own or window.low > window.high:
        return 0
    low = window.low if floor is None else min(window.low, snowflake_at(floor))

    model = MODELS[stream]
    # CASE, not a bare AND: Postgres does not promise to evaluate the regex
    # before the cast, and a `upe:` id reaching the cast would abort the
    # statement. NUMERIC rather than BIGINT: a 19-digit string past the bigint
    # ceiling cannot overflow it.
    snowflake = case(
        (model.platform_post_id.op("~")(_NUMERIC_ID), cast(model.platform_post_id, Numeric)),
        else_=None,
    )
    return _delete_unseen(
        db, connection, stream, run, window,
        model.platform_post_id.op("~")(_NUMERIC_ID),
        snowflake.between(low, window.top),
    )


def dated_floor(window: SeenWindow, since: datetime, *, feed_end: bool) -> Optional[datetime]:
    """Where a Threads/Bluesky walk's proven stretch starts, or None.

    The window's start when the feed itself ended, or when the walk reached an
    own post older than it. A window end proven by reposts alone (their dates
    are the reposted post's) proves only down to the oldest own post reached.
    """
    if feed_end:
        return since
    if window.oldest_at is None:
        return None
    return max(since, window.oldest_at)


def remove_missing_dated(
    db: Session, connection, stream: str, run, window: SeenWindow, *, low: datetime,
) -> int:
    """Delete this connection's ``stream`` rows posted inside ``[low, walk start
    - HEAD_GRACE)`` that the walk did not see. Provisional rows stay."""
    if stream not in MODELS:
        raise ValueError(f"not a content stream: {stream!r}")
    if not window.seen:
        logger.warning(
            "x_data: prune refused for %s — the walk saw no ids (run %s)", stream, run.id,
        )
        return 0
    high = window.started_at - HEAD_GRACE
    if low >= high:
        return 0
    model = MODELS[stream]
    return _delete_unseen(
        db, connection, stream, run, window,
        model.posted_at >= low,
        model.posted_at < high,
        model.provisional.is_(False),
    )


def _delete_unseen(db: Session, connection, stream: str, run, window: SeenWindow, *bounds) -> int:
    """The fenced delete both prunes share: rows inside ``bounds`` the walk did
    not see, their side effects, one commit."""
    model = MODELS[stream]
    lock_connection(db, connection)
    try:
        require_active_run(db, run.id, connection_id=connection.id)
    except XDataRunCancelled:
        db.rollback()  # release the lineage lock; nothing was written
        raise

    removed = list(
        db.execute(
            delete(model)
            .where(
                model.social_connection_id == connection.id,
                *bounds,
                model.platform_post_id.not_in(sorted(window.seen)),
            )
            .returning(model.platform_post_id)
            .execution_options(synchronize_session=False)
        ).scalars()
    )
    if removed:
        _side_effects(db, connection, stream, removed)
    db.commit()
    if removed:
        logger.info(
            "x_data_pruned: stream=%s removed=%d run=%s", stream, len(removed), run.id,
        )
    return len(removed)


def _side_effects(db: Session, connection, stream: str, removed: list[str]) -> None:
    """Clear what still points at a removed tweet. Same transaction, no commit."""
    from app.models.x_received_reply import XReceivedReply, XReplyAnchor

    gone = set(removed)
    if stream == "posts":
        # The voice rebuilds without the deleted post (as `reset.reset_stream`).
        connection.voice_refreshed_at = None
        mirror = connection.last_posts
        if isinstance(mirror, list):
            kept = [p for p in mirror if not (isinstance(p, dict) and str(p.get("id")) in gone)]
            if len(kept) != len(mirror):
                # A new list, so the JSON column registers the change.
                connection.last_posts = kept
    # A dead anchor would be chosen by the received-replies walk and fail.
    db.execute(
        delete(XReplyAnchor)
        .where(
            XReplyAnchor.social_connection_id == connection.id,
            XReplyAnchor.tweet_id.in_(removed),
        )
        .execution_options(synchronize_session=False)
    )
    # Replies hanging under a deleted tweet leave "replies to answer".
    db.execute(
        update(XReceivedReply)
        .where(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.parent_post_id.in_(removed),
            XReceivedReply.unavailable_at.is_(None),
        )
        .values(unavailable_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    if stream == "replies":
        # The user deleted their answer: the received reply is unanswered again.
        db.execute(
            update(XReceivedReply)
            .where(
                XReceivedReply.social_connection_id == connection.id,
                XReceivedReply.answered_reply_id.in_(removed),
            )
            .values(answered_reply_id=None, answered_at=None)
            .execution_options(synchronize_session=False)
        )
