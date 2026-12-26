"""New feed items to Studio drafts: which item goes next, and saving its post.

**One turn at a time per user.** A feed item takes one of the user's chat
slots (``task_redis.CHAT_MAX_CONCURRENT``) for its Studio turn, never more:
an item starts only when none of the user's items is ``drafting``, and each
finished item starts the next (``tasks/feeds.finish_entry``). Per source at
most :data:`MAX_DRAFTS_PER_HOUR` items start in an hour; the rest wait, and
the source is tried again when the cap frees (``DraftStep.retry_at``).

**Credits.** ``check_credit_limit`` runs before an item is claimed. A refusal
pauses every running feed of the user (``paused_reason='credits'``) with one
notification; the poll keeps collecting items, and the first poll that finds
credits resumes the feeds — items older than :data:`STALE_AFTER` by then are
``skipped``. An account the plan suspended (over the account cap), or one on a
network the user may not use (a preview network of a non-reviewer), is no
credits case: the item drafts for the feed's other accounts, or fails
``account_suspended`` / ``network_not_available`` when none is left
(:func:`active_connection_ids`, :func:`no_account_code`).

**Saving** is ``studio_drafts.save_session_post`` (``created_via="rss"``) on
the session's first post, for every chosen account, keyed by the item's id
(``Post.idempotency_key``): a second finish of one item — a redelivered task, or
a retry after a crash between the save and the item's ``drafted`` mark — answers
the draft the first made, and only the finish that moves the item to
``drafted`` schedules and notifies. Then by ``mode``:
``draft`` leaves it in Drafts; ``queue`` saves it at the account's next free
posting slot (``queue.next_slot``, the slots other feed drafts hold counted),
still a draft; ``auto_publish`` — only when the user chose it — schedules it
through ``schedule_post`` (mode ``auto``) into a free slot at least an hour
ahead, under the same token check, pace lock and guards a composer schedule
passes, never publishing at once. A schedule refusal (a 4xx, too few
credits, no subscription) leaves the draft, marked ``not_scheduled``. A feed an
AI app or API key armed (``FeedSource.mcp_grant_id``) queues
rows bound to that grant, as a grant's repeat does; a grant that may no longer
deliver leaves the draft, marked ``app_disconnected``.

**The feed's authority holds at every insert** (:func:`_insert_rows`): each
``schedule_post`` is its own commit (a grant's feed one per account), so whose
the feed is and that it is still on and auto-publish is checked under lock
inside each insert's own transaction, never once for all. A turn-off, a grant's
stop or a removal landing between two inserts makes the next one raise, and the
rows already made are taken back (:func:`_grant_schedule`); one landing after
the last insert finds the rows queued (a stop cancels its grant's). Every read
after a commit reads the item and feed again by id and finishes quietly when
the feed was removed.

**Slots off**: a channel whose posting slots are off has no
free slot. ``queue`` then saves a plain undated draft; ``auto_publish`` with any
such channel schedules nothing and leaves the draft, marked ``slots_off``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.feed import FeedEntry, FeedSource
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.feeds import notify
from app.services.feeds import studio

logger = logging.getLogger(__name__)

MAX_DRAFTS_PER_HOUR = 3
STALE_AFTER = timedelta(hours=48)
#: A ``drafting`` item older than this lost its turn (the finish gave up or never ran).
DRAFTING_TIMEOUT = timedelta(minutes=30)
#: An auto-publish slot is at least this far ahead, so the user can still cancel.
AUTO_PUBLISH_LEAD = timedelta(hours=1)
CREATED_VIA = "rss"
#: An auto-publish draft left unscheduled because the AI app or API key that
#: armed the feed may no longer deliver (``FeedSource.mcp_grant_id``).
APP_DISCONNECTED = "app_disconnected"


class FeedOff(Exception):
    """The feed was turned off, left auto-publish or removed while its item was
    drafting: the item stays a plain draft, nothing is scheduled."""


def _feed_owner(db: Session, user: User, source_id, *, hold: bool) -> Optional[UUID]:
    """Whose rows an auto-publish feed's draft queues now: the grant that armed
    it (``FeedSource.mcp_grant_id``) or None, the user's own. Raises
    ``repeat.GrantRefused`` when that grant may no longer deliver (its stop keeps
    the feed the grant's, ``sources.stop_grant_feeds``) and :class:`FeedOff` when
    the feed is off, no longer auto-publish or gone.

    ``hold``: right before the rows are inserted, share-lock the grant, then the
    feed's row, to the commit that inserts them — a stop's order (the grant, then
    its feeds) and an arm's (``sources._claim_grant``). So a stop or a change of
    owner either landed before this read and is seen, or waits for the rows and
    then reaches them. Without ``hold``, an early read that spares the token
    check's live probes."""
    from app.services.posts.repeat import GrantRefused, hold_delivery_grant
    from app.services.publish.mcp_authorization import grant_stopped

    for _ in range(3):
        grant_id = db.query(FeedSource.mcp_grant_id).filter(FeedSource.id == source_id).scalar()
        if grant_id is not None:
            if hold:
                hold_delivery_grant(db, user, grant_id)
            elif grant_stopped(db, user_id=user.id, grant_id=grant_id):
                raise GrantRefused(str(grant_id))
        query = db.query(FeedSource.is_active, FeedSource.mode, FeedSource.mcp_grant_id).filter(
            FeedSource.id == source_id
        )
        row = (query.with_for_update(read=True) if hold else query).first()
        if row is None or not row.is_active or row.mode != "auto_publish":
            raise FeedOff(str(source_id))
        if row.mcp_grant_id == grant_id:
            return grant_id
        # Its owner changed between the two reads: read it again.
    raise FeedOff(str(source_id))


def _insert_rows(
    db: Session, user: User, source_id, owner: Optional[UUID], post_id: UUID, entries: list,
    *, mode: str = "auto", **bound,
) -> list[tuple[UUID, datetime]]:
    """The one place a feed draft's delivery rows are inserted. ``schedule_post``
    commits, so the feed's authority is held inside that same transaction: the
    grant share-locked, then the feed's row ``FOR SHARE`` (:func:`_feed_owner`),
    then the post's row — and raises unless the feed is still on, auto-publish
    and ``owner``'s (:class:`FeedOff`; ``GrantRefused`` for a stopped grant). A
    turn-off, stop or removal either committed before this read and is seen, or
    waits for this commit. ``(account, time)`` of each row made."""
    from app.services.publish.schedule import load_post_for_schedule, schedule_post

    if _feed_owner(db, user, source_id, hold=True) != owner:
        raise FeedOff(str(source_id))  # its owner changed since the rows began: none of them stand
    locked = load_post_for_schedule(db, user, post_id)
    created = schedule_post(
        db, user, locked, entries, mode=mode, created_via=CREATED_VIA, source=CREATED_VIA, **bound,
    ).created
    return [(row.social_connection_id, row.scheduled_at) for row in created]


def _feed_mode(db: Session, source_id) -> Optional[str]:
    """The feed's mode read again after a commit; None when it was removed."""
    return db.query(FeedSource.mode).filter(FeedSource.id == source_id).scalar()


@dataclass(frozen=True)
class DraftStep:
    #: ``started`` | ``idle`` (nothing to draft) | ``busy`` (retry later) |
    #: ``capped`` | ``credits`` (paused) | ``paused`` | ``failed`` (one item failed).
    status: str
    entry_id: Optional[UUID] = None
    #: True when the turn is already done (a stub): finish it now.
    finished: bool = False
    #: ``capped``: when the hourly cap lets the source start its next item.
    retry_at: Optional[datetime] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_running(source: FeedSource) -> bool:
    return bool(source.is_active) and source.paused_reason is None


def owned_connection_ids(db: Session, user_id, raw_ids) -> list[UUID]:
    """``raw_ids`` that are the user's connected accounts, in order."""
    wanted = []
    for raw in raw_ids or []:
        try:
            wanted.append(UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return []
    owned = {
        row[0]
        for row in db.query(SocialConnection.id)
        .filter(SocialConnection.user_id == user_id, SocialConnection.id.in_(wanted))
        .all()
    }
    seen, out = set(), []
    for cid in wanted:
        if cid in owned and cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def _platforms(db: Session, owned: list[UUID]) -> dict[UUID, str]:
    """Each of ``owned``'s network, in one query."""
    if not owned:
        return {}
    rows = db.query(SocialConnection.id, SocialConnection.platform).filter(SocialConnection.id.in_(owned)).all()
    return {row[0]: row[1] for row in rows}


def active_connection_ids(db: Session, user: User, owned: list[UUID]) -> list[UUID]:
    """``owned`` without the accounts the plan suspended (over the account cap) and
    those on a network the user may not use (a preview network — Instagram,
    Facebook — of a user who is no admin or app reviewer; ``network_available``),
    in order. A feed drafts only for these: such an account is refused at queue
    and publish, and its Studio turn refuses it (``network_not_available``)."""
    from app.services.networks.registry import network_available
    from app.services.plan_limits import suspended_connection_ids

    if not owned:
        return []
    suspended = suspended_connection_ids(db, user)
    platforms = _platforms(db, owned)
    return [cid for cid in owned if cid not in suspended and network_available(user, platforms.get(cid))]


def no_account_code(db: Session, user: User, owned: list[UUID]) -> str:
    """Why an item has no account to draft for (:func:`active_connection_ids` empty):
    ``no_account`` (none of the feed's accounts is connected),
    ``network_not_available`` (none is on a network the user may use) or
    ``account_suspended`` (the plan suspended the rest). Each fails the item
    quietly — never a credits pause, which would stop every feed and tell the
    user they are out of credits, nor a ``start_failed`` error."""
    from app.services.networks.registry import network_available

    if not owned:
        return "no_account"
    platforms = _platforms(db, owned)
    if not any(network_available(user, platforms.get(cid)) for cid in owned):
        return "network_not_available"
    return "account_suspended"


# --------------------------------------------------------------------------- #
# Credits pause / resume
# --------------------------------------------------------------------------- #
def has_credits(db: Session, user: User) -> bool:
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired

    try:
        studio.check_item_credits(db, user)
    except (LimitExceeded, SubscriptionRequired):
        return False
    return True


def pause_for_credits(db: Session, user: User, now: Optional[datetime] = None) -> int:
    """Pause the user's running feeds for credits, one notification. Commits."""
    now = now or _now()
    sources = (
        db.query(FeedSource)
        .filter(FeedSource.user_id == user.id, FeedSource.is_active.is_(True), FeedSource.paused_reason.is_(None))
        .with_for_update(skip_locked=True)
        .all()
    )
    for source in sources:
        source.paused_reason = "credits"
        source.paused_at = now
    db.commit()
    if sources:
        notify.feeds_paused_credits(db, user.id, sources, now)
    return len(sources)


def over_plan_ids(db: Session, user: User) -> set[UUID]:
    """The user's switched-on feeds past what the plan runs: the newest ones."""
    from app.services.plan_limits import plan_features

    db.flush()
    rows = (
        db.query(FeedSource.id)
        .filter(FeedSource.user_id == user.id, FeedSource.is_active.is_(True))
        .order_by(FeedSource.created_at, FeedSource.id)
        .all()
    )
    return {row[0] for row in rows[plan_features.cap(user, "feeds"):]}


def settle_plan(db: Session, user: User, now: Optional[datetime] = None) -> None:
    """Pause the feeds past the plan's (``paused_reason='plan'``) and wake those it has room
    for again, after a change of plan. Commits."""
    now = now or _now()
    over = over_plan_ids(db, user)
    for source in db.query(FeedSource).filter(FeedSource.user_id == user.id).with_for_update(skip_locked=True):
        if source.id in over and source.paused_reason != "plan":
            source.paused_reason, source.paused_at = "plan", now
        elif source.id not in over and source.paused_reason == "plan":
            source.paused_reason, source.paused_at = None, None
    db.commit()


def resume_after_credits(db: Session, user: User, now: Optional[datetime] = None) -> int:
    """Resume the user's credit-paused feeds when they have credits again. Commits."""
    paused = (
        db.query(FeedSource)
        .filter(FeedSource.user_id == user.id, FeedSource.paused_reason == "credits")
        .all()
    )
    if not paused or not has_credits(db, user):
        db.rollback()
        return 0
    for source in paused:
        source.paused_reason = None
        source.paused_at = None
    db.commit()
    return len(paused)


# --------------------------------------------------------------------------- #
# Picking the next item
# --------------------------------------------------------------------------- #
def _expire(db: Session, user_id, now: datetime) -> None:
    """Fail the user's lost turns and skip their stale new items. Commits."""
    user_sources = db.query(FeedSource.id).filter(FeedSource.user_id == user_id)
    db.query(FeedEntry).filter(
        FeedEntry.source_id.in_(user_sources),
        FeedEntry.status == "drafting",
        FeedEntry.updated_at < now - DRAFTING_TIMEOUT,
    ).update({"status": "failed", "error": "timeout"}, synchronize_session=False)
    db.query(FeedEntry).filter(
        FeedEntry.source_id.in_(user_sources),
        FeedEntry.status == "new",
        func.coalesce(FeedEntry.published_at, FeedEntry.created_at) < now - STALE_AFTER,
    ).update({"status": "skipped", "error": "stale"}, synchronize_session=False)
    db.commit()


def _user_drafting(db: Session, user_id) -> bool:
    return (
        db.query(FeedEntry.id)
        .join(FeedSource, FeedSource.id == FeedEntry.source_id)
        .filter(FeedSource.user_id == user_id, FeedEntry.status == "drafting")
        .first()
        is not None
    )


def _started_last_hour(db: Session, source_id, now: datetime) -> list[datetime]:
    """When each item the source started in the last hour last moved, oldest first."""
    rows = (
        db.query(FeedEntry.updated_at)
        .filter(
            FeedEntry.source_id == source_id,
            FeedEntry.status.in_(("drafting", "drafted", "failed")),
            FeedEntry.error.is_distinct_from("no_account"),
            FeedEntry.updated_at >= now - timedelta(hours=1),
        )
        .order_by(FeedEntry.updated_at.asc())
        .all()
    )
    return [row[0] for row in rows]


def cap_frees_at(db: Session, source_id, now: Optional[datetime] = None) -> Optional[datetime]:
    """When the hourly cap lets the source start its next item; None when it may now."""
    now = now or _now()
    started = _started_last_hour(db, source_id, now)
    if len(started) < MAX_DRAFTS_PER_HOUR:
        return None
    return started[len(started) - MAX_DRAFTS_PER_HOUR] + timedelta(hours=1)


#: Why a feed's ``new`` items are not being written now (``wait_state``):
#: ``off`` (the user's switch), ``failing`` (paused after failed polls; the user
#: turns it on), ``credits`` (out of credits), ``capped`` (the source started
#: :data:`MAX_DRAFTS_PER_HOUR` items in the last hour; ``until`` says when the
#: next may start), ``in_line`` (another item of the user is being written).
WAIT_REASONS = ("off", "failing", "plan", "credits", "capped", "in_line")


@dataclass(frozen=True)
class WaitState:
    reason: Optional[str] = None
    until: Optional[datetime] = None


def wait_state(db: Session, source: FeedSource, user: Optional[User] = None, *, now: Optional[datetime] = None) -> WaitState:
    """Why the source's waiting items wait (:data:`WAIT_REASONS`), read from its
    state, the hourly cap and the user's balance; an empty state when the next
    one may start now. ``user`` enables the balance check."""
    now = now or _now()
    if not source.is_active:
        return WaitState("off")
    if source.paused_reason == "failing":
        return WaitState("failing")
    if source.paused_reason == "plan":
        return WaitState("plan")
    if source.paused_reason == "credits":
        return WaitState("credits")
    # Out of credits outranks the cap: when the cap frees, credits still block.
    if user is not None and not has_credits(db, user):
        return WaitState("credits")
    frees_at = cap_frees_at(db, source.id, now)
    if frees_at is not None:
        return WaitState("capped", frees_at)
    if _user_drafting(db, source.user_id):
        return WaitState("in_line")
    return WaitState()


def _claim_next(db: Session, source_id) -> Optional[FeedEntry]:
    """The source's oldest ``new`` item, moved to ``drafting``. Commits."""
    entry = (
        db.query(FeedEntry)
        .filter(FeedEntry.source_id == source_id, FeedEntry.status == "new")
        .order_by(func.coalesce(FeedEntry.published_at, FeedEntry.created_at), FeedEntry.created_at)
        .with_for_update(skip_locked=True)
        .first()
    )
    if entry is None:
        db.rollback()
        return None
    entry.status = "drafting"
    entry.error = None
    entry.updated_at = _now()
    db.commit()
    return entry


def _release(db: Session, entry: FeedEntry) -> None:
    """Back to ``new`` (credits or a busy slot): the next run takes it again."""
    entry.status = "new"
    entry.task_id = None
    db.commit()


def _fail(db: Session, entry: FeedEntry, code: str) -> None:
    entry.status = "failed"
    entry.error = code
    db.commit()


async def draft_next(db: Session, source_id, *, now: Optional[datetime] = None) -> DraftStep:
    """Start the Studio turn of the source's next new item, if it may start now."""
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired
    from app.services.sessions.errors import ChatAlreadyGenerating, ChatLimitReached, EditSaveInProgress
    from app.services.task_redis import CHAT_MAX_CONCURRENT, get_user_active_sessions

    now = now or _now()
    source = db.get(FeedSource, source_id)
    if source is None:
        return DraftStep("idle")
    user = db.get(User, source.user_id)
    if user is None:
        return DraftStep("idle")
    if source.paused_reason == "credits":
        resume_after_credits(db, user, now)
    settle_plan(db, user, now)  # a smaller plan since the last poll
    db.refresh(source)
    if not is_running(source):
        return DraftStep("paused")
    _expire(db, user.id, now)
    if not has_credits(db, user):
        pause_for_credits(db, user, now)
        return DraftStep("credits")
    if _user_drafting(db, user.id):
        return DraftStep("busy")
    frees_at = cap_frees_at(db, source.id, now)
    if frees_at is not None:
        return DraftStep("capped", retry_at=frees_at)
    if len(get_user_active_sessions(str(user.id))) >= CHAT_MAX_CONCURRENT:
        return DraftStep("busy")
    entry = _claim_next(db, source.id)
    if entry is None:
        return DraftStep("idle")
    owned = owned_connection_ids(db, user.id, source.connection_ids)
    accounts = active_connection_ids(db, user, owned)
    if not accounts:
        _fail(db, entry, no_account_code(db, user, owned))
        return DraftStep("failed", entry.id)
    try:
        started = await studio.start_turn(db, user, source, entry, accounts[0])
    except (LimitExceeded, SubscriptionRequired):
        db.rollback()
        _release(db, entry)
        pause_for_credits(db, user, now)
        return DraftStep("credits", entry.id)
    except (ChatLimitReached, ChatAlreadyGenerating, EditSaveInProgress):
        db.rollback()
        _release(db, entry)
        return DraftStep("busy", entry.id)
    except Exception:
        db.rollback()
        logger.error("[FEEDS] Studio turn did not start entry=%s", entry.id, exc_info=True)
        _fail(db, entry, "start_failed")
        return DraftStep("failed", entry.id)
    entry.session_id = started.session_id
    entry.task_id = started.task_id
    entry.updated_at = _now()
    db.commit()
    return DraftStep("started", entry.id, finished=started.task_id is None)


# --------------------------------------------------------------------------- #
# Saving the post
# --------------------------------------------------------------------------- #
def _feed_slot_times(db: Session, user_id, connection_id, now: datetime) -> list[datetime]:
    """Slots other feed drafts of this account already hold (a draft is no delivery,
    so the queue would hand them all the same slot)."""
    rows = (
        db.query(Post.event_date)
        .filter(
            Post.user_id == user_id,
            Post.social_connection_id == connection_id,
            Post.created_via == CREATED_VIA,
            Post.status == "draft",
            Post.event_date.isnot(None),
            Post.event_date >= now,
        )
        .all()
    )
    return [row[0] for row in rows]


def _queue_slot(db: Session, user: User, connection_id: UUID, now: datetime) -> Optional[datetime]:
    from app.services.publish.queue import SlotsOff, next_slot

    connection = db.get(SocialConnection, connection_id)
    if connection is None:
        return None
    try:
        return next_slot(db, connection, taken=_feed_slot_times(db, user.id, connection_id, now), now=now)
    except SlotsOff:
        return None  # slots off: a plain undated draft


def _grant_schedule(
    db: Session, user: User, post_id: UUID, entries: list, grant_id: UUID, source_id,
) -> list[tuple[UUID, datetime]]:
    """A grant's feed (``FeedSource.mcp_grant_id``): each account's row bound to the
    grant as a grant's repeat copy is (``repeat.grant_batches``: the preflight's
    parts and price, the grant's token version), so the publisher's grant check
    holds or skips it and the grant's revoke cancels it. Each account is its own
    commit, each under the feed's authority (:func:`_insert_rows`). All or
    nothing: a later account refused — the grant stopped, the feed turned off or
    removed meanwhile, a schedule refusal — takes back the rows an earlier one
    made."""
    from app.services.posts.repeat import grant_batches
    from app.services.publish.cancel import unschedule_post
    from app.services.publish.schedule import load_post_for_schedule

    created: list = []
    batches = grant_batches(db, user, post_id, {"auto": entries}, grant_id)
    try:
        for mode, batch, bound in batches:
            created += _insert_rows(db, user, source_id, grant_id, post_id, batch, mode=mode, **bound)
    except Exception:
        db.rollback()
        if created:
            unschedule_post(db, user, load_post_for_schedule(db, user, post_id))
            db.commit()
        raise
    return created


def _auto_schedule(
    db: Session, user: User, post_id: UUID, accounts: list[UUID], now: datetime, source_id, *, slots_off: bool = False,
) -> Optional[datetime]:
    """Schedule the saved draft into a slot an hour or more ahead (module docstring).
    The first account's time, or None when nothing was queued (``slots_off``: a
    chosen channel has its slots off). A feed an AI app or key armed queues that
    grant's rows (:func:`_grant_schedule`). ``GrantRefused`` propagates when that
    grant may no longer deliver, :class:`FeedOff` when the feed was turned off or
    removed (:func:`_feed_owner`: read first, sparing the token check's probes,
    then held inside every insert's transaction, :func:`_insert_rows`)."""
    from app.services.plan_limits import LimitExceeded, SubscriptionRequired
    from app.services.publish import account_pace_lock
    from app.services.publish.queue import SlotsOff, next_slot
    from app.services.publish.schedule import schedule_entry
    from app.services.schedule_token_check import owned_connections, verify_schedule_tokens

    _feed_owner(db, user, source_id, hold=False)
    if slots_off:
        return None
    try:
        connections = owned_connections(db, user.id, accounts)
        # TikTok's owner chooses each post's audience and sees it before it goes out: its
        # delivery stays the draft's, and does not keep the other channels from going out.
        left_to_owner = {c.id for c in connections if c.platform == "tiktok"}
        accounts = [account for account in accounts if account not in left_to_owner]
        verify_schedule_tokens(db, [c for c in connections if c.id not in left_to_owner])
        entries = []
        for connection_id in sorted(accounts, key=str):
            with account_pace_lock(db, user.id, connection_id):
                connection = db.get(SocialConnection, connection_id)
                at = next_slot(db, connection, after=now + AUTO_PUBLISH_LEAD, now=now) if connection else None
                if at is not None:
                    entries.append(schedule_entry(connection_id, at))
        if not entries:
            db.rollback()
            return None
        # Whose rows these are now; the user's are one insert, a grant's one per account.
        grant_id = _feed_owner(db, user, source_id, hold=True)
        if grant_id is not None:
            created = _grant_schedule(db, user, post_id, entries, grant_id, source_id)
        else:
            created = _insert_rows(db, user, source_id, None, post_id, entries)
    except (HTTPException, LimitExceeded, SubscriptionRequired, SlotsOff) as exc:
        # Credits the turn just spent are a LimitExceeded (CreditShortfall), not a 4xx.
        db.rollback()
        logger.info(
            "[FEEDS] auto-publish schedule refused post=%s status=%s reason=%s",
            post_id, getattr(exc, "status_code", None), type(exc).__name__,
        )
        return None
    by_account = dict(created)
    return by_account.get(accounts[0]) or next(iter(by_account.values()), None)


def _turn_running(user_id, session_id: str, task_id: str) -> bool:
    """The item's turn is still writing: its task holds the session, or a rescue of
    it is still flushing its drafts.

    A turn whose worker was killed (SIGKILL, an OOM) leaves its task id on the
    session until someone reads its status. The chat window's poll does
    (``sessions/tasks.task_status``: Celery's FAILURE, or a STARTED task whose
    heartbeat stopped, reclaims it and queues the orphan rescue); a feed turn has no
    window, so its finish reads it the same way — else the item waited out
    ``FINISH_MAX_TRIES`` (~13 min) and, its finish chain lost too, ``DRAFTING_TIMEOUT``.
    The agent task stays at-most-once: it is never redelivered (a second run would
    write and bill the post twice)."""
    from app.services.sessions.tasks import task_status
    from app.services.task_redis import get_session_task, is_rescue_pending

    if get_session_task(session_id) == task_id and task_status(user_id, session_id).status == "processing":
        return True
    return is_rescue_pending(session_id)


async def finish_entry(db: Session, entry_id, *, now: Optional[datetime] = None) -> str:
    """Save a finished turn's post. ``running`` (ask again later) | ``done`` | ``failed``."""
    from app.services.post_variants import TARGET_KEY
    from app.services.studio_drafts import save_session_post

    now = now or _now()
    entry = db.get(FeedEntry, entry_id)
    if entry is None or entry.status != "drafting":
        return "done"
    source = db.get(FeedSource, entry.source_id)
    if entry.task_id and source is not None and _turn_running(source.user_id, entry.session_id, entry.task_id):
        return "running"
    user = db.get(User, source.user_id) if source else None
    if source is None or user is None or not entry.session_id:
        _fail(db, entry, "no_post")
        return "failed"
    session_id, user_id = entry.session_id, user.id
    db.commit()
    posts = await studio.session_posts(user_id, session_id)
    if not posts:
        db.refresh(entry)
        _fail(db, entry, "no_post")
        return "failed"

    entry = db.query(FeedEntry).filter(FeedEntry.id == entry_id).with_for_update().first()
    if entry is None or entry.status != "drafting":
        db.rollback()
        return "done"
    source = db.get(FeedSource, entry.source_id)
    source_id = entry.source_id
    owned = owned_connection_ids(db, user.id, source.connection_ids)
    accounts = active_connection_ids(db, user, owned)
    if owned and not accounts:
        # Every account was suspended (or its network closed) while the turn ran.
        _fail(db, entry, no_account_code(db, user, owned))
        return "failed"
    session_post = dict(posts[0])
    if accounts:
        session_post["social_connection_id"] = str(accounts[0])
        settings_by_account = dict(session_post.get("per_connection_settings") or {})
        for extra in accounts[1:]:
            settings_by_account.setdefault(str(extra), {})[TARGET_KEY] = True
        session_post["per_connection_settings"] = settings_by_account
    placement = _queue_slot(db, user, accounts[0], now) if source.mode == "queue" and accounts else None
    try:
        saved = save_session_post(
            db, user, {"social_connection_id": session_post["social_connection_id"]}, session_post,
            created_via=CREATED_VIA, placement_at=placement, session_id=session_id,
            idempotency_key=entry.id,
        )
    except HTTPException as exc:
        db.rollback()
        logger.info("[FEEDS] save refused entry=%s status=%s", entry_id, exc.status_code)
        entry = db.get(FeedEntry, entry_id)
        _fail(db, entry, "save_refused")
        return "failed"
    post_id = saved.post.id
    # The save committed, so the row lock above is gone: take it again and let
    # only the finish that still finds the item drafting go on.
    entry = db.query(FeedEntry).filter(FeedEntry.id == entry_id).with_for_update().first()
    if entry is None or entry.status != "drafting":
        db.rollback()
        return "done"
    entry.status, entry.post_id, entry.error = "drafted", post_id, None
    db.commit()
    # Every read below follows a commit: the feed and its item by id again, as
    # either may have been removed meanwhile (the draft stays).
    mode = _feed_mode(db, source_id)
    if mode is None:
        return "done"

    placed, at = ("slot", placement) if placement else ("draft", None)
    if mode == "auto_publish" and accounts:
        from app.services.publish.queue import SLOTS_OFF, slots_off_ids

        from app.services.loop_safe_locks import run_off_loop
        from app.services.posts.repeat import GrantRefused

        off = bool(slots_off_ids(db, accounts))
        scheduled_at, refused = None, None
        try:
            # Off the loop, as a sync route runs it: the token check runs its
            # live probes on a private loop (``run_coroutine_blocking``), which
            # refuses to start inside this one.
            scheduled_at = await run_off_loop(
                _auto_schedule, db, user, post_id, accounts, now, source_id, slots_off=off,
            )
            refused = None if scheduled_at is not None else (SLOTS_OFF if off else "not_scheduled")
        except GrantRefused:
            # The app or key that armed it was disconnected or lost its publish
            # scope (its stop turns the feed off and keeps it the grant's).
            db.rollback()
            refused = APP_DISCONNECTED
        except FeedOff:
            db.rollback()  # turned off while drafting: a plain draft, no mark
        if scheduled_at is not None:
            placed, at = "scheduled", scheduled_at
        elif refused:
            # A bulk write: an item removed with its feed meanwhile matches none.
            db.query(FeedEntry).filter(FeedEntry.id == entry_id).update(
                {FeedEntry.error: refused}, synchronize_session=False,
            )
            db.commit()
    entry = db.get(FeedEntry, entry_id)
    source = db.get(FeedSource, source_id)
    if entry is None or source is None:  # the feed was removed meanwhile, its items with it
        return "done"
    notify.feed_draft(db, source, entry, post_id, placed=placed, at=at)
    return "done"


def due_source_ids(db: Session, now: datetime, limit: int) -> list[UUID]:
    """Sources due a poll: on, not paused for failing (one paused by the plan is asked again), ``next_poll_at`` reached."""
    rows = (
        db.query(FeedSource.id)
        .filter(
            FeedSource.is_active.is_(True),
            or_(FeedSource.paused_reason.is_(None), FeedSource.paused_reason.in_(("credits", "plan"))),
            or_(FeedSource.next_poll_at.is_(None), FeedSource.next_poll_at <= now),
        )
        .order_by(FeedSource.next_poll_at.asc().nullsfirst())
        .limit(limit)
        .all()
    )
    return [row[0] for row in rows]


# --------------------------------------------------------------------------- #
# Lost turns
# --------------------------------------------------------------------------- #
#: A ``drafting`` item this old is asked by the reaper whether its turn ended: past
#: a typical turn, so a live finish chain normally got there first.
REAP_AFTER = timedelta(minutes=2)
#: A ``drafting`` item whose turn still reads running this long after it started
#: lost it: past the agent task's 600 s hard limit and the finish chain's own
#: ``FINISH_MAX_TRIES`` × ``FINISH_POLL_S`` (~13.3 min), so no live chain is cut short.
TURN_LOST_AFTER = timedelta(minutes=15)


def reapable_entry_ids(db: Session, now: datetime, limit: int) -> list[UUID]:
    """``drafting`` items older than :data:`REAP_AFTER`, the oldest first."""
    rows = (
        db.query(FeedEntry.id)
        .filter(FeedEntry.status == "drafting", FeedEntry.updated_at < now - REAP_AFTER)
        .order_by(FeedEntry.updated_at.asc())
        .limit(limit)
        .all()
    )
    return [row[0] for row in rows]


async def reap_entry(db: Session, entry_id, *, now: Optional[datetime] = None) -> str:
    """Finish an item whose finish chain may be lost (its worker killed or restarted
    mid-chain): the post is saved if its turn wrote one (:func:`finish_entry`, safe
    beside a live chain: the save is keyed by the item), a turn still running past
    :data:`TURN_LOST_AFTER` fails ``timeout``. ``running`` | ``done`` | ``failed``."""
    now = now or _now()
    outcome = await finish_entry(db, entry_id, now=now)
    if outcome != "running":
        return outcome
    entry = db.get(FeedEntry, entry_id)
    if entry is None or entry.status != "drafting":
        return "done"
    if entry.updated_at is not None and entry.updated_at >= now - TURN_LOST_AFTER:
        return "running"
    logger.warning("[FEEDS] lost turn failed entry=%s task=%s", entry.id, entry.task_id)
    _fail(db, entry, "timeout")
    return "failed"
