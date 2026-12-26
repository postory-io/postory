"""Queueing a delivery plan — and the gate the worker re-runs before delivering.

The body of ``routes/scheduled_posts.py::create_scheduled_posts`` from its
post-status check onwards. The web route keeps the HTTP shape and calls this;
``mcp/publish_ops`` calls exactly the same function, so an AI-app schedule and a
composer schedule cannot drift on the dedupe rule, the plan cap or the credit
gate. Ending a schedule is ``cancel.py``.

Two things the MCP path adds and the web path is unaffected by:

* ``mcp_grant_id`` is stamped on the rows, so revoking the AI app in Settings
  can cancel what it queued (``services/mcp_grants``) and the delivery worker
  can refuse a row whose grant has since been revoked or paused;
* ``MCP_HORIZON`` bounds how far out an agent may park a delivery. The web has
  no such bound on purpose — a person scheduling a launch post a year ahead is
  doing something reasonable; a compromised agent doing it is not.

One rule this adds for EVERY caller: a (post, account) holds **one live delivery
claim across both tables**, so an ``auto`` row is never queued while a direct
publish for that pair is pending or in flight. ``claims.py`` states what counts
as a claim and why a reminder row does not; the advisory lock taken below is what
orders this writer against ``dispatch_direct_publish``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, lazyload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.scheduled_post import storable_instant
from app.services.publish.claims import DeliveryClaimConflict, live_publish_claim
from app.services.publish.locks import take_delivery_lock
from app.services.webhooks import events as webhook_events

#: A post has one active future/manual delivery per destination. Keeping this
#: invariant independent of mode prevents an automatic publish and a reminder
#: for the same account from competing in the composer and at delivery time.
ACTIVE_DELIVERY_STATUSES = ("pending", "publishing", "reminded")

#: Post statuses a schedule may be created for.
SCHEDULABLE_POST_STATUSES = ("draft", "scheduled", "session_shadow", "archived")

#: How far ahead an AI app may schedule, and how soon. The near bound keeps a
#: delivery cancellable (and keeps the scheduler from racing the tool's own
#: response); the far bound keeps a compromised agent from parking posts a year
#: out where nobody will look for them.
# Read ONLY by `mcp_time` below, never by `schedule_post` — which is
# why the reply batch (`mcp/reply_publish_ops.py`) can queue rows 60 seconds
# apart: it never calls that function, and its own floor is
# `reply_pacing.REPLY_SPACING`. Do not "fix" this by moving the check into
# `schedule_post`; it would make every queued reply unschedulable.
MCP_MIN_LEAD = timedelta(minutes=2)
MCP_HORIZON = timedelta(days=30)
#: How late an AI app's or a script's time may arrive and still go out, at once: a daily
#: pipeline asked for 07:30 and reached us at 08:22, was refused, and its post slipped
#: (such runs arrive 40 to 90 minutes late). Under the 3 h a time sent without
#: its offset is off by for the nearest user west of UTC, so that mistake stays refused.
MCP_LATE_GRACE = timedelta(hours=2)


@dataclass
class ScheduleResult:
    #: Rows created, in the order their entries were given.
    created: list[ScheduledPost] = field(default_factory=list)
    #: Connections that already had a live row for this post, so nothing was
    #: inserted for them (re-timing goes through PATCH, not a second insert).
    skipped_connection_ids: list[UUID] = field(default_factory=list)
    #: ``warn_pace`` only: an explicit time that breaks the account's pace,
    #: queued anyway (``schedule_when.pace_warning``).
    pace_warnings: list[dict] = field(default_factory=list)


def load_post_for_schedule(db: Session, user: User, post_id) -> Post:
    """The post, row-locked for the duration of the caller's transaction.

    Lock only the base row first: ``Post`` eagerly loads media with an outer
    join and PostgreSQL cannot apply ``FOR UPDATE`` to the nullable side of one.
    The lock is what stops two concurrent requests both seeing "no active
    destination" and inserting duplicates.
    """
    locked_id = (
        db.query(Post.id)
        .filter(Post.id == post_id, Post.user_id == user.id)
        .with_for_update()
        .scalar()
    )
    post = (
        db.query(Post).filter(Post.id == locked_id).first() if locked_id else None
    )
    if not post:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Post not found",
        )
    return post


def live_schedule_for(
    db: Session, post_id, connection_id
) -> Optional[ScheduledPost]:
    """The active delivery row for this (post, account), if any."""
    return (
        db.query(ScheduledPost)
        # The callers are all MCP and all read the row's own columns; the
        # eager account join this model carries is a second query for nothing.
        .options(lazyload(ScheduledPost.social_connection))
        .filter(
            ScheduledPost.post_id == post_id,
            ScheduledPost.social_connection_id == connection_id,
            ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
        )
        .order_by(ScheduledPost.scheduled_at.asc())
        .first()
    )


def schedule_for_idempotency_key(
    db: Session, user_id, idempotency_key: Optional[UUID]
) -> Optional[ScheduledPost]:
    """The row a replayed key already created, or None.

    The scheduled twin of ``direct.task_for_idempotency_key``, and read for the
    same reason: a retry of a call whose response was lost must be answered with
    the delivery that exists, not charged for a second one — and, here, not told
    its confirmation token is spent.
    """
    if idempotency_key is None:
        return None
    return (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.user_id == user_id,
            ScheduledPost.idempotency_key == idempotency_key,
        )
        .first()
    )


def mcp_time(scheduled_at: datetime, *, now: Optional[datetime] = None, far: bool = True) -> datetime:
    """The instant an AI app's requested time is queued for. Raises ``ValueError``.

    A time too near, or passed no more than ``MCP_LATE_GRACE`` ago, is the earliest one
    we take (now + ``MCP_MIN_LEAD``), so a pipeline that ran late still posts; an older
    one is refused, for it is a wrong date or time zone rather than a late run.

    ``ValueError`` because the MCP error mapper turns one into
    ``invalid_argument`` with our own message, and no HTTP route uses this.
    ``far=False`` drops the 30-day bound and keeps the 2-minute lead: Postory's
    own chat (``caller.in_app``, :func:`far_bound`) is the user in their own app,
    timing a post by their own words, as the web may.
    """
    now = now or datetime.now(timezone.utc)
    when = (
        scheduled_at.replace(tzinfo=timezone.utc)
        if scheduled_at.tzinfo is None
        else scheduled_at
    )
    if when < now - MCP_LATE_GRACE:
        # The current time is named: an agent that guesses it asks for a past slot.
        raise ValueError(
            "scheduled_at is more than 2 hours in the past "
            f"(now is {now.astimezone(timezone.utc):%Y-%m-%dT%H:%M}Z). Check its date and time zone."
        )
    when = max(when, now + MCP_MIN_LEAD)
    if far and when > now + MCP_HORIZON:
        raise ValueError(
            "scheduled_at must be within 30 days. Save the draft and schedule "
            "it closer to the time."
        )
    # The chat has no 30-day bound: still the far bound every stored time keeps.
    storable_instant(when, "scheduled_at")
    return when


def far_bound(caller) -> bool:
    """Whether ``caller``'s explicit time is held to ``MCP_HORIZON``: every AI
    app and API key, never Postory's own chat (``caller.in_app``)."""
    return not getattr(caller, "in_app", False)


