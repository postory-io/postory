"""The delta state that keeps a received-replies update cheap: count, then walk only what grew.

One anchor per tweet of the user's that can receive replies — a post, or one of
the user's replies. ``observed`` is X's direct ``reply_count`` MINUS the user's
own self-thread replies to it (they are not somebody else's reply); ``walked`` is
how much of that a walk has covered. ``due = observed - walked``, and only a due
anchor costs a conversation walk call.

The rules, each one a way a check could otherwise loop or miss:

* **a completed walk sets ``walked = observed``** — a protected or hidden replier
  X counts but never renders cannot make the same anchor due forever;
* **a capped walk adds what it found** and leaves the rest pending for the next
  check; a FAILED walk keeps the old baseline, so it is retried;
* **a capped walk remembers ``observed_at_cap``** — the count the thread had
  when its head walk stopped. A walk RESUMED from the cursor that reaches the end
  lands ``walked = min(observed, max(walked + new, observed_at_cap))``: the two
  walks together covered everything counted at the cap (hidden repliers
  included), while replies that arrived at the head since — which the resumed
  walk never read — stay due for a head walk next check. Crediting only ``new``
  looped for ever on a thread longer than the page budget whose count X never
  fully renders; crediting ``observed`` lost the head;
* **:data:`MAX_WALK_FAILURES` failed walks in a row abandon the anchor** —
  ``observed = walked``, so a tweet whose walk always fails (deleted,
  withheld) stops costing calls every check and becomes prunable;
* **a count that drops lowers the baseline** (a deleted reply) and is not walked;
* **``observed`` NULL means forced** — search saw a reply the store does not
  hold. A forced walk always lands its baseline, capped or not: a forced anchor
  is often an old viral post, and re-forcing it every check would buy the same
  three pages forever;
* **a walk credits the other anchors it passed** — a conversation page of a post
  shows the user's answers with their follow-ups, and those answers are anchors
  too. ``walked`` is raised to the distinct children actually seen, never above
  ``observed``, so a credit can shorten work but never hide a new reply;
* **the store is a baseline too** (:func:`credit_stored`) — ``walked`` is at
  least the stored direct replies to the tweet, so replies an EARLIER run's walk
  of the root already saved are never walked again from an answer anchor.

State is loaded into ``AnchorState`` values and written back with one upsert
under the run's write fence — never as dirty ORM rows, which the walk's
``set_progress`` commits would flush outside the fence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.x_import import XImportedReply
from app.models.x_received_reply import XReplyAnchor

from .classify import parse_ts
from .page_types import snowflake_time
from .write_fence import lock_connection, require_active_run

#: How far back an update looks for anchors on the two timeline pages.
DEFAULT_WINDOW_DAYS = 7
MAX_WINDOW_DAYS = 30
#: Covered anchors whose tweet is older than this, and not walked for as long, are
#: deleted at the end of each check (:func:`prune`).
PRUNE_AFTER_DAYS = 30
#: Failed walks in a row after which an anchor is abandoned (see :func:`mark_walked`).
MAX_WALK_FAILURES = 3
ABANDONED = "abandoned"
#: ``last_walk_status`` of a walk that fetched nothing (retried, never "walked").
FAILED = "failed"


@dataclass
class AnchorState:
    tweet_id: str
    kind: str
    conversation_id: Optional[str] = None
    tweet_posted_at: Optional[datetime] = None
    observed: Optional[int] = 0
    walked: int = 0
    last_observed_at: Optional[datetime] = None
    last_walked_at: Optional[datetime] = None
    last_walk_status: Optional[str] = None
    #: Where a CAPPED walk stopped — the next walk resumes there instead of
    #: re-reading the same three pages for ever (see :func:`mark_walked`).
    resume_cursor: Optional[str] = None
    #: ``observed`` when the walk that set ``resume_cursor`` capped.
    observed_at_cap: Optional[int] = None
    #: Failed walks in a row; any walk that lands resets it.
    walk_failures: int = 0
    #: Search hits pointing here this check — the forced anchor's priority.
    hits: int = 0
    dirty: bool = False
    children_seen: set[str] = field(default_factory=set)

    @property
    def due(self) -> int:
        if self.observed is None:
            return max(1, self.hits)
        return max(0, self.observed - self.walked)


def load(db: Session, connection_id) -> dict[str, AnchorState]:
    rows = db.execute(
        select(XReplyAnchor).where(XReplyAnchor.social_connection_id == connection_id)
    ).scalars().all()
    return {
        row.tweet_id: AnchorState(
            tweet_id=row.tweet_id, kind=row.kind, conversation_id=row.conversation_id,
            tweet_posted_at=row.tweet_posted_at, observed=row.observed_reply_count,
            walked=row.walked_reply_count or 0, last_observed_at=row.last_observed_at,
            last_walked_at=row.last_walked_at, last_walk_status=row.last_walk_status,
            resume_cursor=row.resume_cursor, observed_at_cap=row.observed_at_cap,
            walk_failures=row.walk_failures or 0,
        )
        for row in rows
    }


def own_children(db: Session, connection_id, tweet_ids: Iterable[str]) -> dict[str, int]:
    """The user's OWN archived replies per parent — the self-thread part of a count."""
    ids = [str(t) for t in tweet_ids]
    if not ids:
        return {}
    rows = db.execute(
        select(XImportedReply.parent_post_id, func.count())
        .where(
            XImportedReply.social_connection_id == connection_id,
            XImportedReply.parent_post_id.in_(ids),
        )
        .group_by(XImportedReply.parent_post_id)
    ).all()
    return {str(parent): int(count) for parent, count in rows}


