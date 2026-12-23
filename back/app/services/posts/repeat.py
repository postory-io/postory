"""Repeating posts — a new Post per occurrence.

A series is its **origin**: a scheduled or published post with
``repeat_interval`` set from the web, MCP's ``set_repeat`` or ``/api/v1``.
Its occurrences fall at ``anchor + k × interval`` (k ≥ 1), the anchor being the
origin's own delivery time; each one becomes a fresh copy of the origin —
parts, per-part delays, per-account settings, first comment, media, labels — scheduled
through ``publish/schedule.schedule_post`` for the origin's accounts, each at
the same offset from the anchor as on the origin, in the same mode. Rows of one
post are not unique per account, so a repeat cannot be more rows on the origin.

The beat (``tasks/repeat_posts.py``) calls :func:`spawn_due` every 5 minutes.
An occurrence is made once it is within :data:`SPAWN_HORIZON`; the origin row
is taken ``FOR UPDATE SKIP LOCKED``, ``repeat_last_spawned_at`` moves to the
occurrence in the copy's own transaction, and the partial unique index on
``(repeat_source_id, repeat_occurrence_at)`` refuses a second copy of one
occurrence. Missed occurrences are skipped, never back-filled. A copy that
could not be scheduled stays a draft in the calendar, and the series pauses
until the user schedules or deletes it, so a broken account does not pile up
one draft per interval; so does a copy whose media did not all copy (never a
text-only publish of a post with attachments). The origin's media is kept past
its retention window while the series runs (``media_cleanup``). Clearing the
interval (or deleting the origin) stops future copies; copies already made stay.

A network whose registry entry does not take ``repeat`` (YouTube: the same video again is its
"repetitive content") is in no series: :func:`set_repeat` refuses a post with a delivery there,
:func:`refuse_in_series` such an account on a series, and a row that got there anyway is skipped.

X refuses a post identical to a recent one of the same account and publishes no
window for it, so a series with an X account always answers the structured
warning :data:`WARNING_X_DUPLICATE` — never a match on X's error text.

A series an AI app or API key set keeps its grant (``posts.repeat_mcp_grant_id``)
as a delivery that app queued does: each copy's auto-publish rows carry the
grant, bound to the copy checked at spawn as an MCP schedule is
(``mcp_authorization.mcp_delivery_denial``), so a pause, AI publishing off or a
revoke holds or cancels them; a copy is not made while the grant is refused;
revoking it or its publish scope stops the series (:func:`stop_grant_series`,
from ``publish/mcp_cancel``). The user setting or stopping it in the web app
takes it over (the grant is cleared).
"""

from __future__ import annotations

import copy as _copy
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Sequence
from uuid import UUID, uuid4

from dateutil.relativedelta import relativedelta
from fastapi import HTTPException, status
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, lazyload, load_only, object_session

from app.models.mcp_oauth import McpOAuthGrant
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.scheduled_post import LATEST_SCHEDULED_AT
from app.services import publish_failure_codes as failure_codes
from app.services.cloud_accounts import on_cloud
from app.services.coded_http_error import CodedHTTPException

logger = logging.getLogger(__name__)

#: The intervals a series may take. ``1m`` is a calendar month from the anchor.
INTERVALS: tuple[str, ...] = ("1d", "3d", "1w", "2w", "1m")
_STEP: dict[str, relativedelta] = {
    "1d": relativedelta(days=1),
    "3d": relativedelta(days=3),
    "1w": relativedelta(weeks=1),
    "2w": relativedelta(weeks=2),
    "1m": relativedelta(months=1),
}

#: How far ahead a copy is made: a copy exists (and can be edited or cancelled)
#: up to a day before it goes out.
SPAWN_HORIZON = timedelta(hours=24)
#: An occurrence closer than this is skipped — the schedule must stay
#: cancellable (the same floor as an AI app's ``MCP_MIN_LEAD``).
MIN_LEAD = timedelta(minutes=2)

#: The origin's delivery rows that define the series' accounts and anchor.
#: A cancelled or skipped row is an account the user took off the post — but for one
#: Publish now replaced (``publish/takeover``): sent early, it stays in the series.
SERIES_ROW_STATUSES = ("pending", "publishing", "reminded", "published", "failed")


