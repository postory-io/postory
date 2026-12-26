"""How often one X account may be posted to — the per-account pace.

X restricts or bans accounts that post too often, and the per-USER caps in
``mcp/ratelimit.py`` cannot see that: they allowed five posts in one minute to
one account. So every AI-app publish and schedule is held to three rules per
account, a hard block with no override:

* **at least ``mcp_account_min_gap_minutes`` (10) between any two posts** —
  ``posting_too_often``;
* **at most ``mcp_account_daily_cap`` (30) in any rolling 24 hours** —
  ``daily_post_limit``. A future schedule is checked against the posts on both
  sides of it, not only the ones before it;
* **no identical text on the account within 24 hours** — ``duplicate_content``.
  X treats repeated identical posts as spam, and ``allow_republish`` does not
  override it inside that window.

**What counts is every Postory delivery to the account**, from the web app or an
AI app alike; only the AI-app surface is refused (the web keeps its own rules).
A thread is one post. The two delivery tables never describe the same send: the
scheduled publisher writes no ``publish_tasks`` row (``tasks/publisher/
scheduled.py``), and a direct publish writes no ``scheduled_posts`` row, so the
instants are a plain union.

**Replies are a separate lane and are NOT counted here.** A delivery whose post
carries a ``reply_to_platform_post_id`` arrives as an :class:`Instant` with
``is_reply`` set, and the gap and the daily cap above skip those instants; the
reply budget is ``publish/reply_pacing.py``'s own
(``mcp_account_reply_min_gap_seconds``, ``mcp_account_reply_daily_cap``).

**The duplicate-text rule is the one place the two lanes are NOT separate.**
Its scan reads every instant on the account, reply or post alike, because X
judges the timeline and not the category: "great post!" fifty times is what it
punishes, however each one was addressed. That asymmetry is deliberate — the
gap and the cap split, the duplicate rule does not.

Nothing here raises an MCP error or knows the wire: ``mcp/pace_ops.py`` maps
:class:`PaceRefused` onto the tool vocabulary. The decisive check runs under
``locks.account_pace_lock`` — ``delivery_lock`` is per post, and two schedules of
different posts on one account would both pass without it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Sequence

from sqlalchemy import and_, func, or_

#: One rolling day.
DAY = timedelta(hours=24)
#: How far past the latest conflict the next-slot search loads rows at a time.
_LOOKAHEAD = timedelta(days=3)
#: Bounds on the next-slot search. Each step jumps past at least one conflict,
#: and an account holds at most a few dozen counted rows around any instant.
_SEARCH_STEPS = 200
_RELOADS = 5

#: ``scheduled_posts`` statuses that will (or may) still go out.
_SP_ACTIVE = ("pending", "publishing", "reminded")
#: ``publish_tasks`` statuses that are queued or in flight.
_PT_ACTIVE = ("pending", "publishing")

_RISK = "{name} can restrict or ban accounts that post this often"


@dataclass(frozen=True)
class Instant:
    """One counted post on the account."""

    at: datetime
    post_id: object
    #: ``normalize_text`` of the copy; ``""`` when unknown or media-only.
    text: str = ""
    #: Already on X (a success, or a thread with parts out). An undelivered row
    #: of the post being checked is left out; a delivered one never is.
    delivered: bool = False
    #: The post carries a reply target, so this delivery is on the REPLY budget
    #: (``publish/reply_pacing.py``) and off the post gap and cap. The
    #: duplicate-text rule still sees it — see the module docstring.
    is_reply: bool = False


@dataclass(frozen=True)
class PaceVerdict:
    """A passing check, with what the ``cost`` block shows."""

    #: The busiest 24-hour window around ``at``, this post included.
    posts_in_window: int
    #: The earliest time a FURTHER post to this account would pass, once this
    #: one is on the books.
    next_allowed_at: datetime


class PaceRefused(Exception):
    """This account may not take a post at that time."""

    def __init__(self, code: str, message: str, next_allowed_at: datetime) -> None:
        self.code = code
        self.message = message
        self.next_allowed_at = next_allowed_at
        super().__init__(message)


def min_gap() -> timedelta:
    from app.config import settings

    return timedelta(minutes=int(settings.mcp_account_min_gap_minutes))


def daily_cap() -> int:
    from app.config import settings

    return int(settings.mcp_account_daily_cap)


def normalize_text(parts: Iterable[str]) -> str:
    """The copy as X's duplicate rule sees it: case and spacing ignored."""
    joined = "\n".join(part for part in parts if isinstance(part, str) and part)
    return re.sub(r"\s+", " ", joined).strip().casefold()


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _snapshot_texts(snapshot) -> Optional[list[str]]:
    if not isinstance(snapshot, list) or not snapshot:
        return None
    return [
        (part.get("text") or "") if isinstance(part, dict) else "" for part in snapshot
    ]


