"""One Auto-plug run's turn: claim it, read its likes, fire its actions, settle it.

Beat ``check-auto-plugs`` (``tasks/auto_plug.py``) claims the due runs
(``next_check_at <= now``, no live lease; ``FOR UPDATE SKIP LOCKED``) by
stamping ``claimed_at`` — the claim's token — and hands each to ``process``.
Every write re-locks the row and goes on only while it still holds that token,
so a worker that outlived its lease writes nothing.

* **watching** — the plug is read live from the post: removed, or no action
  the account's network still takes → canceled. The likes are read; a
  transient failure counts as the check and the next one is on schedule
  (``schedule.py``), a dead grant keeps trying until the deadline and then
  fails with that reason, a post gone from the network cancels. Likes ≥ the
  threshold → firing; at the deadline without them → not_reached.
* **firing** — the reply first, then the repost, each on its own. Right before
  each send, under the run's row lock, the plug is read again (:func:`_gate`):
  removed, that action no longer set or no longer taken by the network, or the
  grant that set it (``posts.plug_mcp_grant_id``) unfit to deliver (revoked,
  publish scope gone, AI publishing off, paused — ``mcp_authorization.grant_denial``,
  as the publisher re-checks an app's delivery) → that action is dropped, never
  sent, and the run says why (``error_code``). An action
  is set ``sending`` and committed before its call and recorded after it; one
  still ``sending`` when its run is claimed again (the lease expired under a
  lost worker) becomes ``unknown`` and is never sent again. Only a call that
  certainly created nothing (an explicit 429, no connection) is retried, at
  most ``MAX_ACTION_ATTEMPTS`` times. The reply keeps the account's reply pace
  (``publish/reply_pacing.reply_send_floor``): a floor defers it, nothing fails.
* **settled** — fired when an action went and every other is done or dropped,
  failed when one failed or is unknown (one bell notification, ``notify.py``),
  canceled when every action was dropped before it went.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session, lazyload

from app.models.post_plug_run import (
    ACTION_DONE, ACTION_FAILED, ACTION_NONE, ACTION_PENDING, ACTION_SENDING, ACTION_UNKNOWN,
    CANCELED, FAILED, FIRED, FIRING, LIVE_STATUSES, NOT_REACHED, WATCHING, PostPlugRun,
)
from app.services import cloud_copies, x_post_quota
from app.services.plugs import codes, config, fire, schedule

logger = logging.getLogger(__name__)

#: The beat task's hard time limit (``tasks/auto_plug.py``); a claim older
#: than it plus 30 s belongs to a worker that is gone.
TASK_HARD_LIMIT_SECONDS = 120
LEASE = timedelta(seconds=TASK_HARD_LIMIT_SECONDS + 30)
#: Runs claimed per tick.
BATCH = 50


def _now() -> datetime:
    return datetime.now(timezone.utc)


def claim_due(db: Session, now: datetime | None = None) -> tuple[datetime, list[UUID]]:
    """Claim the due runs: ``(the claim's token, their ids)``. Commits."""
    now = now or _now()
    ids = [
        run_id
        for (run_id,) in db.query(PostPlugRun.id)
        .filter(
            PostPlugRun.next_check_at.isnot(None),
            PostPlugRun.next_check_at <= now,
            PostPlugRun.status.in_(LIVE_STATUSES),
            or_(PostPlugRun.claimed_at.is_(None), PostPlugRun.claimed_at < now - LEASE),
        )
        .order_by(PostPlugRun.next_check_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
        .all()
    ]
    if ids:
        db.query(PostPlugRun).filter(PostPlugRun.id.in_(ids)).update(
            {"claimed_at": now}, synchronize_session=False
        )
    db.commit()
    return now, ids


def release(db: Session, run_id: UUID, token: datetime) -> None:
    """Give a claimed run back (its next check stays as set). Commits."""
    db.query(PostPlugRun).filter(PostPlugRun.id == run_id, PostPlugRun.claimed_at == token).update(
        {"claimed_at": None}, synchronize_session=False
    )
    db.commit()


def _held(db: Session, run_id: UUID, token: datetime) -> PostPlugRun | None:
    """The run, row-locked, while this claim still holds it."""
    run = db.query(PostPlugRun).filter(PostPlugRun.id == run_id).with_for_update().populate_existing().first()
    if run is None or run.claimed_at != token:
        db.commit()
        return None
    return run


def _settle(db: Session, run: PostPlugRun, status: str, code: str | None = None) -> None:
    run.status = status
    run.next_check_at = None
    if code is not None:
        run.error_code = code


async def process(db: Session, run_id: UUID, token: datetime) -> None:
    """One claimed run's turn. Leaves it released."""
    run = _held(db, run_id, token)
    if run is None:
        return
    for action in ("reply", "repost"):
        if getattr(run, f"{action}_status") == ACTION_SENDING:
            # Claimed again with an action mid-send: its worker is gone and the
            # action may be live. Never resent.
            setattr(run, f"{action}_status", ACTION_UNKNOWN)
            setattr(run, f"{action}_error", "lease expired while sending")
    status = run.status
    db.commit()
    try:
        if status == WATCHING:
            status = await _check(db, run_id, token)
        if status == FIRING:
            await _fire(db, run_id, token)
    finally:
        release(db, run_id, token)


async def _check(db: Session, run_id: UUID, token: datetime) -> str | None:
    """Read the likes; answers the run's status after the check."""
    from app.models.post import Post
    from app.models.social_connection import SocialConnection

    run = _held(db, run_id, token)
    if run is None:
        return None
    post = db.get(Post, run.post_id)
    connection = db.get(SocialConnection, run.social_connection_id)
    if post is None or connection is None:
        _settle(db, run, CANCELED, codes.POST_GONE)
        db.commit()
        return CANCELED
    if not config.plug_active(post):
        _settle(db, run, CANCELED, codes.PLUG_REMOVED)
        db.commit()
        return CANCELED
    reply_on, repost_on = config.actions_for(post, run.platform)
    if not (reply_on or repost_on):
        _settle(db, run, CANCELED, codes.UNSUPPORTED)
        db.commit()
        return CANCELED
    min_likes = int(post.plug_min_likes)
    started = run.started_at
    deadline = started + timedelta(minutes=config.window_minutes(post))
    run.deadline_at = deadline
    platform, root = run.platform, run.root_post_id
    db.commit()

    now = _now()
    try:
        likes, cid = await fire.read_likes(db, connection, platform, root)
    except codes.ReadFailed as exc:
        db.rollback()
        return _read_failed(db, run_id, token, exc, started, deadline, now)
    db.commit()
    run = _held(db, run_id, token)
    if run is None:
        return None
    run.checks += 1
    run.last_likes, run.last_checked_at = likes, now
    run.root_cid = cid or run.root_cid
    run.error_code = None
    if likes >= min_likes:
        run.status = FIRING
        run.threshold_reached_at, run.likes_at_fire = now, likes
        run.reply_status = ACTION_PENDING if reply_on else ACTION_NONE
        run.repost_status = ACTION_PENDING if repost_on else ACTION_NONE
        run.next_check_at = now
    elif now >= deadline:
        _settle(db, run, NOT_REACHED)
    else:
        run.next_check_at = schedule.next_check_at(started, deadline, now)
    status = run.status
    db.commit()
    return status


def _read_failed(db, run_id, token, exc: codes.ReadFailed, started, deadline, now) -> str | None:
    run = _held(db, run_id, token)
    if run is None:
        return None
    run.checks += 1
    run.last_checked_at = now
    failed_run = None
    if exc.outcome == codes.READ_GONE:
        _settle(db, run, CANCELED, codes.POST_GONE)
    elif now < deadline:
        run.error_code = codes.AUTH if exc.outcome == codes.READ_AUTH else None
        run.next_check_at = schedule.next_check_at(started, deadline, now)
    else:
        retry = schedule.retry_after_failed_read(deadline, now)
        if retry is not None:
            run.next_check_at = retry
        elif exc.outcome == codes.READ_AUTH:
            _settle(db, run, FAILED, codes.AUTH)
            failed_run = run
        else:
            _settle(db, run, NOT_REACHED)
    logger.info("Auto-plug run %s like read failed (%s): %s", run_id, exc.outcome, exc.detail)
    status = run.status
    db.commit()
    if failed_run is not None:
        from app.services.plugs.notify import notify_plug_failed

        notify_plug_failed(db, failed_run)
    return status


async def _fire(db: Session, run_id: UUID, token: datetime) -> None:
    from app.models.social_connection import SocialConnection

    run = _held(db, run_id, token)
    if run is None:
        return
    if run.status != FIRING:  # settled meanwhile (its plug's grant revoked: ``runs.remove_grant_plugs``)
        db.commit()
        return
    connection = db.get(SocialConnection, run.social_connection_id)
    if connection is None:
        _settle(db, run, CANCELED, codes.POST_GONE)
        db.commit()
        return
    if run.reply_status == ACTION_PENDING:
        await _reply(db, run, connection, token)
        run = _held(db, run_id, token)
        if run is None:
            return
    if run.repost_status == ACTION_PENDING:
        await _repost(db, run, connection, token)
        run = _held(db, run_id, token)
        if run is None:
            return
    _finish(db, run)


#: ``_gate``'s answers besides a drop code: the action may go now; the post is
#: being written (a plug save or a grant's removal holds it) — ask again soon.
_GO = "go"
_BUSY = "busy"
#: How soon a send deferred by a post being written is tried again.
BUSY_GAP = timedelta(seconds=5)


def _gate(db: Session, run: PostPlugRun, action: str) -> tuple:
    """``(post, _GO)`` when ``action`` may go now, ``(None, _BUSY)`` while the
    post is being written, else ``(post, why)``: the code it is dropped for
    (None: the user unset that action alone).

    Read right before the send under the run's row lock, the post afresh and
    share-locked: every writer of a plug (``save_plug``, ``remove_grant_plugs``)
    locks the post and then the runs, so a send never goes on a plug read
    before a removal still in flight. ``SKIP LOCKED``, never a wait: the worker
    already holds the run a writer will lock next. Then the grant that set the
    plug, as the publisher re-checks a delivery an app queued, share-locked the
    same way (``mcp_authorization.hold_grant``): a revoke holds the grant row
    from its first step, so a send never goes on a grant read while its revoke
    is in flight."""
    from app.models.post import Post
    from app.services.publish.mcp_authorization import DENIAL_PAUSED, GRANT_BUSY, hold_grant

    post = (
        db.query(Post).options(lazyload("*")).filter(Post.id == run.post_id)
        .with_for_update(read=True, skip_locked=True, of=Post).populate_existing().first()
    )
    if post is None:
        if db.query(Post.id).filter(Post.id == run.post_id).first() is not None:
            return None, _BUSY
        return None, codes.POST_GONE
    if not config.plug_active(post):
        return post, codes.PLUG_REMOVED
    index = 0 if action == "reply" else 1
    if not (bool(config.reply_text(post)), bool(post.plug_repost))[index]:
        return post, None
    if not config.actions_for(post, run.platform)[index]:
        return post, codes.UNSUPPORTED
    if not x_post_quota.may_auto_act(db, run.user_id):
        return post, codes.NO_PLAN
    grant_id = post.plug_mcp_grant_id
    if grant_id is not None:
        denial = hold_grant(db, user_id=run.user_id, grant_id=grant_id, skip_locked=True)
        if denial == GRANT_BUSY:
            return None, _BUSY
        if denial == DENIAL_PAUSED:
            return post, codes.APP_PAUSED
        if denial is not None or cloud_copies.network_stopped(db, grant_id, run.platform):
            return post, codes.APP_DENIED
    return post, _GO


def drop_action(run: PostPlugRun, action: str, code: str | None) -> None:
    """An action not yet sent that will not be: ``none``, the run's
    ``error_code`` its reason (the first one kept)."""
    setattr(run, f"{action}_status", ACTION_NONE)
    if action == "reply":
        run.reply_sent_at = None
    if code is not None and run.error_code is None:
        run.error_code = code


def _cleared(db: Session, run: PostPlugRun, action: str):
    """The post when ``action`` may go now; else None, committed: the action
    dropped, or (the post being written) kept pending for a turn soon."""
    post, why = _gate(db, run, action)
    if why == _GO:
        return post
    if why == _BUSY:
        run.next_check_at = _now() + BUSY_GAP
        db.commit()
        return None
    drop_action(run, action, why)
    logger.info("Auto-plug run %s: %s dropped before sending (%s)", run.id, action, why)
    db.commit()
    return None


async def _reply(db: Session, run: PostPlugRun, connection, token: datetime) -> None:
    from app.services.publish.reply_pacing import reply_send_floor

    post = _cleared(db, run, "reply")
    if post is None:
        return
    text = config.reply_text(post)
    now = _now()
    floor = reply_send_floor(db, connection, now)
    if floor is not None and floor > now:
        run.next_check_at = floor
        db.commit()
        return
    if not x_post_quota.reserve_auto_reply(db, run.user_id, run.id, run.platform):
        drop_action(run, "reply", codes.NO_PLAN)
        db.commit()
        return
    run.reply_status, run.reply_sent_at = ACTION_SENDING, now
    run.reply_attempts += 1
    args = {
        "platform": run.platform, "user_id": run.user_id, "connection_id": run.social_connection_id,
        "root_post_id": run.root_post_id, "text": text,
    }
    run_id, attempts = run.id, run.reply_attempts
    db.commit()
    try:
        reply_id, url = await fire.send_reply(db, **args)
    except codes.ActionFailed as exc:
        db.rollback()
        if exc.code != codes.UNCONFIRMED:  # one that may be live keeps its place
            x_post_quota.failed(db, x_post_quota.AUTO_REPLY, run_id)
        run = _held(db, run_id, token)
        if run is not None:
            _action_failed(run, "reply", exc, attempts)
        db.commit()
        return
    x_post_quota.settle(db, x_post_quota.AUTO_REPLY, run_id, 1)
    db.commit()
    run = _held(db, run_id, token)
    if run is not None:
        run.reply_status, run.reply_platform_post_id, run.reply_url = ACTION_DONE, reply_id, url
        db.commit()


async def _repost(db: Session, run: PostPlugRun, connection, token: datetime) -> None:
    if _cleared(db, run, "repost") is None:
        return
    run.repost_status = ACTION_SENDING
    run.repost_attempts += 1
    run_id, attempts = run.id, run.repost_attempts
    platform, root, cid = run.platform, run.root_post_id, run.root_cid
    db.commit()
    try:
        repost_id = await fire.send_repost(db, connection, platform=platform, root_post_id=root, cid=cid)
    except codes.ActionFailed as exc:
        db.rollback()
        run = _held(db, run_id, token)
        if run is not None:
            _action_failed(run, "repost", exc, attempts)
            db.commit()
        return
    db.commit()
    run = _held(db, run_id, token)
    if run is not None:
        run.repost_status, run.repost_platform_id = ACTION_DONE, repost_id
        db.commit()


def _action_failed(run: PostPlugRun, action: str, exc: codes.ActionFailed, attempts: int) -> None:
    """Record a failed send: pending again (retryable, attempts left), else unknown or failed."""
    setattr(run, f"{action}_error", f"{exc.code}: {exc.detail}"[:1000])
    if exc.retryable and attempts < schedule.MAX_ACTION_ATTEMPTS:
        setattr(run, f"{action}_status", ACTION_PENDING)
        if action == "reply":
            run.reply_sent_at = None
        run.next_check_at = _now() + schedule.ACTION_RETRY_GAP
        return
    setattr(run, f"{action}_status", ACTION_UNKNOWN if exc.code == codes.UNCONFIRMED else ACTION_FAILED)
    if run.error_code is None:
        run.error_code = exc.code
    logger.warning("Auto-plug %s failed for run %s: %s %s", action, run.id, exc.code, exc.detail)


def _finish(db: Session, run: PostPlugRun) -> None:
    """Settle a firing run once no action is still to go."""
    states = (run.reply_status, run.repost_status)
    if ACTION_PENDING in states:
        if run.next_check_at is None or run.next_check_at < _now():
            run.next_check_at = _now()
        db.commit()
        return
    if any(state in (ACTION_FAILED, ACTION_UNKNOWN) for state in states):
        if ACTION_UNKNOWN in states and run.error_code is None:
            run.error_code = codes.UNCONFIRMED
        _settle(db, run, FAILED)
        db.commit()
        from app.services.plugs.notify import notify_plug_failed

        notify_plug_failed(db, run)
        return
    if ACTION_DONE not in states:  # every action dropped before it went: nothing was sent
        _settle(db, run, CANCELED, run.error_code or codes.PLUG_REMOVED)
        db.commit()
        return
    _settle(db, run, FIRED)
    db.commit()