def _series_rows():
    return or_(
        ScheduledPost.status.in_(SERIES_ROW_STATUSES),
        and_(ScheduledPost.status == "cancelled", ScheduledPost.failure_code == failure_codes.PUBLISHED_NOW),
    )


#: Provenance of a copy, on the post and on its delivery rows.
CREATED_VIA_REPEAT = "repeat"

WARNING_X_DUPLICATE = "x_duplicate_content"

#: ``set_repeat``'s refusals, as codes (the sentence stays the web's ``detail``).
#: A copy of a series (fields: ``source_post_id``), a reply, a post with no
#: delivery to start from, an end in the past, an end before the first copy
#: (fields: ``first_occurrence_at``), accounts here and on Postory Cloud together.
SERIES_COPY = "repeat_series_copy"
REPLY_POST = "repeat_reply"
MIXED_ACCOUNTS = "repeat_mixed_accounts"
NOT_SCHEDULED = "repeat_not_scheduled"
UNTIL_PAST = "repeat_until_past"
UNTIL_BEFORE_FIRST = "repeat_until_before_first"


@dataclass
class RepeatWarning:
    code: str
    connection_ids: list[UUID]


@dataclass
class RepeatState:
    post_id: UUID
    interval: Optional[str]
    until: Optional[datetime]
    next_occurrence_at: Optional[datetime]
    #: Set when this post is one occurrence of a series: its origin.
    source_post_id: Optional[UUID]
    warnings: list[RepeatWarning] = field(default_factory=list)


@dataclass(frozen=True)
class _Account:
    connection_id: UUID
    offset: timedelta
    mode: str
    platform: Optional[str]
    #: Connected on Postory Cloud: the cloud makes this series' copies.
    cloud: bool = False


# --------------------------------------------------------------------------- #
# time
# --------------------------------------------------------------------------- #
def _utc(at: datetime) -> datetime:
    return at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at


def next_occurrence(anchor: datetime, interval: str, *, after: datetime) -> Optional[datetime]:
    """The first ``anchor + k × interval`` (k ≥ 1) strictly after ``after``, or
    None when it would fall past year 9999 (the series has no next copy).

    Counted from the anchor every time, so a monthly series on the 31st does not
    drift to the 28th after February.
    """
    anchor, after = _utc(anchor), _utc(after)
    step = _STEP[interval]
    k = 1
    try:
        if interval != "1m":  # a fixed length: jump straight to the right k
            length = anchor + step - anchor
            if after > anchor:
                k = max(1, int((after - anchor) / length))
        while anchor + step * k <= after:
            k += 1
        return anchor + step * k
    except (OverflowError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# the series
# --------------------------------------------------------------------------- #
def takes_repeat(platform: Optional[str]) -> bool:
    """Whether the network takes a repeating post (its registry entry; a platform off it as before)."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider is None or provider.capabilities.repeat == "available"


def refuse_in_series(post: Post, connections: Iterable[SocialConnection]) -> None:
    """422 ``capability_unsupported`` for an account that may not join ``post``'s series."""
    from app.services.networks.capability_gate import capability_refusal

    if post.repeat_interval is None:
        return
    connections = list(connections)
    for connection in connections:
        if not takes_repeat(connection.platform):
            raise capability_refusal(connection, "repeat")
    db = object_session(post)
    if db is not None:
        _refuse_mixed(
            {on_cloud(connection) for connection in connections}
            | {account.cloud for account in _series_accounts(db, post)[1]})


def _refuse_mixed(sides: set[bool]) -> None:
    """One side makes a series' copies, so its accounts are all here or all on Postory Cloud."""
    if len(sides) > 1:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "A repeating post goes out either from accounts connected here or from accounts on Postory Cloud, "
            "not both. Make a post for each.",
            code=MIXED_ACCOUNTS,
        )


def _refuse_unrepeatable(db: Session, post: Post) -> None:
    """The same refusal for a series whose post has a delivery on such an account."""
    from app.services.networks.capability_gate import capability_refusal

    connections = (
        db.query(SocialConnection)
        .join(ScheduledPost, ScheduledPost.social_connection_id == SocialConnection.id)
        .filter(ScheduledPost.post_id == post.id, _series_rows())
        .options(load_only(SocialConnection.id, SocialConnection.platform))
    )
    for connection in connections:
        if not takes_repeat(connection.platform):
            raise capability_refusal(connection, "repeat")