def account_delivery_instants(
    db, connection_id, start: datetime, end: datetime, *, exclude_post_id=None
) -> list[Instant]:
    """Every counted post on ``connection_id`` between ``start`` and ``end``.

    ``scheduled_posts``: queued/in-flight/reminded rows at ``scheduled_at``,
    ``published`` at ``published_at`` (or ``scheduled_at``), and a ``failed``
    thread with parts out. ``publish_tasks``: ``success`` at ``completed_at``
    (or ``created_at``), queued or in flight at ``created_at``, and a failed
    thread with parts out. Cancelled, skipped and failed-with-nothing-out rows
    never count. Auto-plug replies count on the reply budget at their send.

    Each row carries whether its post is a reply (``Instant.is_reply``), read
    from an outer join on the ``post_id`` both queries already select — one
    join, no extra round trip.

    ``exclude_post_id``: one post id, or a set of them (a batch re-time leaves
    out every row it moves); their undelivered rows are dropped.
    """
    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.post_variants import effective_post_parts

    is_reply = Post.reply_to_platform_post_id.isnot(None)
    sp_at = func.coalesce(ScheduledPost.published_at, ScheduledPost.scheduled_at)
    sp_rows = (
        db.query(
            ScheduledPost.post_id,
            ScheduledPost.status,
            sp_at,
            ScheduledPost.resolved_parts,
            is_reply,
        )
        .outerjoin(Post, Post.id == ScheduledPost.post_id)
        .filter(
            ScheduledPost.social_connection_id == connection_id,
            sp_at >= start,
            sp_at <= end,
            or_(
                ScheduledPost.status.in_(_SP_ACTIVE + ("published",)),
                and_(ScheduledPost.status == "failed", ScheduledPost.published_part_count > 0),
            ),
        )
        .all()
    )
    pt_at = func.coalesce(PublishTask.completed_at, PublishTask.created_at)
    pt_rows = (
        db.query(
            PublishTask.post_id,
            PublishTask.status,
            pt_at,
            PublishTask.resolved_parts,
            is_reply,
        )
        .outerjoin(Post, Post.id == PublishTask.post_id)
        .filter(
            PublishTask.social_connection_id == connection_id,
            pt_at >= start,
            pt_at <= end,
            or_(
                PublishTask.status.in_(_PT_ACTIVE + ("success",)),
                and_(PublishTask.status == "failed", PublishTask.published_part_count > 0),
            ),
        )
        .all()
    )

    # A web schedule has no snapshot until it publishes: its copy is the draft's
    # version for this account. One query for every such post.
    missing = {row[0] for row in sp_rows if _snapshot_texts(row[3]) is None}
    posts = (
        {post.id: post for post in db.query(Post).filter(Post.id.in_(missing)).all()}
        if missing
        else {}
    )

    excluded = exclude_post_id if isinstance(exclude_post_id, (set, frozenset)) else {exclude_post_id}
    out: list[Instant] = []
    for post_id, status, at, snapshot, reply in sp_rows:
        delivered = status not in _SP_ACTIVE
        if post_id in excluded and not delivered:
            continue
        texts = _snapshot_texts(snapshot)
        if texts is None and post_id in posts:
            texts = effective_post_parts(posts[post_id], connection_id)
        out.append(
            Instant(_utc(at), post_id, normalize_text(texts or []), delivered, bool(reply))
        )
    for post_id, status, at, snapshot, reply in pt_rows:
        delivered = status not in _PT_ACTIVE
        if post_id in excluded and not delivered:
            continue
        texts = _snapshot_texts(snapshot) or []
        out.append(
            Instant(_utc(at), post_id, normalize_text(texts), delivered, bool(reply))
        )
    out.extend(_plug_reply_instants(db, connection_id, start, end))
    return out


