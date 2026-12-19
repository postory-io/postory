"""Auto-plug runs: started when a delivery goes out, canceled when it is deleted,
summarised for the post payloads.

``start_for_delivery`` is called by every path that writes a delivery's
terminal published state — the scheduled publisher's outcome commit
(``tasks/publisher/outcomes.commit_scheduled_outcome``), the stuck-post
recovery (``tasks/scheduler``) and a direct publish's settlement
(``tasks/publisher/settlement.record_publish_task_outcome``) — inside that
commit, under a savepoint: a plug can never fail or roll back a delivery.
Creation is idempotent (``ON CONFLICT DO NOTHING`` on the per-delivery unique
indexes), so a retried or re-finalised delivery starts one run.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.platform_deletion import DONE_STATUSES, PlatformDeletion
from app.models.post_plug_run import (
    ACTION_DONE, ACTION_FAILED, ACTION_PENDING, ACTION_SENDING, ACTION_UNKNOWN,
    CANCELED, FIRED, FIRING, WATCHING, PostPlugRun,
)
from app.services.plugs import codes, config, schedule

logger = logging.getLogger(__name__)

#: 409: every run of the post has settled; the plug is read-only.
SETTLED = "auto_plug_settled"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def start_for_delivery(db: Session, row) -> None:
    """Start the run of a delivery that just went out, if its post's plug is
    active and its network takes an action the plug sets. Never raises."""
    try:
        with db.begin_nested():
            _start(db, row)
    except Exception:
        logger.error("Auto-plug run not started for delivery %s", getattr(row, "id", None), exc_info=True)


def _start(db: Session, row) -> None:
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.plans import FEATURE_AUTO_PLUGS
    from app.services.plan_limits import has_feature

    if not getattr(row, "platform_post_id", None) or row.post_id is None or row.social_connection_id is None:
        return
    post = db.get(Post, row.post_id)
    if not config.plug_active(post):
        return
    connection = db.get(SocialConnection, row.social_connection_id)
    if connection is None or config.excluded(post, connection):
        return
    from app.services.cloud_accounts import on_cloud

    if on_cloud(connection):
        return  # the cloud sent it and watches it
    if not any(config.actions_for(post, connection.platform)):
        return
    if not has_feature(db.get(User, row.user_id), FEATURE_AUTO_PLUGS):
        return  # back on a plan without Auto-plugs
    scheduled = isinstance(row, ScheduledPost)
    started = (row.published_at if scheduled else row.completed_at) or _now()
    deadline = started + timedelta(minutes=config.window_minutes(post))
    key = PostPlugRun.scheduled_post_id if scheduled else PostPlugRun.publish_task_id
    db.execute(
        pg_insert(PostPlugRun)
        .values(
            user_id=row.user_id,
            post_id=row.post_id,
            social_connection_id=row.social_connection_id,
            scheduled_post_id=row.id if scheduled else None,
            publish_task_id=None if scheduled else row.id,
            platform=connection.platform,
            root_post_id=str(row.platform_post_id),
            started_at=started,
            deadline_at=deadline,
            next_check_at=schedule.first_check_at(started, deadline),
            status=WATCHING,
        )
        .on_conflict_do_nothing(index_elements=[key], index_where=key.isnot(None))
    )


def cancel_for_delivery(db: Session, delivery_id, code: str) -> int:
    """Cancel a delivery's run still watching (``code``: why). Commits; never raises."""
    try:
        count = (
            db.query(PostPlugRun)
            .filter(
                or_(PostPlugRun.scheduled_post_id == delivery_id, PostPlugRun.publish_task_id == delivery_id),
                PostPlugRun.status == WATCHING,
            )
            .update(
                {"status": CANCELED, "next_check_at": None, "error_code": code},
                synchronize_session=False,
            )
        )
        db.commit()
        return int(count)
    except Exception:
        db.rollback()
        logger.error("Auto-plug run not canceled for delivery %s", delivery_id, exc_info=True)
        return 0


def save_plug(db: Session, post, data, *, grant_id=None) -> None:
    """The plug of a post that already went out (``PUT /api/posts/{id}/auto-plug``,
    MCP ``set_auto_plug``): changeable while one of its runs still watches. Its
    watching runs follow at once — removed → canceled, a new window → its
    deadline. ``grant_id``: the AI app or API key writing it (None: the user).
    Commits."""
    from app.models.user import User
    from app.services.coded_http_error import CodedHTTPException

    runs = db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).with_for_update().all()
    watching = [run for run in runs if run.status == WATCHING]
    if runs and not watching:
        raise CodedHTTPException(409, "This Auto-plug already ran, so it can't be changed.", code=SETTLED)
    config.apply_plug_fields(post, data, user=db.get(User, post.user_id), grant_id=grant_id)
    config.check_plug(db, post, post.user_id)
    now = _now()
    for run in watching:
        if not config.plug_active(post) or not any(config.actions_for(post, run.platform)):
            run.status, run.next_check_at = CANCELED, None
            run.error_code = codes.PLUG_REMOVED if not config.plug_active(post) else codes.UNSUPPORTED
            continue
        run.deadline_at = run.started_at + timedelta(minutes=config.window_minutes(post))
        if run.next_check_at is None or run.next_check_at > run.deadline_at:
            run.next_check_at = max(run.deadline_at, now)
    db.commit()