def _series_accounts(db: Session, origin: Post) -> tuple[Optional[datetime], list[_Account]]:
    """The anchor and the accounts of ``origin``'s series, from its delivery rows.

    One account per connection: its latest-timed live or delivered row.
    """
    rows = (
        db.query(ScheduledPost)
        .options(lazyload(ScheduledPost.post), lazyload(ScheduledPost.social_connection))
        .filter(
            ScheduledPost.post_id == origin.id,
            _series_rows(),
            ScheduledPost.social_connection_id.isnot(None),
        )
        .all()
    )
    latest: dict[UUID, ScheduledPost] = {}
    for row in rows:
        seen = latest.get(row.social_connection_id)
        if seen is None or _utc(row.scheduled_at) > _utc(seen.scheduled_at):
            latest[row.social_connection_id] = row
    if not latest:
        return None, []
    known = (
        db.query(SocialConnection.id, SocialConnection.platform, SocialConnection.auth_version)
        .filter(SocialConnection.id.in_(list(latest)), SocialConnection.user_id == origin.user_id)
        .all()
    )
    platforms = {row.id: row.platform for row in known}
    cloud = {row.id for row in known if on_cloud(row)}
    for cid in [cid for cid, platform in platforms.items() if not takes_repeat(platform)]:
        del platforms[cid], latest[cid]
    if not latest:
        return None, []
    anchor = min(_utc(row.scheduled_at) for row in latest.values())
    accounts = [
        _Account(cid, _utc(row.scheduled_at) - anchor, row.mode, platforms.get(cid), cid in cloud)
        for cid, row in sorted(latest.items(), key=lambda kv: (_utc(kv[1].scheduled_at), str(kv[0])))
        if cid in platforms  # an account the user no longer owns is dropped
    ]
    return anchor, accounts


def _upcoming(
    origin: Post, anchor: Optional[datetime], now: datetime, accounts: Sequence[_Account] = ()
) -> Optional[datetime]:
    """The series' next occurrence not yet copied, or None (no series, or ended).

    Ended too when any account's delivery of it (``occurrence + offset``) falls
    past the date range: a copy is made whole or not at all."""
    if origin.repeat_interval not in _STEP or anchor is None:
        return None
    after = now + MIN_LEAD
    if origin.repeat_last_spawned_at is not None:
        after = max(after, _utc(origin.repeat_last_spawned_at))
    upcoming = next_occurrence(anchor, origin.repeat_interval, after=after)
    if upcoming is None:
        return None
    if origin.repeat_until is not None and upcoming > _utc(origin.repeat_until):
        return None
    try:
        if any(_utc(upcoming + account.offset) >= LATEST_SCHEDULED_AT for account in accounts):
            return None
    except (OverflowError, ValueError):
        return None
    return upcoming


def _warnings(accounts: list[_Account]) -> list[RepeatWarning]:
    x_ids = [a.connection_id for a in accounts if a.platform == "x"]
    return [RepeatWarning(WARNING_X_DUPLICATE, x_ids)] if x_ids else []


def _owned_post(db: Session, user: User, post_id: UUID) -> Post:
    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).first()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return post


def _state(db: Session, post: Post, now: datetime) -> RepeatState:
    anchor, accounts = _series_accounts(db, post) if post.repeat_interval else (None, [])
    return RepeatState(
        post_id=post.id,
        interval=post.repeat_interval,
        until=post.repeat_until,
        next_occurrence_at=_upcoming(post, anchor, now, accounts),
        source_post_id=post.repeat_source_id,
        warnings=_warnings(accounts),
    )


def repeat_state(db: Session, user: User, post_id: UUID, *, now: Optional[datetime] = None) -> RepeatState:
    """The post's repeat: its interval, end, next occurrence and warnings."""
    return _state(db, _owned_post(db, user, post_id), now or datetime.now(timezone.utc))