def schedule_post(
    db: Session,
    user: User,
    post: Post,
    entries: Sequence,
    *,
    mode: str,
    created_via: str,
    mcp_grant_id: Optional[UUID] = None,
    source: Optional[str] = None,
    confirmed_parts: Optional[Sequence[tuple[str, Sequence]]] = None,
    confirmed_settings: Optional[dict] = None,
    mcp_grant_token_version: Optional[int] = None,
    idempotency_key: Optional[UUID] = None,
    warn_pace: bool = False,
    row_ids: Optional[dict] = None,
) -> ScheduleResult:
    """Create the delivery rows for ``post``. One commit, all-or-nothing.

    ``entries`` is anything with ``social_connection_id`` and ``scheduled_at``
    (the web's request model, or a one-element list the MCP tool builds). The
    caller has already loaded — and should have locked —- the post; everything
    from the status check onwards is here, in the route's original order, so the
    first refusal is the same refusal it always was.

    ``confirmed_parts`` is the content the USER agreed to before this row was
    queued (the MCP preflight preview the confirmation token fingerprints). Pass
    it and the row is bound to exactly that copy: it is stored as
    ``resolved_parts`` and stamped with ``parts_confirmed_at``, and the delivery
    worker publishes the snapshot instead of re-reading the still-editable draft
    (``tasks/publisher/parts.resolve_scheduled_parts``). The web passes nothing
    and is unaffected — a composer schedule publishes the user's current version
    at send time, which is its contract. One entry only: the confirmation is for
    one post on one account, so it cannot be spread over a fan-out.

    ``idempotency_key`` is stamped on every row created by this call; the
    partial unique index ``uq_scheduled_posts_idempotency`` is what makes a
    replay collide instead of duplicating (the caller resolves it —
    ``schedule_for_idempotency_key``).

    ``when == "next_slot"`` entries take the account's next free slot (the
    caller holds ``account_pace_lock``); ``warn_pace`` returns explicit times
    that break the pace as ``pace_warnings`` (``schedule_when``).

    ``row_ids``: the id a delivery already has, by account (a copy's, ``services/sync``).
    """
    from app.services import plan_limits, publish_credits
    from app.services.analytics import capture as analytics_capture
    from app.services.plan_limits import check_scheduled_posts_limit
    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_plan import delivery_texts, plan_to_snapshot
    from app.services.publish import reply_target
    from app.services.publish.schedule_when import (
        is_next_slot,
        pace_warning,
        require_slots_on,
        resolve_next_slot,
    )

    if confirmed_parts is not None and len(entries) != 1:
        raise ValueError(
            "confirmed_parts approves one delivery, so it cannot be passed with "
            f"{len(entries)} entries."
        )

    if post.status not in SCHEDULABLE_POST_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot schedule a post with status '{post.status}'. "
            "Only draft, scheduled, or archived posts can be scheduled.",
        )

    connection_ids = [entry.social_connection_id for entry in entries]
    connections = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id.in_(connection_ids),
            SocialConnection.user_id == user.id,
        )
        .all()
    )
    found_ids = {c.id for c in connections}
    missing = [str(cid) for cid in connection_ids if cid not in found_ids]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Social connections not found: {', '.join(missing)}",
        )
    # A next-slot entry on an account whose slots are off: the whole request is
    # refused, naming every such account, before anything is written.
    slot_ids = {entry.social_connection_id for entry in entries if is_next_slot(entry)}
    if slot_ids:
        require_slots_on(db, [c for c in connections if c.id in slot_ids])

    # An account that may not join the post's repeating series (``posts/repeat``).
    from app.services.posts.repeat import refuse_in_series

    refuse_in_series(post, connections)

    # Account health first, as publish-now orders it: an Auto-publish row on an
    # account that needs reconnecting would only fail when it is due.
    # The live half ran before the caller took its locks.
    if mode == "auto":
        from app.services.schedule_token_check import require_publishable

        require_publishable(connections)

    for connection in connections:
        # The whole delivery plan: the finisher and the first comment go out
        # too (``services/post_plan.py``).
        validate_effective_parts(
            post,
            connection,
            delivery_texts(db, post, connection),
            require_publish_permissions=mode == "auto",
        )

    # The database half of the reply rules (``publish/reply_target.py``); the
    # pure half ran inside ``validate_effective_parts`` above. Per ENTRY, not
    # per connection, because an entry is what names the account this reply
    # would leave from. Reminder rows are checked too: they claim the target
    # just as an auto row does, and the user is answering either way.
    # A post with no reply target collects nothing here and costs no query.
    by_connection_id = {connection.id: connection for connection in connections}
    for entry in entries:
        reply_target.require_post_target(
            db,
            post,
            by_connection_id[entry.social_connection_id],
            user_id=user.id,
        )

    # Reminder rows never publish on the user's behalf. Auto rows do, so reject
    # media sets the target connector would otherwise truncate or drop.
    if mode == "auto":
        from app.services.publish_media_preflight import validate_publish_media

        validate_publish_media(db, post, connections)

    # Block scheduling to any account suspended by the plan cap (backstop — the
    # UI already hides suspended accounts from the scheduler picker).
    suspended_ids = plan_limits.suspended_connection_ids(db, user)
    if suspended_ids.intersection(connection_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=plan_limits.suspended_connection_message(user),
        )

    # The advisory delivery lock, one per destination, BEFORE the live-row read
    # below — the same lock `dispatch_direct_publish` holds around its own
    # guard-and-insert. It is what makes the two writers see each other: without
    # it a direct publish can insert its `publish_tasks` row between our read of
    # that table and our insert here, and both deliveries reach the platform.
    #
    # Sorted so a fan-out over several accounts always takes the keys in the same
    # order and two concurrent fan-outs over the same post cannot deadlock on
    # each other. The caller holds the `posts` row lock already
    # (`load_post_for_schedule`), so this path's order is posts row → advisory;
    # nothing inside the lock takes another row lock.
    for connection_id in sorted(set(connection_ids), key=str):
        take_delivery_lock(db, user.id, post.id, connection_id)

    # Guard against scheduling the same post to the same account twice. A
    # destination has one active delivery intent: either auto-publish or a
    # reminder. Mode changes go through PATCH so they are explicit and never
    # create a second row that the composer cannot represent safely.
    existing_live_rows = {
        cid: row_mode
        for cid, row_mode in db.query(
            ScheduledPost.social_connection_id,
            ScheduledPost.mode,
        )
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
        )
        .all()
    }
    conflicting_ids = {
        connection_id
        for connection_id in connection_ids
        if connection_id in existing_live_rows
        and existing_live_rows[connection_id] != mode
    }
    if conflicting_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This post already has an active delivery for one or more "
                "selected accounts. Update its existing schedule to change "
                "between Auto-publish and Remind to post."
            ),
        )

    # Resolve the NET-NEW entries first (skip in-request duplicates and entries
    # that re-time an existing live row) so we meter exactly what will be
    # inserted — re-timing goes through PATCH and must NOT count against the cap.
    net_new_entries = []
    skipped: list[UUID] = []
    seen_conn_ids: set = set()
    for entry in entries:
        if entry.social_connection_id in seen_conn_ids:
            continue
        seen_conn_ids.add(entry.social_connection_id)
        if entry.social_connection_id in existing_live_rows:
            skipped.append(entry.social_connection_id)
            continue
        net_new_entries.append(entry)

    # The OTHER table, the mirror of the check `dispatch_direct_publish` makes.
    # A net-new `auto` row will deliver on its own, so queueing one while a
    # direct publish for that same (post, account) is in flight (a thread
    # waiting on its next part too) is a double send neither table's uniqueness
    # sees; a `reminder` too, which would ask the user to post by hand what is
    # going out now (a reminder ROW is still no claim, `claims.py`). Refused
    # before the cap and the credit gate, so it costs the user nothing.
    for entry in net_new_entries:
        claim = live_publish_claim(db, post.id, entry.social_connection_id)
        if claim is not None:
            raise DeliveryClaimConflict(claim)

    check_scheduled_posts_limit(db, user, adding=len(net_new_entries))
    # Publishing is metered per delivery on plans that charge for it, and each
    # net-new entry is one delivery. Checked as a whole so a fan-out cannot slip
    # past on a single soft-ceiling check; the actual debit happens at delivery.
    #
    # `reminder` rows are exempt because they are never delivered: the scheduler
    # only picks up `mode == "auto"`, so a reminder just notifies the user and
    # can never reach `charge_publish`. Gating it on credits would wall a free
    # user out of planning work that costs nothing.
    publish_credits.require_publish_credits(
        db,
        user,
        prices=[publish_credits.post_price(db, user, post, by_connection_id[e.social_connection_id])
                for e in net_new_entries] if mode == "auto" else [],
        scheduled=True,
    )

    # The confirmed snapshot, in the row's storage shape (the same one
    # `publish_tasks.resolved_parts` uses), plus the stamp that says it was
    # agreed BEFORE the row was queued rather than recorded at send time.
    # Each part's delay, kind and reply target ride with it (``post_plan``), so
    # the approved timing is the timing that runs.
    snapshot = (
        plan_to_snapshot(confirmed_parts) if confirmed_parts is not None else None
    )
    confirmed_at = datetime.now(timezone.utc) if snapshot is not None else None

    # The time of each net-new entry: its own, or the account's next free slot.
    # A slot is pace-clean by construction; an explicit web time is only warned.
    times: dict = {}
    warnings: list[dict] = []
    for entry in net_new_entries:
        connection = by_connection_id[entry.social_connection_id]
        if is_next_slot(entry):
            times[entry.social_connection_id] = resolve_next_slot(db, connection)
            continue
        times[entry.social_connection_id] = entry.scheduled_at
        if warn_pace:
            warning = pace_warning(
                db, connection, entry.scheduled_at,
                texts=delivery_texts(db, post, connection), exclude_post_id=post.id,
            )
            if warning is not None:
                warnings.append(warning)

    if mode == "auto":
        from app.services.publish import remembered

        remembered.settle(db, user.id, post, [by_connection_id[e.social_connection_id] for e in net_new_entries])
    created: list[ScheduledPost] = []
    for entry in net_new_entries:
        sp = ScheduledPost(
            id=(row_ids or {}).get(entry.social_connection_id) or uuid4(),
            post_id=post.id,
            social_connection_id=entry.social_connection_id,
            user_id=user.id,
            scheduled_at=times[entry.social_connection_id],
            status="pending",
            mode=mode,
            created_via=created_via,
            mcp_grant_id=mcp_grant_id,
            idempotency_key=idempotency_key,
            resolved_parts=snapshot,
            parts_confirmed_at=confirmed_at,
            confirmed_settings=publish_credits.priced_settings(db, user, post,
                by_connection_id[entry.social_connection_id], parts=confirmed_parts, settings=confirmed_settings),
            mcp_grant_token_version=mcp_grant_token_version,
        )
        db.add(sp)
        created.append(sp)

    # Atomically move the post into the "scheduled" state in the same transaction as
    # the inserts and the user's webhooks. "scheduled" is a first-class status:
    # from a draft, a chat session_shadow, or an archived/already-published post (re-scheduling un-archives it).
    if post.status != "scheduled":
        post.status = "scheduled"
    webhook_events.post_scheduled(db, created)
    db.commit()
    created_ids = [sp.id for sp in created]
    db.expire_all()
    refreshed = (
        db.query(ScheduledPost).filter(ScheduledPost.id.in_(created_ids)).all()
    )
    by_id = {sp.id: sp for sp in refreshed}
    ordered = [by_id[i] for i in created_ids if i in by_id]

    # post_scheduled fires once per create-request (one user action), with
    # arrays of the per-row data so we can slice by platform / count / time.
    platforms: list[str] = []
    for sp in ordered:
        if sp.social_connection and sp.social_connection.platform:
            platforms.append(sp.social_connection.platform)
    analytics_capture(
        distinct_id=user.id,
        event="post_scheduled",
        properties={
            "post_id": post.id,
            "scheduled_post_ids": [sp.id for sp in ordered],
            "count": len(ordered),
            "platforms": platforms,
            "scheduled_ats": [sp.scheduled_at for sp in ordered],
            "char_count": len(post.content or ""),
            "source": source,
        },
    )
    from app.services.email_attribution import record_conversion

    if record_conversion(
        db,
        user_id=user.id,
        event="post_scheduled",
        source_event_id=",".join(str(value) for value in created_ids),
    ):
        db.commit()

    return ScheduleResult(
        created=ordered, skipped_connection_ids=skipped, pace_warnings=warnings
    )


# Compatibility export for existing schedule callers. Both workers use this gate.
from app.services.publish.mcp_authorization import mcp_delivery_allowed  # noqa: E402,F401


def schedule_entry(connection_id: UUID, scheduled_at: datetime):
    """One ``entries`` element for a caller that has no request model.

    ``schedule_post`` reads ``.social_connection_id`` and ``.scheduled_at``;
    this is the smallest thing that carries them, so the MCP tool does not have
    to build a web request schema to schedule one delivery.
    """
    from types import SimpleNamespace

    return SimpleNamespace(
        social_connection_id=connection_id, scheduled_at=scheduled_at
    )