def remove_grant_plugs(db: Session, user_id, grant_id) -> int:
    """Remove every plug ``grant_id`` still holds (its revoke or publish-scope
    removal), as the user removing it does: the plug fields cleared, its runs
    still watching canceled (``plug_removed``), and a firing run's actions not
    yet sent (pending, a retry's too) dropped — one already ``sending`` cannot
    be recalled and is recorded by its worker. No commit. Returns how many
    posts lost their plug.

    Each write is conditional on the state it acts on, read at write time —
    never ids read earlier (a Disconnect that selected a post, then
    waited while the user saved a plug of their own by hand, cleared the
    user's new plug and canceled its runs). The posts: one ``UPDATE … WHERE
    plug_mcp_grant_id = grant RETURNING id``; PostgreSQL re-checks the WHERE
    on a row a writer changed meanwhile, so a post the user took over (their
    save clears the grant) is skipped. The runs: only of the posts returned,
    after them — the lock order ``save_plug``'s callers keep (post, then runs);
    a watching run by ``UPDATE … WHERE status = watching``, a firing one under
    its row lock, read afresh. A worker share-locks the post before a send
    (``check._gate``), so it sees either the plug before this or its removal,
    never a send after it."""
    from sqlalchemy import update

    from app.models.post import Post
    from app.services.plugs.check import drop_action

    post_ids = list(db.execute(
        update(Post)
        .where(Post.user_id == user_id, Post.plug_mcp_grant_id == grant_id)
        .values(
            plug_min_likes=None, plug_window_minutes=None, plug_reply=None,
            plug_repost=False, plug_mcp_grant_id=None,
        )
        .returning(Post.id)
        .execution_options(synchronize_session=False)
    ).scalars())
    if not post_ids:
        return 0
    db.execute(
        update(PostPlugRun)
        .where(PostPlugRun.post_id.in_(post_ids), PostPlugRun.status == WATCHING)
        .values(status=CANCELED, next_check_at=None, error_code=codes.PLUG_REMOVED)
        .execution_options(synchronize_session=False)
    )
    firing = (
        db.query(PostPlugRun)
        .filter(PostPlugRun.post_id.in_(post_ids), PostPlugRun.status == FIRING)
        .order_by(PostPlugRun.id)
        .with_for_update()
        .populate_existing()
        .all()
    )
    for run in firing:
        for action in ("reply", "repost"):
            if getattr(run, f"{action}_status") == ACTION_PENDING:
                drop_action(run, action, codes.PLUG_REMOVED)
        _settle_dropped(run)
    db.flush()
    return len(post_ids)


def _settle_dropped(run: PostPlugRun) -> None:
    """A firing run whose unsent actions were just dropped: settled here when
    that decides it (nothing sent → canceled; sent → fired); one still sending
    stays with its worker, and one with a failed action goes to the next tick,
    whose ``check._finish`` settles it failed and rings the bell once."""
    states = (run.reply_status, run.repost_status)
    if ACTION_SENDING in states:
        return
    if ACTION_FAILED in states or ACTION_UNKNOWN in states:
        run.next_check_at = _now()
        return
    run.status, run.next_check_at = (FIRED if ACTION_DONE in states else CANCELED), None


def summary(run: PostPlugRun, post, deleted: bool = False) -> dict:
    """What the web app shows of one run (``schemas.auto_plug.AutoPlugRunResponse``);
    ``deleted``: its delivery's part 1 is gone from the platform (``publish/platform_delete``)."""
    return {
        "id": run.id,
        "delivery_kind": "scheduled" if run.scheduled_post_id else "direct",
        "delivery_id": run.scheduled_post_id or run.publish_task_id,
        "social_connection_id": run.social_connection_id,
        "platform": run.platform,
        "status": run.status,
        "likes": run.last_likes,
        # The threshold as the post holds it now (a check reads it live).
        "min_likes": getattr(post, "plug_min_likes", None),
        "likes_at_fire": run.likes_at_fire,
        "deadline_at": run.deadline_at,
        "reply_status": run.reply_status,
        "reply_url": run.reply_url,
        "repost_status": run.repost_status,
        "error_code": run.error_code,
        "reason": codes.reason(run.error_code),
        "deleted": deleted,
    }


def load_run_summaries(db: Session, posts: list) -> dict:
    """``{post_id: [summary, …]}`` of the posts' runs, newest delivery first —
    one query for a page (``routes/posts``)."""
    by_id = {post.id: post for post in posts if post is not None}
    if not by_id:
        return {}
    rows = (
        db.query(PostPlugRun)
        .filter(PostPlugRun.post_id.in_(list(by_id)))
        .order_by(PostPlugRun.started_at.desc())
        .all()
    )
    deliveries = [run.scheduled_post_id or run.publish_task_id for run in rows]
    gone = {
        delivery_id
        for (delivery_id,) in db.query(PlatformDeletion.delivery_id).filter(
            PlatformDeletion.delivery_id.in_(deliveries),
            PlatformDeletion.part_index == 0,
            PlatformDeletion.status.in_(DONE_STATUSES),
        )
    } if deliveries else set()
    out: dict = {}
    for run in rows:
        delivery_id = run.scheduled_post_id or run.publish_task_id
        out.setdefault(run.post_id, []).append(summary(run, by_id.get(run.post_id), delivery_id in gone))
    return out


__all__ = [
    "cancel_for_delivery",
    "load_run_summaries",
    "remove_grant_plugs",
    "save_plug",
    "start_for_delivery",
    "summary",
]