def set_repeat(
    db: Session,
    user: User,
    post_id: UUID,
    interval: str,
    until: Optional[datetime],
    *,
    now: Optional[datetime] = None,
    grant_id: Optional[UUID] = None,
) -> RepeatState:
    """Make the post a series (or change one). Commits.

    ``grant_id``: the AI app or API key setting it (None: the user in the web
    app, who takes over a series an app set)."""
    now = now or datetime.now(timezone.utc)
    from app.plans import FEATURE_REPEAT_POSTS
    from app.services.plan_limits import plan_features

    plan_features.require(user, FEATURE_REPEAT_POSTS)
    post = _owned_post(db, user, post_id)
    if interval not in _STEP:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown repeat interval.")
    if post.repeat_source_id is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This post is one occurrence of a repeating series. Change the repeat on the original post.",
            code=SERIES_COPY,
            fields={"source_post_id": str(post.repeat_source_id)},
        )
    if post.reply_to_platform_post_id is not None:
        raise CodedHTTPException(status.HTTP_409_CONFLICT, "A reply cannot repeat.", code=REPLY_POST)
    _refuse_unrepeatable(db, post)
    anchor, accounts = _series_accounts(db, post)
    if anchor is None or not accounts:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "Schedule or publish this post first: a repeat starts from its time.",
            code=NOT_SCHEDULED,
        )
    _refuse_mixed({account.cloud for account in accounts})
    if until is not None and _utc(until) <= now:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "The repeat end must be in the future.", code=UNTIL_PAST,
        )
    if until is not None:
        # An end before the first copy would make a series that never repeats.
        after = now + MIN_LEAD
        if post.repeat_last_spawned_at is not None:
            after = max(after, _utc(post.repeat_last_spawned_at))
        first = next_occurrence(anchor, interval, after=after)
        if first is None or first > _utc(until):
            raise CodedHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "The repeat ends before its first copy. Choose a later end date.",
                code=UNTIL_BEFORE_FIRST,
                fields={"first_occurrence_at": first.isoformat() if first else None},
            )
    post.repeat_interval = interval
    post.repeat_until = until
    post.repeat_mcp_grant_id = grant_id
    db.commit()
    db.refresh(post)
    return RepeatState(
        post_id=post.id,
        interval=post.repeat_interval,
        until=post.repeat_until,
        next_occurrence_at=_upcoming(post, anchor, now, accounts),
        source_post_id=None,
        warnings=_warnings(accounts),
    )


def clear_repeat(db: Session, user: User, post_id: UUID, *, now: Optional[datetime] = None) -> RepeatState:
    """Stop the series: no copy is made after this; copies already made stay. Commits."""
    post = _owned_post(db, user, post_id)
    post.repeat_interval = None
    post.repeat_until = None
    post.repeat_mcp_grant_id = None
    db.commit()
    db.refresh(post)
    return _state(db, post, now or datetime.now(timezone.utc))


def stop_grant_series(db: Session, user_id: UUID, grant_id: UUID) -> int:
    """Stop every series ``grant_id`` still holds (its revoke or publish-scope
    removal): no copy is made after this; copies already made stay, and their
    rows the grant queued are cancelled with its other deliveries. No commit.

    One ``UPDATE … WHERE repeat_mcp_grant_id = grant``, never ids read
    earlier: a series the user took over meanwhile (their save clears the
    grant) is re-checked at write time and kept. A spawn holding the origin
    makes this wait, then its copy is the grant's (``spawn_one``)."""
    return (
        db.query(Post)
        .filter(Post.user_id == user_id, Post.repeat_mcp_grant_id == grant_id)
        .update(
            {Post.repeat_interval: None, Post.repeat_until: None, Post.repeat_mcp_grant_id: None},
            synchronize_session=False,
        )
    )


# --------------------------------------------------------------------------- #
# spawning
# --------------------------------------------------------------------------- #
def _paused(db: Session, origin: Post) -> bool:
    """True while the series' latest copy is a draft that never got scheduled."""
    latest = (
        db.query(Post.id, Post.status)
        .filter(Post.repeat_source_id == origin.id)
        .order_by(Post.repeat_occurrence_at.desc())
        .first()
    )
    if latest is None or latest.status != "draft":
        return False
    has_rows = db.query(ScheduledPost.id).filter(ScheduledPost.post_id == latest.id).first()
    return has_rows is None


