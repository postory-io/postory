"""Dispatching one direct ("publish now") delivery — the DB-post branch.

Extracted from ``routes/publish_tasks.py::create_publish_task`` so the web and
the MCP ``publish_draft`` tool dispatch through the same code. The route keeps
its HTTP concerns (the platform-match check, the session-only branch for a post
that was never saved) and the response shape; everything durable is here.

Two guarantees this adds for EVERY caller, web included:

* **one active delivery per (post, account)** — the ``uq_publish_tasks_active``
  index plus ``locks.delivery_lock`` around guard-and-insert, so
  two concurrent dispatches with different idempotency keys cannot both queue a
  send. The loser gets :class:`AlreadyPublishing` carrying the winner's id.
  **Across BOTH tables**: a delivery of that pair queued in ``scheduled_posts``,
  which the index cannot see, is taken out of the queue in the insert's own
  transaction (``takeover.py``); one already being sent refuses the dispatch;
* **an attempt clock** — ``attempt_started_at`` is stamped on insert and
  re-stamped by every re-arm and every Celery execution, so the reaper can tell
  a live retry from a dead row (``tasks/publisher/reaper.py``).

The row is committed BEFORE the Celery dispatch, as it always was: it is the
per-cycle direct-publish meter, and a row that was never counted is worse than a
row whose worker never ran (the reaper frees that one).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import publish_failure_codes as failure_codes
from app.services.publish_credits import priced_settings
from app.services.coded_http_error import DELIVERY_CLAIMED, CodedHTTPException
from app.services.publish.locks import delivery_lock
from app.services.publish.takeover import take_over_schedule

#: Statuses that hold the active-delivery slot. Same set as the partial unique
#: index's predicate and the reaper's filter.
ACTIVE_TASK_STATUSES = ("pending", "publishing")


class AlreadyPublishing(CodedHTTPException):
    """A delivery for this (post, account) is already queued or in flight.

    409 with a plain string detail and the ``delivery_claimed`` code so the
    composer reads it like any other conflict; ``task_id`` is the winner's row, which is what an agent needs to
    poll instead of dispatching again (``mcp/publish_ops`` reads it).

    ``claim`` is what actually holds the slot (``publish/claims.DeliveryClaim``)
    and carries its table: a queued delivery whose thread is partly live, or whose
    upload the network holds, is not replaced by a publish-now (``takeover.py``),
    and that needs different words from a dispatch in flight.
    """

    def __init__(self, task_id, *, claim=None) -> None:
        self.task_id = task_id
        self.claim = claim
        resumable = claim is not None and claim.kind == "schedule" and claim.status != "publishing"
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Part of this post is already live on that account and the rest is "
                "scheduled. Change that delivery's time to send the rest."
                if resumable
                else "This post is already being published to that account."
            ),
            code=DELIVERY_CLAIMED,
        )


@dataclass(frozen=True)
class DeliveryPayload:
    """What the Celery task is handed for this delivery.

    Exists because the web route forwards the COMPOSER's values (a topic tag or
    community id the user picked for this one publish, which may not be stored
    on the post) and the MCP tool has only the post. Omit it and it is derived
    from the post's effective per-connection settings, which is what the worker
    would fall back to anyway.
    """

    text: str
    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    parts: Optional[list[str]] = None


def payload_from_post(post: Post, conn: SocialConnection) -> DeliveryPayload:
    from app.services.post_variants import (
        effective_connection_settings,
        effective_post_content,
        effective_post_parts,
    )

    entry = effective_connection_settings(post, conn.id)
    return DeliveryPayload(
        text=effective_post_content(post, conn),
        topic_tag=entry["topic_tag"],
        community_id=entry["community_id"],
        share_with_followers=bool(entry["share_with_followers"]),
        is_ghost=bool(entry["is_ghost"]),
        parts=effective_post_parts(post, conn),
    )


def active_task_for(db: Session, post_id, connection_id) -> Optional[PublishTask]:
    """The queued or in-flight delivery for this (post, account), if any.

    Read under ``delivery_lock`` by every writer; read without it by the MCP
    tool's cheap pre-check, which is allowed to be a moment stale because the
    lock and the index behind it are what actually decide.
    """
    return (
        db.query(PublishTask)
        .filter(
            PublishTask.post_id == post_id,
            PublishTask.social_connection_id == connection_id,
            PublishTask.status.in_(ACTIVE_TASK_STATUSES),
        )
        .order_by(PublishTask.created_at.asc())
        .first()
    )


def task_for_idempotency_key(
    db: Session, user_id, idempotency_key: Optional[UUID]
) -> Optional[PublishTask]:
    """The row a replayed key already created, or None."""
    if idempotency_key is None:
        return None
    return (
        db.query(PublishTask)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.idempotency_key == idempotency_key,
        )
        .first()
    )


def _violated(exc: IntegrityError, index_name: str) -> bool:
    """Whether ``exc`` is this index's violation — the two indexes on this table
    mean completely different things to the caller.

    The constraint name comes off psycopg's diagnostics only, never the message.
    """
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None) == index_name


def rearm_publish_task(row: PublishTask) -> PublishTask:
    """Put a failed row back in the queue, in place.

    ``created_at`` is deliberately untouched — it is the per-cycle meter's
    timestamp and moving it would re-bill the delivery into a later cycle — so
    ``attempt_started_at`` is what says "this attempt starts now" and keeps the
    reaper from failing a retry the moment it is dispatched.

    A cancel requested while the failed attempt was in flight is cleared with
    the rest of that attempt's state: the owner's retry is the newer word, and
    a kept stamp ended the resumed chain at once (``chain.next_part_stop``)
    with nothing more sent — as the scheduled re-arm clears it
    (``delivery_rearm``). An async transfer's checkpoint keeps what its
    provider says (``async_delivery.rearm``: a YouTube video already made is
    completed, never uploaded twice; an unfinished upload starts afresh).
    """
    from app.services.publish import async_delivery

    async_delivery.rearm(row)
    row.status = "pending"
    row.cancel_requested_at = None
    row.celery_task_id = None
    row.last_error = None
    row.failure_code = None
    row.media_reason = None
    row.completed_at = None
    row.dismissed_at = None
    # Both clocks start: the reaper's (re-stamped by every execution) and the
    # attempt's own (kept until the next re-arm, ``delivery_supersede``).
    row.attempt_started_at = row.attempted_at = datetime.now(timezone.utc)
    return row


def require_replay_matches(row, user, post, conn, *, mcp_grant_id) -> None:
    """Every replay path binds the same owner, payload target and MCP grant."""
    if (row.user_id != user.id or row.post_id != post.id
        or row.social_connection_id != conn.id or row.mcp_grant_id != mcp_grant_id):
        raise HTTPException(status_code=409, detail="That idempotency key belongs to another delivery.")


def dispatch_direct_publish(
    db: Session,
    user: User,
    post: Post,
    conn: SocialConnection,
    *,
    created_via: str,
    mcp_grant_id: Optional[UUID] = None,
    idempotency_key: Optional[UUID] = None,
    payload: Optional[DeliveryPayload] = None,
    resolved_parts: Optional[list[tuple[str, list]]] = None,
    confirmed_settings: Optional[dict] = None,
    mcp_grant_token_version: Optional[int] = None,
    on_created: Optional[Callable[[], None]] = None,
) -> PublishTask:
    """Queue one direct publish of ``post`` to ``conn``. Gates are the caller's.

    Call ``preflight(...)`` first — this function does not re-check content,
    media, credits or caps. What it does own is the post's row lock (404 when
    the post is gone), the durable row, the double-dispatch guard and the
    Celery hand-off. A caller that holds ``account_pace_lock`` or takes
    ``delivery_lock`` itself takes ``lock_post`` between the two.

    ``on_created`` reserves a new-delivery quota only after the insert wins its
    uniqueness constraints. Replays never call it; refusal rolls the insert back.

    ``resolved_parts`` is the snapshot to store, when the caller already has
    one it is accountable for. The MCP publish tool does: its confirmation
    token fingerprints the parts the user approved in the preview, and a
    second resolve here would re-read a draft that a concurrent
    ``remove_media`` or ``update_draft`` may have changed between the
    fingerprint compare and this insert — publishing something the preview
    never showed. Web callers pass nothing and the parts are resolved here,
    which is the composer's contract: what is in the draft at dispatch.
    """
    from app.services.post_plan import effective_delivery_plan, plan_to_snapshot
    from app.services.posts.locking import lock_post
    from app.services.publish import remembered
    from app.services.task_redis import try_acquire_publish_task
    from app.tasks.publisher import publish_post_task

    # The post's row lock BEFORE the delivery lock — account → post row →
    # delivery, the order `schedule_post` and `reply_send_ops` take — and held
    # to the insert's commit. Every deleter takes this row lock and refuses
    # while a delivery is pending (`posts/guards.refuse_if_mid_publish`), so a
    # delete either lands first and is seen here, or waits and is then refused.
    if not lock_post(db, user.id, post.id):
        # A replay of a key whose post is gone since still answers with its row.
        replayed = task_for_idempotency_key(db, user.id, idempotency_key)
        if replayed is not None:
            require_replay_matches(replayed, user, post, conn, mcp_grant_id=mcp_grant_id)
            db.commit()
            return replayed
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    # The locked row, not the caller's copy: what goes out is the draft as it
    # stands now. MCP's `resolved_parts` stay as passed — they are what the
    # user approved in the preview.
    post = db.query(Post).filter(Post.id == post.id).populate_existing().one()
    delivery = payload or payload_from_post(post, conn)
    if resolved_parts is None:
        resolved_parts = effective_delivery_plan(db, post, conn)

    with delivery_lock(db, user.id, post.id, conn.id):
        replayed = task_for_idempotency_key(db, user.id, idempotency_key)
        if replayed is not None:
            require_replay_matches(replayed, user, post, conn, mcp_grant_id=mcp_grant_id)
            db.commit()
            return replayed
        existing = active_task_for(db, post.id, conn.id)
        if existing is not None:
            db.commit()
            raise AlreadyPublishing(existing.id)
        # The OTHER table. `uq_publish_tasks_active` indexes `publish_tasks`
        # alone, so a delivery already queued in `scheduled_posts` for this same
        # (post, account) is invisible to every check above — and both would
        # reach X. The advisory lock this block holds is shared with
        # `schedule_post`, so the two writers see each other here rather than
        # racing. This publish replaces it, in this same transaction.
        try:
            take_over_schedule(db, user, post.id, conn.id)
        except AlreadyPublishing:
            db.rollback()
            raise

        remembered.settle(db, user.id, post, [conn])
        row = PublishTask(
            user_id=user.id,
            post_id=post.id,
            social_connection_id=conn.id,
            platform=conn.platform,
            status="pending",
            created_via=created_via,
            idempotency_key=idempotency_key,
            mcp_grant_id=mcp_grant_id,
            confirmed_settings=priced_settings(
                db, user, post, conn, parts=resolved_parts, settings=confirmed_settings),
            mcp_grant_token_version=mcp_grant_token_version,
            attempt_started_at=datetime.now(timezone.utc),
            # With each part's delay, kind and reply target (``post_plan``).
            resolved_parts=plan_to_snapshot(resolved_parts),
        )
        db.add(row)
        try:
            # Resolve unique-index races before charging a new-delivery quota.
            db.flush()
            if on_created is not None:
                on_created()
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            if _violated(exc, "uq_publish_tasks_idempotency"):
                # Two replays of one key raced. The other one won; its row is
                # the answer, exactly as a serial replay would have been.
                winner = task_for_idempotency_key(db, user.id, idempotency_key)
                if winner is not None:
                    require_replay_matches(winner, user, post, conn, mcp_grant_id=mcp_grant_id)
                    return winner
            if _violated(exc, "uq_publish_tasks_active"):
                winner = active_task_for(db, post.id, conn.id)
                raise AlreadyPublishing(winner.id if winner else None) from exc
            raise
        except Exception:
            db.rollback()
            raise
    db.refresh(row)

    try:
        result = publish_post_task.delay(
            user_id=str(user.id),
            post_id=str(post.id),
            platform=conn.platform,
            connection_id=str(conn.id),
            text=delivery.text,
            topic_tag=delivery.topic_tag,
            community_id=delivery.community_id,
            share_with_followers=delivery.share_with_followers,
            is_ghost=delivery.is_ghost,
            parts=delivery.parts,
            publish_task_id=str(row.id),
        )
    except Exception:
        # Same as `create_publish_batch`: the row is already counted, so it must
        # not strand 'pending' waiting for a worker that was never told. Marked
        # failed (which releases the slot) and the error re-raised for the
        # caller to report.
        row.celery_task_id = f"dispatch-{row.id}"
        row.status = "failed"
        row.failure_code = failure_codes.DISPATCH_FAILED
        row.last_error = "Publish could not be queued."
        row.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise

    row.celery_task_id = result.id
    db.commit()
    # The Redis slot set is the composer's in-progress counter, not a record —
    # best effort, after the durable row.
    try:
        try_acquire_publish_task(str(user.id), result.id)
    except Exception:  # noqa: BLE001
        pass
    return row