def _plug_reply_instants(db, connection_id, start: datetime, end: datetime) -> list[Instant]:
    """Auto-plug replies sent, or maybe sent, from the account:
    on the reply budget at ``reply_sent_at``, the plug's reply as their copy."""
    from app.models.post import Post
    from app.models.post_plug_run import ACTION_DONE, ACTION_SENDING, ACTION_UNKNOWN, PostPlugRun

    rows = (
        db.query(PostPlugRun.post_id, PostPlugRun.reply_sent_at, Post.plug_reply)
        .outerjoin(Post, Post.id == PostPlugRun.post_id)
        .filter(
            PostPlugRun.social_connection_id == connection_id,
            PostPlugRun.reply_sent_at >= start,
            PostPlugRun.reply_sent_at <= end,
            PostPlugRun.reply_status.in_((ACTION_SENDING, ACTION_DONE, ACTION_UNKNOWN)),
        )
        .all()
    )
    return [
        Instant(_utc(at), post_id, normalize_text([text or ""]), True, True)
        for post_id, at, text in rows
    ]


def window_counts(instants: Sequence[Instant], at: datetime) -> list[tuple[datetime, int]]:
    """``(start, posts)`` for every 24-hour window ``[start, start+24h)`` that
    holds ``at``, the candidate not counted. The busiest such window always
    starts at a counted instant or at ``at`` itself, so those are the starts.

    Public so ``publish/reply_pacing.py`` can measure its own lane the same
    way; pass it the instants that lane counts.
    """
    starts = {i.at for i in instants if at - DAY < i.at <= at} | {at}
    return [
        (start, sum(1 for i in instants if start <= i.at < start + DAY))
        for start in sorted(starts)
    ]


def busiest_window(instants: Sequence[Instant], at: datetime) -> int:
    """Posts in the busiest 24-hour window holding ``at``, ``at`` NOT counted.

    What a daily cap is measured against, over whichever instants the caller
    counts. Replies are no longer one of them: they have their own cap in
    ``publish/reply_pacing.py``, counted BESIDE this 30 rather than inside it,
    over the ``is_reply`` instants this 30 now skips. Nothing here decides
    which lane it is given — the caller filters.
    """
    return max((posts for _start, posts in window_counts(instants, at)), default=0)


def _conflict(instants, at, text, gap, cap, counted=None) -> Optional[tuple[str, datetime]]:
    """The first rule ``at`` breaks and the earliest time that could cure it.

    Each cure is safe to jump to: every time between ``at`` and it breaks the
    same rule against the same rows, so the search never skips a valid slot.

    ``counted`` is the lane the gap and the cap measure — the post instants,
    or the reply ones. The duplicate scan deliberately keeps reading
    ``instants``, every delivery on the account (module docstring).
    """
    if counted is None:
        counted = instants
    if text:
        same = [i.at for i in instants if i.text == text and abs(i.at - at) < DAY]
        if same:
            return "duplicate_content", max(same) + DAY
    close = [i.at for i in counted if abs(i.at - at) < gap]
    if close:
        return "posting_too_often", max(close) + gap
    over = [start for start, posts in window_counts(counted, at) if posts + 1 > cap]
    if over:
        return "daily_post_limit", min(over) + DAY
    return None