def _make_copy(db: Session, origin: Post, occurrence: datetime, *, with_plug: bool = True) -> Post:
    """The origin's content as a fresh draft for one occurrence (added, not committed).

    ``with_plug`` False: the copy takes no Auto-plug (the app that set the
    origin's may no longer publish, and its removal has not reached the origin yet)."""
    from app.schemas.post import PartInput
    from app.services.post_labels import copy_labels

    from .ownership import load_connection
    from .parts import apply_thread_parts

    connection = load_connection(db, origin.user_id, origin.social_connection_id)
    src_segs = sorted(origin.segments, key=lambda s: s.position)
    parts = [PartInput(content=origin.content or "")]
    parts += [PartInput(content=seg.content or "") for seg in src_segs]
    copy = Post(
        id=uuid4(),
        user_id=origin.user_id,
        content=parts[0].content,
        status="draft",
        model=origin.model,
        social_connection_id=connection.id if connection else None,
        main_account_gone=origin.main_account_gone,
        topic_tag=origin.topic_tag,
        community_id=origin.community_id,
        share_with_followers=origin.share_with_followers,
        is_ghost=bool(origin.is_ghost),
        per_connection_settings=_copy.deepcopy(origin.per_connection_settings or {}),
        first_comment=origin.first_comment,
        first_comment_delay_seconds=origin.first_comment_delay_seconds,
        plug_min_likes=origin.plug_min_likes if with_plug else None,
        plug_window_minutes=origin.plug_window_minutes if with_plug else None,
        plug_reply=origin.plug_reply if with_plug else None,
        plug_repost=bool(origin.plug_repost) if with_plug else False,
        # The plug's owner rides with the plug: an app's plug stays that app's.
        plug_mcp_grant_id=origin.plug_mcp_grant_id if with_plug else None,
        event_date=occurrence,
        created_via=CREATED_VIA_REPEAT,
        repeat_source_id=origin.id,
        repeat_occurrence_at=occurrence,
    )
    db.add(copy)
    apply_thread_parts(db, copy, parts, origin.user_id)
    db.flush()
    for src_seg, dst_seg in zip(src_segs, sorted(copy.segments, key=lambda s: s.position)):
        dst_seg.delay_seconds = src_seg.delay_seconds
    # The series' labels too: a copy is filed where its origin is, like a duplicate.
    copy_labels(db, origin.id, copy.id)
    return copy


def _copy_media(db: Session, origin: Post, copy_id: UUID) -> bool:
    """Copy each part's media from the series origin.

    True only when every attachment of the origin landed on the copy:
    ``copy_post_media`` skips one whose R2 copy failed (or whose object is gone),
    and an automatic repeat must not go out without it."""
    from app.services.media import copy_post_media, get_post_media

    copy = db.query(Post).filter(Post.id == copy_id).one()
    segment_map = {
        src.id: dst.id
        for src, dst in zip(
            sorted(origin.segments, key=lambda s: s.position),
            sorted(copy.segments, key=lambda s: s.position),
        )
    }
    wanted = len(get_post_media(db, origin.id))
    copy_post_media(db, origin.id, copy.id, origin.user_id, segment_map)
    return len(get_post_media(db, copy_id)) >= wanted


def grant_batches(db: Session, user: User, copy_id: UUID, by_mode: dict, grant_id: UUID) -> list:
    """A grant's series (and a grant's feed draft, ``feeds/drafts._auto_schedule``):
    each auto-publish account its own ``schedule_post``,
    bound to the copy and price its preflight checks now — what an AI app's
    schedule stores (``mcp/schedule_ops.schedule_one``), so the publisher's
    grant check (``mcp_delivery_denial``) passes while the grant is healthy and
    refuses it once paused, revoked or switched off. A refused preflight raises
    (the copy stays a draft). Reminder rows never publish: they stay one batch."""
    from app.services.networks.registry import publish_platforms
    from app.services.publish.preflight import preflight
    from app.services.publish.schedule import load_post_for_schedule

    if not by_mode.get("auto"):
        return [(mode, entries, {}) for mode, entries in by_mode.items()]
    hold_delivery_grant(db, user, grant_id)  # before the copy's row lock: the stop's order
    version = db.query(McpOAuthGrant.token_version).filter(McpOAuthGrant.id == grant_id).scalar()
    batches = []
    for entry in by_mode.get("auto", []):
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == entry.social_connection_id, SocialConnection.user_id == user.id)
            .one()
        )
        post = load_post_for_schedule(db, user, copy_id)
        pf = preflight(
            db, user, post, connection, scheduled_at=entry.scheduled_at,
            allowed_platforms=publish_platforms(user),
        ).raise_first()
        batches.append(("auto", [entry], {
            "mcp_grant_id": grant_id,
            "confirmed_parts": pf.resolved_parts,
            "confirmed_settings": pf.confirmed_settings,
            "mcp_grant_token_version": version or 0,
        }))
    batches += [(mode, entries, {}) for mode, entries in by_mode.items() if mode != "auto"]
    return batches