def observations(items: list[dict], kind: str, *, since: datetime) -> list[AnchorState]:
    """Anchor candidates from one timeline page's parser dicts, inside the window."""
    out: list[AnchorState] = []
    for item in items or []:
        tweet_id = str(item.get("id") or "")
        if not tweet_id or item.get("is_repost"):
            continue
        posted = parse_ts(item.get("timestamp")) or snowflake_time(tweet_id)
        if posted is None or posted < since:
            continue
        out.append(AnchorState(
            tweet_id=tweet_id, kind=kind, tweet_posted_at=posted,
            conversation_id=str(item.get("conversation_id") or tweet_id),
            observed=max(0, int(item.get("replies") or 0)),
        ))
    return out


def observe(
    db: Session, connection_id, anchors: dict[str, AnchorState],
    seen: list[AnchorState], *, now: datetime,
) -> None:
    """Fold fresh counts into the state. Mutates ``anchors``; writes nothing."""
    children = own_children(db, connection_id, (s.tweet_id for s in seen))
    for fresh in seen:
        others = max(0, (fresh.observed or 0) - children.get(fresh.tweet_id, 0))
        state = anchors.get(fresh.tweet_id)
        if state is None:
            fresh.observed, fresh.walked = others, 0
            fresh.last_observed_at, fresh.dirty = now, True
            anchors[fresh.tweet_id] = fresh
            continue
        if state.observed is not None:
            state.observed = others
            # A count that dropped lowers the baseline; it is never walked.
            state.walked = min(state.walked, others)
        state.conversation_id = state.conversation_id or fresh.conversation_id
        state.tweet_posted_at = state.tweet_posted_at or fresh.tweet_posted_at
        state.last_observed_at, state.dirty = now, True


def add_forced(
    anchors: dict[str, AnchorState], parent_id: str, *,
    conversation_id: Optional[str], now: datetime,
) -> AnchorState:
    """Force a walk of ``parent_id`` because search saw a reply the store lacks."""
    state = anchors.get(parent_id)
    if state is None:
        state = AnchorState(
            tweet_id=parent_id,
            kind="post" if conversation_id in (None, parent_id) else "reply",
            conversation_id=conversation_id, tweet_posted_at=snowflake_time(parent_id),
            last_observed_at=now,
        )
        anchors[parent_id] = state
    state.observed = None
    state.hits += 1
    state.dirty = True
    return state


def due_anchors(anchors: dict[str, AnchorState]) -> list[AnchorState]:
    """Every due anchor, biggest ``due`` first, newest tweet first on a tie."""
    due = [a for a in anchors.values() if a.due > 0]
    due.sort(
        key=lambda a: (a.due, a.tweet_posted_at.timestamp() if a.tweet_posted_at else 0.0),
        reverse=True,
    )
    return due


