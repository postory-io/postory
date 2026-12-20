"""Everything a scheduled delivery needs when it is put back into the queue.

Three routes re-arm a row — PATCH ``/scheduled-posts/{id}`` (re-time or revive),
``POST /{id}/publish-now`` and ``PUT /plans/{post_id}`` — plus the new
``POST /re-arm`` after a reconnect. Each of them used to change the row and
nothing else, which left two visible holes:

* the parent ``Post`` stayed ``draft``/``archived``, so the delivery was live
  again but the Scheduled tab did not list the post (and the publisher's
  reconcile is a no-op outside ``scheduled``, so it never healed);
* the row's ``post_failed`` notification survived, and ``notifications.upsert``
  is ``ON CONFLICT DO NOTHING``, so the *next* failure of that row was silent on
  every channel.

``rearm_delivery`` closes both in one call. ``gate_publish_now`` is the other
half: a manual publish now runs the same preflights a real publish runs, so the
composer refuses instead of answering 200 and failing in the worker.

Kept out of ``routes/scheduled_posts.py`` because that file is already past the
500-line guideline.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import notifications
from app.services.delivery_supersede import is_superseded, live_failure_clause
from app.services.publish_failure_codes import may_be_live
from app.services.posts.provenance import COPY_SOURCE, is_agent_write
from app.services.coded_http_error import (
    APPROVED_COPY_REVIEW,
    DELIVERY_CHANGED,
    DELIVERY_SUPERSEDED,
    RECONNECT_REQUIRED,
    THREAD_PART_LIVE,
    CodedHTTPException,
)

logger = logging.getLogger(__name__)

# The alert anchor publisher.notify_scheduled_failure writes for a scheduled row.
FAILURE_DEDUP_PREFIX = "scheduled_post:"

# Statuses a parent post can be in while one of its deliveries is re-armed. Both
# have to go back to 'scheduled' or the post is invisible in the tab that owns it.
REARM_POST_STATUSES = ("draft", "archived")


# Every publish path (manual, direct, batch, re-arm) refuses a dead account with
# this one error: the same words, the code and the handle a client reads.
def reconnect_required(connection: SocialConnection | None) -> CodedHTTPException:
    from app.services.cloud_accounts import on_cloud, reconnect_there

    if on_cloud(connection):
        return reconnect_there(connection)
    handle = getattr(connection, "platform_username", None)
    # A chat with no @username (Telegram) is named by its title.
    name = getattr(connection, "platform_display_name", None)
    return CodedHTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"Reconnect @{handle} before publishing" if handle
            else f"Reconnect {name} before publishing" if name
            else "Reconnect the account before publishing"
        ),
        code=RECONNECT_REQUIRED,
        fields={"handle": handle, "platform": getattr(connection, "platform", None)},
    )


def holds_published_parts(sp: ScheduledPost) -> bool:
    """Whether this row is the record of thread parts that are already live."""
    return (sp.published_part_count or 0) > 0


def changed_refusal(sp: ScheduledPost) -> CodedHTTPException:
    """The 409 ``delivery_changed`` naming where the row stands now."""
    return CodedHTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This delivery changed in the meantime. Reload to see it.",
        code=DELIVERY_CHANGED,
        fields={"status": sp.status},
    )


def refuse_unless_as_read(sp: ScheduledPost, *, expect_status=None, expect_scheduled_at=None) -> None:
    """409 ``delivery_changed`` when the caller's read of this row no longer holds.

    The calendar's Undo writes back a time only while the row is still where its
    move left it: pending at the moved-to time. Call with ``sp`` read under its
    delivery lock (the write's own); ``None`` checks nothing.
    """
    changed = (expect_status is not None and sp.status != expect_status) or (
        expect_scheduled_at is not None
        and (sp.scheduled_at is None or sp.scheduled_at != expect_scheduled_at)
    )
    if changed:
        raise changed_refusal(sp)


def refuse_superseded(db: Session, sp: ScheduledPost) -> None:
    """409 ``delivery_superseded`` when this failed row is history: the post went
    out on its account after the attempt failed (``delivery_supersede``).

    Re-timing, retrying or publishing it now would post the same content there
    a second time — an old tab's Retry, an API call, a chat's retry. A new
    delivery (the composer's new time, ``schedule_draft``) is the way to post it
    again. Call under the row's delivery lock; a row not failed passes.
    """
    if is_superseded(db, sp):
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This delivery failed, but the post went out on this account later. "
                "Schedule it again to post it a second time."
            ),
            code=DELIVERY_SUPERSEDED,
            fields={"status": "superseded"},
        )


#: Rows a re-time puts back to pending (the re-arm).
REARMED_BY_RETIME_STATUSES = ("failed", "cancelled", "skipped", "reminded")


def refuse_approved_copy_release(
    sp: ScheduledPost, *, statuses: Optional[tuple] = REARMED_BY_RETIME_STATUSES
) -> None:
    """409 ``approved_copy_review`` when re-timing this row would re-arm it and
    release the copy approved in an AI app (``release_confirmed_snapshot``).

    A time-only gesture (the calendar's drag, Reschedule, Retry, Publish now)
    promises a new time, never new copy: the owner reviews the copy in the
    composer, whose save is the owner's edit that releases it. ``statuses``:
    the row statuses the gesture releases in (``None``: any — a Publish now
    adopts the row whatever it was). Call under the row's delivery lock.
    """
    if (
        (statuses is None or sp.status in statuses)
        and sp.parts_confirmed_at is not None
        and not holds_published_parts(sp)
    ):
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This delivery was approved in an AI app. Open the post to review the copy before retrying.",
            code=APPROVED_COPY_REVIEW,
        )


def require_removable(sp: ScheduledPost) -> None:
    """Refuse to delete a failed row that holds already-published parts.

    The row is the only record of the parts that DID go live (platform_post_ids +
    the cursor). Deleting it orphans them on the platform, and a later "Post to
    @x" or duplicate publishes part 1 a second time.
    """
    if holds_published_parts(sp):
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Part of this thread is already live. Cancel it instead to "
            "keep the record.",
            code=THREAD_PART_LIVE,
        )


def clear_failure_alert(db: Session, user_id, scheduled_post_id) -> int:
    """Re-arm the dedup for this row's publish-failure alert. Does not commit."""
    return notifications.clear_notification(
        db,
        user_id,
        type="post_failed",
        dedup_key=f"{FAILURE_DEDUP_PREFIX}{scheduled_post_id}",
    )


def rearm_parent_post(db: Session, post_id, user_id) -> bool:
    """Put a draft/archived parent post back in the Scheduled tab. No commit."""
    post = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user_id)
        .first()
    )
    if post is None or post.status not in REARM_POST_STATUSES:
        return False
    post.status = "scheduled"
    return True


def rearm_delivery(db: Session, *, user_id, sp: ScheduledPost) -> None:
    """Owner-requested PATCH recovery, preserving the original checkpoint."""
    adopt_owner_delivery(sp, user_id=user_id)
    clear_failure_alert(db, user_id, sp.id)
    rearm_parent_post(db, sp.post_id, user_id)


def adopt_owner_delivery(sp: ScheduledPost, *, user_id) -> None:
    """An authenticated owner's explicit rearm replaces old AI authority.

    Never call from automatic retries or reconciliation. A row with live parts
    keeps its confirmed parts, settings and cursor exactly as the owner sees
    them, and the worker resumes that snapshot. A row with nothing live is the
    owner's to send as the draft now stands (``release_confirmed_snapshot``):
    a snapshot naming media the owner since replaced only fails again.
    """
    if sp.user_id != user_id:
        raise ValueError("Delivery owner mismatch")
    from app.services.publish import async_delivery

    async_delivery.rearm(sp)  # an ended transfer's checkpoint: what its provider keeps
    if sp.mcp_grant_id is not None or is_agent_write(sp.created_via) or sp.created_via == COPY_SOURCE:
        sp.mcp_grant_id = None
        sp.mcp_grant_token_version = None
        sp.created_via = "web"
    release_confirmed_snapshot(sp)


#: Rows an owner's edit hands back to the live draft: waiting or failed, never
#: one a worker holds (``publishing``) or one already settled.
OWNER_RELEASABLE_STATUSES = ("pending", "reminded", "failed")


def release_confirmed_snapshot(sp: ScheduledPost) -> bool:
    """Drop the MCP-confirmed copy of a row with nothing live. No commit.

    ``parts_confirmed_at`` makes the snapshot authoritative at send time
    (``tasks/publisher/parts.py``) so an AI app cannot send an edit the owner
    never confirmed. An owner acting in the web app on the current draft is
    that confirmation, so the row returns to the web composer's contract: the
    publisher sends the current draft and writes its own record. A row with
    published parts keeps its snapshot — it is the record of the live prefix.
    Call ``adopt_owner_delivery`` with it: an MCP row without a confirmed
    snapshot is refused by ``mcp_delivery_denial``.
    """
    if holds_published_parts(sp):
        return False
    from app.services.publish import async_delivery

    sp.parts_confirmed_at = None
    sp.resolved_parts = None
    # options.py reads it only beside parts_confirmed_at; cleared so no row
    # carries an approved audience the owner's edit replaced. An async
    # transfer's checkpoint stays (``async_delivery.checkpoints_of``): it names
    # what the network already holds, and a retry without it posted a second
    # copy (a YouTube video id wiped by an owner's save).
    from app.services.publish_credits import PRICING_VERSION

    sp.confirmed_settings = {**async_delivery.checkpoints_of(sp.confirmed_settings), "pricing_version": PRICING_VERSION}
    return True


def release_for_owner_edit(db: Session, *, user_id, post_id) -> int:
    """An owner's web edit of a post releases its MCP-frozen deliveries.

    Call from the web edit routes BEFORE the edit's own service, in the same
    session: the service's commit commits both, its error rolls both back.
    Lock order is the one every delivery writer takes (account → post → delivery,
    ``dispatch_direct_publish``): the post aggregate first (which the edit takes
    anyway), then the advisory delivery locks, then the rows, re-read under
    their locks so a row a worker claimed meanwhile is left alone. Never call
    from MCP tools: an AI edit is exactly what the freeze keeps out. Returns how
    many rows were released.
    """
    from app.services.posts.locking import lock_post
    from app.services.publish.locks import take_delivery_lock

    frozen = (
        ScheduledPost.post_id == post_id,
        ScheduledPost.user_id == user_id,
        ScheduledPost.status.in_(OWNER_RELEASABLE_STATUSES),
    )

    def frozen_connection_ids() -> set:
        return {
            connection_id
            for (connection_id,) in db.query(ScheduledPost.social_connection_id).filter(*frozen)
        }

    # Unlocked cheap exit: an edit of a post with nothing frozen takes no lock here.
    if not frozen_connection_ids():
        return 0
    # The post row BEFORE the delivery locks.
    if not lock_post(db, user_id, post_id):
        return 0
    # Re-read under the post lock: it only picks which advisory locks to take,
    # and every writer that freezes a row holds this post lock first.
    for connection_id in sorted(frozen_connection_ids(), key=str):
        take_delivery_lock(db, user_id, post_id, connection_id)
    rows = (
        db.query(ScheduledPost)
        .filter(*frozen)
        .order_by(ScheduledPost.id)
        .with_for_update()
        .populate_existing()
        .all()
    )
    released = 0
    for sp in rows:
        if holds_published_parts(sp):
            continue
        adopt_owner_delivery(sp, user_id=user_id)
        released += 1
    if released:
        logger.info(
            "Owner edit of post %s released %d confirmed deliveries", post_id, released
        )
    return released


def connection_needs_reconnect(connection: SocialConnection | None) -> bool:
    """Whether this account cannot publish until the user reconnects it."""
    if connection is None:
        return False
    from app.services.dead_connection_deliveries import needs_reconnect

    if needs_reconnect(
        connection.platform,
        connection.token_status,
        connection.auth_version,
        getattr(connection, "token_expires_at", None),
    ):
        return True
    # Anything else non-'valid' (a provider state we do not model yet) is also a
    # reconnect as far as publishing is concerned — /publish-tasks/batch has
    # always refused on it.
    return bool(connection.token_status) and connection.token_status != "valid"


def gate_publish_now(db: Session, user: User, sp: ScheduledPost) -> None:
    from app.services.publish.rearm_gate import gate_publish_now as gate

    gate(db, user, sp)


def rearm_connection_failures(
    db: Session, user: User, connection_id: UUID, *, now: datetime | None = None
) -> list[ScheduledPost]:
    """Put every failed delivery on one account back in the queue.

    The account's reconnect is the moment those rows became publishable again,
    and nothing led the user back to them: the auth-failure alert points at
    /accounts, and reconnecting touched no delivery. Overdue rows are moved to
    ``now + 60s`` rather than fired instantly, so the user can still cancel and
    so the scheduler picks them up on its normal tick.

    Three kinds of row are deliberately left behind: an ``auto`` row whose (post,
    account) is already claimed by a live ``publish_tasks`` delivery, a failure a
    later delivery to the account superseded (``delivery_supersede``), and one the
    network never confirmed (``may_be_live``: it may be out already). Returns only the rows
    actually re-armed, so the caller's response lists exactly those.
    """
    from app.services.posts.locking import lock_post
    from app.services.publish.claims import live_publish_claim
    from app.services.publish.locks import take_delivery_lock

    now = now or datetime.now(timezone.utc)
    # The lock keys first, unlocked: this read only picks which locks to take,
    # and a row's post_id and social_connection_id are never updated by any
    # path. Then the one order every delivery writer takes (account → post →
    # delivery → rows, `publish/locks.lock_post_delivery`): each candidate post's
    # row, sorted, then one delivery lock per post (the account is fixed),
    # sorted, then the rows. Sorted so two concurrent re-arms of the same
    # account cannot deadlock on each other; posts first because the re-arm
    # puts a draft/archived post back in Scheduled (`rearm_parent_post`) and a
    # publish of that post holds its row while it waits for the delivery lock.
    candidate_post_ids = {
        post_id
        for (post_id,) in db.query(ScheduledPost.post_id).filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id == connection_id,
            # A failure a later delivery to this account replaced stays failed:
            # re-arming it posts the same content twice.
            live_failure_clause(),
        )
    }
    if not candidate_post_ids:
        return []
    # A post that no longer resolves has no rows left to re-arm (they cascade).
    locked_post_ids = [
        post_id
        for post_id in sorted(candidate_post_ids, key=str)
        if lock_post(db, user.id, post_id)
    ]
    for post_id in locked_post_ids:
        take_delivery_lock(db, user.id, post_id, connection_id)

    rows = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id == connection_id,
            live_failure_clause(),
            ScheduledPost.post_id.in_(locked_post_ids),
        )
        .with_for_update()
        .order_by(ScheduledPost.scheduled_at.asc())
        .all()
    )
    rows = [row for row in rows if not may_be_live(row.failure_code, row.media_reason)]
    if not rows:
        # The advisory locks and this read's row locks are transaction-scoped:
        # end the transaction rather than carrying them out of the decision.
        db.rollback()
        return []

    # The OTHER table. Re-arming an `auto` row to `pending` hands it the delivery
    # claim on its (post, account), so a `publish_tasks` row already pending or in
    # flight for that pair would make this a double send — invisible to either
    # table's own uniqueness (`services/publish/claims.py`). Such a row is LEFT
    # failed rather than refusing the whole reconnect: the other rows on this
    # account are unrelated and the in-flight publish is that post's delivery.
    # The user sees it stay failed, and can re-arm it once the publish settles.
    # A `reminder` row is never a claim, so it is never skipped here.
    claimed_elsewhere = [
        row
        for row in rows
        if row.mode == "auto"
        and live_publish_claim(db, row.post_id, connection_id) is not None
    ]
    if claimed_elsewhere:
        logger.info(
            "Re-arm skipped %d delivery row(s) on connection %s: a direct "
            "publish already holds the claim",
            len(claimed_elsewhere),
            connection_id,
        )
        skipped_ids = {row.id for row in claimed_elsewhere}
        rows = [row for row in rows if row.id not in skipped_ids]
    if not rows:
        db.rollback()
        return []

    # A partially published thread row is re-armed too: the publisher resumes at
    # its cursor and sends only the unpublished tail.
    due_at = now + timedelta(seconds=60)
    for row in rows:
        scheduled_at = row.scheduled_at
        if scheduled_at is not None and scheduled_at.tzinfo is None:
            scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
        if scheduled_at is None or scheduled_at <= now:
            row.scheduled_at = due_at
        row.status = "pending"
        row.retry_count = 0
        row.last_error = None
        row.failure_code = None
        row.media_reason = None
        row.next_retry_at = None
        row.cancel_requested_at = None
        adopt_owner_delivery(row, user_id=user.id)
        clear_failure_alert(db, user.id, row.id)
    for post_id in dict.fromkeys(row.post_id for row in rows):
        rearm_parent_post(db, post_id, user.id)
    db.commit()
    for row in rows:
        db.refresh(row)
    return rows