class GrantRefused(Exception):
    """The series' grant may no longer deliver (revoked, its publish scope
    gone, AI publishing off): its copy gets no rows, logged as a refusal
    (``status_code``), never as a crash."""

    status_code = 409
    detail = "grant_refused"


def hold_delivery_grant(db: Session, user: User, grant_id: UUID) -> None:
    """Share-lock the series' grant to this transaction's end and raise
    :class:`GrantRefused` unless it may deliver (a pause still may: its rows
    are skipped when due). Taken before the copy's row: a revoke holds the
    grant, then writes the posts. So the rows bound to the grant are inserted
    only while it is live, and a revoke after them cancels them."""
    from app.services.publish.mcp_authorization import DENIAL_PAUSED, hold_grant

    if hold_grant(db, user_id=user.id, grant_id=grant_id) not in (None, DENIAL_PAUSED):
        raise GrantRefused(str(grant_id))


def _schedule_copy(
    db: Session, user: User, copy_id: UUID, occurrence: datetime, accounts: list[_Account],
    grant_id: Optional[UUID] = None,
) -> bool:
    """Schedule the copy for the series' accounts, one ``schedule_post`` per mode
    (a grant's series: per auto-publish account, ``grant_batches``).

    All or nothing: each ``schedule_post`` commits, so when a later mode is
    refused the rows an earlier one made are taken back (``unschedule_post``)
    and the copy is a draft with no rows — the series pauses rather than going
    on without the refused accounts. ``auto`` goes first: its token, permission
    and credit checks are the likely refusals."""
    from app.services.publish.cancel import unschedule_post
    from app.services.publish.schedule import load_post_for_schedule, schedule_entry, schedule_post

    by_mode: dict[str, list] = {}
    for account in accounts:
        by_mode.setdefault(account.mode, []).append(
            schedule_entry(account.connection_id, occurrence + account.offset)
        )
    done = False
    try:
        if grant_id is not None:
            batches = grant_batches(db, user, copy_id, by_mode, grant_id)
        else:
            batches = [(mode, by_mode[mode], {}) for mode in by_mode]
        for mode, entries, bound in sorted(batches, key=lambda b: (b[0] != "auto", b[0])):
            if bound.get("mcp_grant_id") is not None:
                # Each ``schedule_post`` commits: the grant is held again for
                # every batch bound to it, at the moment its rows are written.
                hold_delivery_grant(db, user, bound["mcp_grant_id"])
            post = load_post_for_schedule(db, user, copy_id)
            schedule_post(
                db, user, post, entries,
                mode=mode, created_via=CREATED_VIA_REPEAT, source=CREATED_VIA_REPEAT, **bound,
            )
            done = True
    except Exception as exc:  # noqa: BLE001 - the copy stays a draft; the series pauses
        db.rollback()
        if done:
            unschedule_post(db, user, load_post_for_schedule(db, user, copy_id))
            db.commit()
        code = getattr(exc, "status_code", None)
        (logger.warning if code is not None else logger.exception)(
            "Repeat copy could not be scheduled; left as a draft",
            extra={
                "failure_kind": "repeat_schedule_failed",
                "post_id": str(copy_id),
                "status_code": code,
                "detail": getattr(exc, "detail", None),
            },
        )
        return False
    return True