def credit_children(anchors: dict[str, AnchorState], child_ids: dict[str, set[str]], *, skip: str) -> None:
    """Raise ``walked`` on anchors whose replies a walk of ANOTHER anchor rendered."""
    for tweet_id, ids in child_ids.items():
        state = anchors.get(tweet_id)
        if state is None or tweet_id == skip:
            continue
        state.children_seen |= ids
        if state.observed is None:
            continue
        credited = min(state.observed, len(state.children_seen))
        if credited > state.walked:
            state.walked, state.dirty = credited, True


def stored_children(db: Session, connection_id, tweet_ids: Iterable[str]) -> dict[str, int]:
    """Other people's STORED direct replies per tweet of the user's — one grouped query.

    Tombstoned rows are left out: X no longer counts a reply it will not render.
    """
    from app.models.x_received_reply import XReceivedReply

    ids = sorted({str(t) for t in tweet_ids if t})
    if not ids:
        return {}
    rows = db.execute(
        select(XReceivedReply.parent_post_id, func.count())
        .where(
            XReceivedReply.social_connection_id == connection_id,
            XReceivedReply.parent_post_id.in_(ids),
            XReceivedReply.unavailable_at.is_(None),
        )
        .group_by(XReceivedReply.parent_post_id)
    ).all()
    return {str(parent): int(count) for parent, count in rows}


def credit_stored(db: Session, connection_id, anchors: dict[str, AnchorState]) -> int:
    """``walked = max(walked, stored direct children)``, never above ``observed``.

    Live finding 2026-09-14: an import walked a post and stored the follow-ups
    under the user's answers, but those answers only became anchors in the next
    update — at ``walked = 0`` — and 8 conversation walks re-read rows already
    held. A reply the store already holds is walked; the store is the baseline
    as much as a walk's own count is. Forced anchors (``observed`` NULL) are not
    credited: search saw a reply the store lacks. Returns anchors raised.
    """
    counted = [a for a in anchors.values() if a.observed is not None and a.walked < a.observed]
    stored = stored_children(db, connection_id, (a.tweet_id for a in counted))
    raised = 0
    for state in counted:
        credited = min(state.observed, stored.get(state.tweet_id, 0))
        if credited > state.walked:
            state.walked, state.dirty = credited, True
            raised += 1
    return raised


def mark_walked(
    state: AnchorState, *, status: str, found: int, new: int, now: datetime,
    resume_cursor: Optional[str] = None, from_cursor: bool = False,
) -> None:
    """Land one walk. ``status`` is ``complete`` | ``capped`` | ``failed``.

    ``found`` is every direct reply the walk RENDERED, ``new`` only the rows it
    genuinely inserted. A capped walk credits ``new``: an update's walk starts where
    ``resume_cursor`` says and the first pages of a re-walk render replies
    already stored, so crediting ``found`` would count them twice and mark a
    100-reply post covered after three pages (live review).

    ``resume_cursor`` is where a capped walk stopped; the next one continues
    there. A complete walk clears it (the conversation is covered), and so does
    a FAILED one — a cursor X has expired would otherwise fail for ever, and a
    head walk always works.

    A capped walk stores ``observed_at_cap`` with its cursor. ``from_cursor``
    says the walk STARTED at that cursor: it never read the head, so a complete
    landing is ``min(observed, max(walked + new, observed_at_cap))`` and both
    the cursor and ``observed_at_cap`` are cleared — see the module docstring. A
    resumed walk that caps AGAIN keeps the original ``observed_at_cap``: the
    head replies that arrived since the first cap are still unread. A forced
    anchor keeps its own rule.

    A failed walk bumps ``walk_failures``; at :data:`MAX_WALK_FAILURES` the
    anchor is ``abandoned``: ``observed = walked``, so it is covered and
    ``prune`` can delete it. Any walk that lands resets the counter.

    ``last_walked_at`` is the last walk that LANDED: a failed one fetched
    nothing, so it leaves the stamp where it was (``post.last_fetched_at`` and
    reads it; nothing on the X stream does). ``last_walk_status`` says it failed.
    """
    state.last_walk_status, state.dirty = status, True
    if status != FAILED:
        state.last_walked_at = now
    at_cap = state.observed_at_cap
    if status == FAILED:
        state.resume_cursor = state.observed_at_cap = None
        # Capped at the limit: a re-forced or re-counted abandoned anchor that
        # fails again is abandoned again at once, never after three more calls.
        state.walk_failures = min(state.walk_failures + 1, MAX_WALK_FAILURES)
        if state.walk_failures >= MAX_WALK_FAILURES:
            state.observed = state.walked
            state.last_walk_status = ABANDONED
        return
    state.walk_failures = 0
    if status == "capped":
        state.resume_cursor = resume_cursor
        if not (from_cursor and at_cap is not None):
            state.observed_at_cap = state.observed
    else:
        state.resume_cursor = state.observed_at_cap = None
    if state.observed is None:
        # A forced walk always lands its baseline — see the module docstring.
        state.observed = state.walked = max(state.walked, found)
        return
    if status == "complete" and not from_cursor:
        state.walked = state.observed
    elif status == "complete":
        state.walked = min(state.observed, max(state.walked + new, at_cap or 0))
    else:
        state.walked = min(state.observed, state.walked + new)