def earliest(
    load,
    at: datetime,
    text: str,
    gap: timedelta,
    cap: int,
    *,
    counts=None,
) -> tuple[Optional[str], datetime, list]:
    """``(first code at at, earliest passing time >= at, rows used)``.

    ``counts`` is a predicate picking the lane the gap and the cap measure;
    ``None`` counts every instant. The duplicate scan always sees all of them.
    The rows returned are the whole load, unfiltered. Public so
    ``publish/reply_pacing.py`` runs this same search over the reply lane.
    """
    def lane(rows: list) -> list:
        return rows if counts is None else [i for i in rows if counts(i)]

    end = at + _LOOKAHEAD
    instants = load(end)
    counted = lane(instants)
    first = None
    t = at
    for _ in range(_RELOADS):
        for _step in range(_SEARCH_STEPS):
            found = _conflict(instants, t, text, gap, cap, counted)
            if found is None:
                break
            first = first or found[0]
            t = found[1]
        if t + DAY <= end:
            break
        end = t + _LOOKAHEAD
        instants = load(end)
        counted = lane(instants)
    return first, t, instants


def is_post(instant: Instant) -> bool:
    """The post lane: every delivery that is not a reply."""
    return not instant.is_reply


def _message(
    code: str, handle: Optional[str], gap: timedelta, cap: int, slot: datetime,
    platform: Optional[str] = "x",
) -> str:
    # The account's own network, never "X" for a Bluesky or Threads account
    # (11-19: a Bluesky refusal said "X can restrict or ban accounts…").
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "x")
    name = provider.network_name if provider is not None else (platform or "").title()
    risk = _RISK.format(name=name)
    who = f"@{handle}" if handle else f"This {name} account"
    when = slot.astimezone(timezone.utc).isoformat()
    minutes = int(gap.total_seconds() // 60)
    if code == "duplicate_content":
        return (
            f"{who} already has a Postory post with the same text within 24 hours. "
            f"{name} treats repeated identical posts as spam and can restrict or ban the "
            f"account. Change the text, or post it at {when} or later."
        )
    if code == "posting_too_often":
        return (
            f"{who} already has a Postory post less than {minutes} minutes from that "
            f"time. {risk}, so posts from AI apps and the API stay at least {minutes} "
            f"minutes apart on one account. The next free slot is {when}."
        )
    return (
        f"{who} would have more than {cap} Postory posts in 24 hours. {risk}, so "
        f"AI apps and the API post at most {cap} times per account in any 24 hours. "
        f"The next free slot is {when}."
    )


def check_account_pace(
    db,
    connection,
    at: datetime,
    *,
    texts: Sequence[str] = (),
    exclude_post_id=None,
    extra: Sequence[Instant] = (),
) -> PaceVerdict:
    """Raise :class:`PaceRefused` unless ``connection`` may take a post at ``at``.

    ``texts`` is the candidate's copy (for the duplicate rule); ``extra`` are
    posts not yet in the database that must count — the earlier items of one
    bulk schedule. Rows of ``exclude_post_id`` that have not gone out are left
    out, so re-checking a post never clashes with its own queued row.

    **The gap and the cap see the post lane only** — a reply instant does not
    move this verdict, and its own budget is ``check_reply_pace``'s. The
    duplicate scan still sees every delivery on the account (module docstring).
    """
    at = _utc(at)
    gap, cap = min_gap(), daily_cap()
    text = normalize_text(texts)
    extra = [
        Instant(_utc(i.at), i.post_id, i.text, i.delivered, i.is_reply) for i in extra
    ]

    def load(end: datetime) -> list[Instant]:
        rows = account_delivery_instants(
            db, connection.id, at - DAY, end, exclude_post_id=exclude_post_id
        )
        return rows + extra

    first, slot, instants = earliest(load, at, text, gap, cap, counts=is_post)
    if first is not None:
        raise PaceRefused(
            first, _message(first, connection.platform_username, gap, cap, slot, connection.platform), slot
        )
    counted = [i for i in instants if is_post(i)]
    busiest = max(posts for _start, posts in window_counts(counted, at)) + 1
    candidate = Instant(at, None, "", False)
    _none, after, _rows = earliest(
        lambda end: load(end) + [candidate], at, "", gap, cap, counts=is_post
    )
    return PaceVerdict(posts_in_window=busiest, next_allowed_at=after)


__all__ = [
    "DAY",
    "Instant",
    "PaceRefused",
    "PaceVerdict",
    "account_delivery_instants",
    "busiest_window",
    "check_account_pace",
    "daily_cap",
    "earliest",
    "is_post",
    "min_gap",
    "normalize_text",
    "window_counts",
]