def spawn_one(db: Session, origin_id: UUID, *, now: Optional[datetime] = None) -> Optional[UUID]:
    """Make the origin's next copy if it is due. Returns the copy id, or None.

    Safe under concurrent ticks: the origin row lock (SKIP LOCKED) lets one tick
    work a series at a time, the cursor moves in the copy's transaction, and the
    unique occurrence index refuses whatever slips past both.
    """
    from app.plans import FEATURE_REPEAT_POSTS
    from app.services.access import is_read_only
    from app.services.plan_limits import has_feature
    from app.services.publish.mcp_authorization import DENIAL_PAUSED, GRANT_BUSY, grant_stopped, hold_grant

    now = now or datetime.now(timezone.utc)
    locked = (
        db.query(Post.id)
        .filter(Post.id == origin_id, Post.repeat_interval.isnot(None))
        .with_for_update(skip_locked=True)
        .scalar()
    )
    if locked is None:
        db.rollback()
        return None
    db.expire_all()
    origin = db.query(Post).filter(Post.id == origin_id).one()
    user = db.query(User).filter(User.id == origin.user_id).first()
    anchor, accounts = _series_accounts(db, origin)
    occurrence = _upcoming(origin, anchor, now, accounts)
    grant_id = origin.repeat_mcp_grant_id
    if (
        user is None
        or not accounts
        or any(account.cloud for account in accounts)  # the cloud makes the copies, and they come from there
        or occurrence is None
        or occurrence > now + SPAWN_HORIZON
        or is_read_only(user, now)
        or not has_feature(user, FEATURE_REPEAT_POSTS)  # back on a plan without it: the series waits
        or _paused(db, origin)
    ):
        db.rollback()
        return None
    # The grants the copy will carry, share-locked with the origin until the
    # copy commits (``hold_grant``), so a revoke or scope removal of either is
    # seen here or sees the copy: its stop waits, then clears the copy's plug
    # and cancels its rows. SKIP LOCKED: a stop in flight holds its grant and
    # waits on this origin, so this tick leaves the series to the next one.
    # An app's series makes no copy its grant could not deliver (revoked, its
    # scope or token gone, AI publishing off); a paused one still gets its copy,
    # skipped when due as any delivery the app queued.
    held = {
        gid: hold_grant(db, user_id=user.id, grant_id=gid, skip_locked=True)
        for gid in {grant_id, origin.plug_mcp_grant_id} - {None}
    }
    if GRANT_BUSY in held.values() or (
        grant_id is not None and held[grant_id] not in (None, DENIAL_PAUSED)
    ):
        db.rollback()
        return None
    # A plug whose app was disconnected or lost its publish scope is not copied
    # (its removal from the origin is on its way); the copy goes without it.
    plug_grant = origin.plug_mcp_grant_id
    with_plug = plug_grant is None or not grant_stopped(db, user_id=user.id, grant_id=plug_grant)

    try:
        copy = _make_copy(db, origin, occurrence, with_plug=with_plug)
        origin.repeat_last_spawned_at = occurrence
        db.commit()
    except IntegrityError:  # this occurrence already has its copy
        db.rollback()
        return None
    copy_id = copy.id

    try:
        media_complete = _copy_media(db, origin, copy_id)
    except Exception:  # noqa: BLE001 - logged below; the copy stays a draft
        db.rollback()
        media_complete = False
    if not media_complete:
        # Never a text-only publish of a post with attachments: the copy stays
        # an unscheduled draft and the series pauses until the user fixes it.
        logger.warning(
            "Repeat copy media incomplete; left as a draft",
            extra={"failure_kind": "repeat_media_copy_failed", "post_id": str(copy_id)},
        )
        return copy_id
    _schedule_copy(db, user, copy_id, occurrence, accounts, grant_id)
    return copy_id


def spawn_due(db: Session, *, now: Optional[datetime] = None) -> list[UUID]:
    """One beat tick: make every series' due copy. Returns the copies made."""
    now = now or datetime.now(timezone.utc)
    origin_ids = [
        row.id
        for row in db.query(Post.id).filter(
            Post.repeat_interval.isnot(None),
            (Post.repeat_until.is_(None)) | (Post.repeat_until > now),
        )
    ]
    db.rollback()
    made: list[UUID] = []
    for origin_id in origin_ids:
        try:
            copy_id = spawn_one(db, origin_id, now=now)
        except Exception:  # noqa: BLE001 - one broken series must not stop the rest
            db.rollback()
            logger.exception(
                "Repeat series could not spawn",
                extra={"failure_kind": "repeat_spawn_failed", "post_id": str(origin_id)},
            )
            continue
        if copy_id is not None:
            made.append(copy_id)
    return made