def save(db: Session, connection, run_id, anchors: dict[str, AnchorState]) -> int:
    """Upsert every changed anchor under the run's write fence. Returns rows written."""
    dirty = [a for a in anchors.values() if a.dirty]
    if not dirty:
        return 0
    lock_connection(db, connection)
    require_active_run(db, run_id, connection_id=connection.id)
    payload = [
        {
            "user_id": connection.user_id, "social_connection_id": connection.id,
            "tweet_id": a.tweet_id, "kind": a.kind, "conversation_id": a.conversation_id,
            "tweet_posted_at": a.tweet_posted_at, "observed_reply_count": a.observed,
            "walked_reply_count": a.walked, "last_observed_at": a.last_observed_at,
            "last_walked_at": a.last_walked_at, "last_walk_status": a.last_walk_status,
            "resume_cursor": a.resume_cursor, "observed_at_cap": a.observed_at_cap,
            "walk_failures": a.walk_failures,
        }
        for a in dirty
    ]
    stmt = pg_insert(XReplyAnchor).values(payload)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_x_reply_anchors_connection_tweet",
        set_={
            key: stmt.excluded[key]
            for key in payload[0]
            if key not in ("user_id", "social_connection_id", "tweet_id")
        },
    )
    db.execute(stmt)
    db.commit()
    for a in dirty:
        a.dirty = False
    return len(dirty)


def prune(db: Session, connection, run_id, *, now: datetime) -> int:
    """Delete COVERED or ABANDONED anchors whose tweet is older than ``PRUNE_AFTER_DAYS``.

    An anchor with work left is kept however old its tweet is: a search hit
    forced an old viral post (``observed`` NULL), or a capped walk left pages
    pending. Deleting those lost the hit outright — ``since_id`` had already
    moved past it, so no later run could ever find it again.
    An ``abandoned`` anchor is the exception: it was given up on, and a search
    hit that re-forced it since (``observed`` NULL again) is not work left either.

    A covered anchor whose last walk LANDED inside the same ``PRUNE_AFTER_DAYS``
    is kept too, however old its tweet: it is the only record that the thread was
    walked. A walk of a named post reached an older post on purpose
    (the retired targeted walk); deleting its fresh anchor at
    the end of the next stream run made ``post_block`` say the thread was never
    fetched (``observed_replies`` null, ``may_have_more`` true) and
    ``needs_walk`` re-walk it on every read past the cooldown. What
    goes is still a dead anchor: covered, and not walked for a month.
    """
    lock_connection(db, connection)
    require_active_run(db, run_id, connection_id=connection.id)
    cutoff = now - timedelta(days=PRUNE_AFTER_DAYS)
    result = db.execute(
        delete(XReplyAnchor).where(
            XReplyAnchor.social_connection_id == connection.id,
            func.coalesce(XReplyAnchor.tweet_posted_at, XReplyAnchor.created_at) < cutoff,
            or_(
                and_(
                    XReplyAnchor.observed_reply_count.is_not(None),
                    XReplyAnchor.walked_reply_count >= XReplyAnchor.observed_reply_count,
                    or_(
                        XReplyAnchor.last_walked_at.is_(None),
                        XReplyAnchor.last_walked_at < cutoff,
                    ),
                ),
                XReplyAnchor.last_walk_status == ABANDONED,
            ),
        )
    )
    db.commit()
    return int(result.rowcount or 0)
