"""Write path of ``/v1/scheduled-posts``: create (``POST /``) and ``PATCH /{id}``.

Moved out of ``api/routes/scheduled_posts.py`` — the route keeps
its HTTP wrapper (the rollback that ends the transaction on any exception) and
calls these. The bodies still speak HTTP (``HTTPException``, the 202
``JSONResponse`` of a mid-publish cancel) because that is what they were; the
move changed no behaviour.

**Lock order** — the one every delivery writer takes (``publish/locks.py``,
``lock_post_delivery``): account pace lock → post row → advisory delivery lock →
``scheduled_posts`` rows. PATCH and its Back-to-Draft cancel take it below.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.schemas.scheduled_post import (
    CreateScheduledPostsRequest,
    CreateScheduledPostsResponse,
    ScheduledPostResponse,
    UpdateScheduledPostRequest,
)
from app.services import delivery_rearm, publish_credits
from app.services.media import refresh_media_retention_after_publish
from app.services.plan_limits import check_scheduled_posts_limit
from app.services.post_status import reconcile_post_scheduled_status
from app.services.publish import (
    ACTIVE_DELIVERY_STATUSES,
    DeliveryClaimConflict,
    account_pace_lock,
    cancel_scheduled_post,
    live_publish_claim,
    load_post_for_schedule,
    lock_for_cancel,
    schedule_post,
)
from app.services.publish.locks import lock_post_delivery
from app.services.scheduled_posts_serialize import _scheduled_post_to_response
from app.services.schedule_token_check import (
    arms_auto,
    owned_connections,
    verify_schedule_tokens,
)


# Statuses PATCH revives to 'pending' when it is given a new time. None of them
# holds a delivery claim, so an `auto` row leaving one GAINS the claim on its
# (post, account) — which is what has to be checked against the other table
# (services/publish/claims.py). Read by the revive itself, below.
REVIVED_BY_RETIME_STATUSES = ("failed", "cancelled", "skipped", "reminded")


def _create_scheduled_posts(
    body: CreateScheduledPostsRequest, current_user: User, db: Session
) -> CreateScheduledPostsResponse:
    # HTTP concerns only: load (and lock) the post, then hand the whole rule set
    # to the shared service, which is also what the MCP `schedule_draft` tool
    # calls — so the dedupe rule, the plan cap, the credit gate and the parent
    # post's status transition cannot drift between the two surfaces.
    #
    # The free live token check first, before the post row lock: it may call a
    # provider, and no lock is held across one.
    preview_url = None
    if body.mode == "auto":
        connections = owned_connections(
            db, current_user.id, (e.social_connection_id for e in body.entries)
        )
        # TikTok beside other accounts: the others are scheduled, the composer
        # opens the creator's confirmation for TikTok.
        from app.services.publish.schedule_when import resolve_next_slot
        from app.services.publish.tiktok_consent import defer_mixed

        tiktok = {c.id: c for c in connections if c.platform == "tiktok"}
        # A "next free slot" entry: the confirmation starts at that slot, never at "post now".
        entries, preview_url = defer_mixed(
            current_user, body.post_id, body.entries, lambda e: tiktok.get(e.social_connection_id),
            lambda e: e.scheduled_at or resolve_next_slot(db, tiktok[e.social_connection_id]),
        )
        body = body.model_copy(update={"entries": entries})
        verify_schedule_tokens(
            db, [c for c in connections if any(e.social_connection_id == c.id for e in entries)],
        )
    # An entry placed in the account's next free slot holds that account's pace
    # lock until the insert commits, so two requests cannot take one slot.
    # Taken before the post row lock: the order ``locks.account_pace_lock`` sets.
    # Transaction-scoped, so it outlives the ``with``.
    for connection_id in sorted(
        {e.social_connection_id for e in body.entries if e.when is not None}, key=str
    ):
        with account_pace_lock(db, current_user.id, connection_id):
            pass
    post = load_post_for_schedule(db, current_user, body.post_id)
    result = schedule_post(
        db,
        current_user,
        post,
        body.entries,
        mode=body.mode,
        created_via="web",
        source=body.source,
        warn_pace=True,
    )
    responses = [_scheduled_post_to_response(sp) for sp in result.created]
    return CreateScheduledPostsResponse(
        scheduled_posts=responses,
        total=len(responses),
        limit=len(responses),
        offset=0,
        pace_warnings=result.pace_warnings,
        tiktok_preview_url=preview_url,
    )


def _cancel_requested_response(row: ScheduledPostResponse) -> JSONResponse:
    """The 202 of a cancel that reached a row already at the platform."""
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "detail": "Cancel request recorded; mid-publish cancel cannot be guaranteed.",
            "scheduled_post": row.model_dump(mode="json"),
        },
    )


def _cancel_back_to_draft(sp: ScheduledPost, current_user: User, db: Session):
    """Cancel one delivery and, when nothing else of the post is live or out,
    put the post back in Drafts (``return_to_draft``).

    The planner's "Cancel send" on an AI app's approved delivery. A cancelled
    row keeps its post in Scheduled (``derive_scheduled_status``), which is
    right for the composer and the calendar card, but a post whose approved
    sends the owner cancelled would sit there looking queued while nothing
    goes out. The MCP ``cancel_scheduled`` tool already ends a schedule
    this way; this is the same function under the same locks
    (``mcp/delivery_ops.run_cancel``): the post row, the advisory delivery
    lock, then the row re-read ``FOR UPDATE`` so its status is the committed
    one the scheduler's claim would see. Called only from PATCH, which already
    holds all three (``lock_post_delivery``); the re-read here is a no-op wait.

    The unschedule DELETES the cancelled row when the post goes back to Drafts
    (a draft has no schedule rows), so the answer is the row as it was before
    the cancel with the status it ended in; a row that survives (a sibling
    delivery is still queued) is read back as stored. A row already at the
    platform answers the route's own 202.
    """
    row_id = sp.id
    locked = lock_for_cancel(db, current_user, row_id)
    if locked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )
    if locked.status not in ("pending", "reminded", "failed", "publishing"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel a scheduled post with status '{locked.status}'.",
        )
    before = _scheduled_post_to_response(locked)
    outcome = cancel_scheduled_post(db, current_user, locked, return_to_draft=True)
    db.expire_all()
    kept = db.get(ScheduledPost, row_id)
    if kept is None:
        return before.model_copy(
            update={"status": outcome["status"], "next_retry_at": None}
        )
    response = _scheduled_post_to_response(kept)
    if outcome["status"] == "cancel_requested":
        return _cancel_requested_response(response)
    return response


def _update_scheduled_post(
    scheduled_post_id: UUID,
    body: UpdateScheduledPostRequest,
    current_user: User,
    db: Session,
):
    sp = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.id == scheduled_post_id,
            ScheduledPost.user_id == current_user.id,
        )
        .first()
    )
    if not sp:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )

    # Arming an Auto-publish delivery needs a live account: the free live token
    # check runs here, before the advisory lock below — no lock is held across a
    # provider call. `validate_retime` re-runs the stored-state half
    # under the lock.
    if sp.social_connection and sp.social_connection.platform == "tiktok" and (body.mode or sp.mode) == "auto" and (body.scheduled_at or body.mode == "auto"):
        from app.services.publish.tiktok_consent import preview_required

        raise preview_required(current_user, sp.post_id, sp.social_connection, body.scheduled_at or sp.scheduled_at)
    if arms_auto(body.mode, sp.mode, body.scheduled_at) and sp.social_connection:
        # A pending auto row only moves: it keeps its admission (``validate_retime``).
        retimed = sp.mode == "auto" and sp.status == "pending"
        verify_schedule_tokens(
            db, [sp.social_connection], retimed_ids=[sp.social_connection_id] if retimed else (),
        )

    # Reviving this row, or flipping it to auto-publish, hands it a live delivery
    # claim on its (post, account) — so take the one advisory lock every writer of
    # an active delivery takes, BEFORE reading the status those transitions are
    # gated on (services/publish/locks.py). The post row first: a revive puts a
    # draft/archived post back in Scheduled and a Back-to-Draft cancel unschedules
    # it, and a publish of the same post holds the post row while it waits for
    # this delivery lock — the order `lock_post_delivery` names.
    if not lock_post_delivery(db, current_user.id, sp.post_id, sp.social_connection_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )
    # And re-read the row FOR UPDATE: publish-now flips a row to `publishing`
    # under this advisory lock, but the scheduler's claim takes only the row lock
    # (`lock_for_cancel`), so the status read above can be stale — and reviving or
    # moving a row already in flight is the double send this gate exists to stop.
    locked = lock_for_cancel(db, current_user, scheduled_post_id)
    if locked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled post not found",
        )
    sp = locked
    # The caller's read, under both locks and before any branch writes: a move,
    # Retry, cancel or Undo of a row cancelled, moved or published since writes
    # nothing.
    delivery_rearm.refuse_unless_as_read(
        sp, expect_status=body.expect_status, expect_scheduled_at=body.expect_scheduled_at
    )

    if body.scheduled_at is not None:
        # A re-time revives a failed row: never one a later delivery replaced.
        delivery_rearm.refuse_superseded(db, sp)

    if body.return_to_draft:
        return _cancel_back_to_draft(sp, current_user, db)

    # Special-case: user wants to cancel a row that's already mid-publish.
    # The rules are `services/publish/cancel.py`'s, not a second copy of them
    # here — a row sitting out a retry backoff with nothing live yet
    # is really cancelled (answering 202 there published the post minutes after
    # the user stopped it), and a partially published thread cannot be
    # un-published so only the request is recorded. The MCP `cancel_scheduled`
    # tool ends a delivery through the same function, which is the point. The
    # 202 body stays here: it is this endpoint's HTTP shape, and a
    # `cancel_requested` outcome is what asks for it.
    if (
        body.status is not None
        and body.status.value == "cancelled"
        and sp.status == "publishing"
    ):
        outcome = cancel_scheduled_post(db, current_user, sp)
        db.refresh(sp)
        if outcome["status"] == "cancel_requested":
            return _cancel_requested_response(_scheduled_post_to_response(sp))
        return _scheduled_post_to_response(sp)

    revived_now = (
        body.scheduled_at is not None and sp.status in REVIVED_BY_RETIME_STATUSES
    )
    # The same table: a re-arm (a released or failed row given a time) or a mode
    # change must not leave two active rows on one (post, account) — cancel X,
    # schedule X again for Friday, then drag the old cancelled X row to Thursday
    # would publish twice. Read under the advisory lock every scheduler of this
    # (post, account) takes. Before the approved-copy review below: that review
    # opens the composer on this account, which would focus the other row.
    if revived_now or body.mode is not None:
        conflicting_row = (
            db.query(ScheduledPost.id)
            .filter(
                ScheduledPost.id != sp.id,
                ScheduledPost.post_id == sp.post_id,
                ScheduledPost.social_connection_id == sp.social_connection_id,
                ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
            )
            .first()
        )
        if conflicting_row:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This account already has another active delivery for this "
                    "post. Cancel one delivery first."
                ),
            )

    if body.keep_approved_copy and body.scheduled_at is not None:
        delivery_rearm.refuse_approved_copy_release(sp)

    if sp.status not in ("pending", "reminded", "failed", "cancelled", "skipped"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot modify a scheduled post with status '{sp.status}'. "
            "Only pending, reminded, failed, cancelled, or skipped posts can be updated.",
        )

    prospective_mode = body.mode or sp.mode
    # The same two validations the AI-app re-time runs, in one place
    # (`services/publish/retime.py`) so the calendar and `bulk_deliveries
    # action=reschedule` cannot drift apart. The media preflight kept its own
    # condition: it runs only when this request actually arms an auto delivery.
    if body.mode is not None or body.scheduled_at is not None:
        from app.services.publish.retime import validate_retime

        validate_retime(
            db,
            sp,
            prospective_mode=prospective_mode,
            check_media=body.mode == "auto" or body.scheduled_at is not None,
        )

    # The OTHER table, before the cap and the credit gate so a refusal costs the
    # user nothing. Reviving a row to `pending`, or flipping it to `auto`, gives it
    # the delivery claim on its (post, account) — and the competing claim can be a
    # `publish_tasks` row, which neither the same-table check above nor either
    # table's uniqueness can see, so both deliveries reach the platform
    # (services/publish/claims.py). Read under the advisory lock taken above, which
    # is the lock `dispatch_direct_publish` holds around its own guard-and-insert.
    #
    # Not gated: a re-time of a row that ALREADY holds the claim (it is still one
    # delivery), and anything ending in `reminder` mode (nothing delivers a
    # reminder, so counting it would make "Remind to post" undeliverable).
    # `live_publish_claim` reads `publish_tasks` only, so this row can never
    # refuse itself.
    # A mode flip only creates a claim out of a row that is already `pending`:
    # that is the one status where `auto` means "the scheduler will deliver this"
    # (`claims._scheduled_claim_clause`). Flipping a cancelled or reminded row
    # arms nothing until it is also re-timed, which is the branch above.
    flips_to_auto = (
        body.mode == "auto" and sp.mode != "auto" and sp.status == "pending"
    )
    if prospective_mode == "auto" and (revived_now or flips_to_auto):
        claim = live_publish_claim(db, sp.post_id, sp.social_connection_id)
        if claim is not None:
            raise DeliveryClaimConflict(claim)

    # Allowance and credits are checked before anything is mutated, and each is
    # charged once however many things this request changes.
    #
    # Reviving a cancelled/skipped row re-occupies a slot it had RELEASED (those
    # statuses are excluded from the scheduled-posts cap count), so re-check the
    # cap before flipping it back to pending — otherwise a user at their cap
    # could revive released rows indefinitely. 'failed' already counts toward the
    # cap, so reviving it adds nothing and is NOT gated.
    revives_released = body.scheduled_at is not None and sp.status in (
        "cancelled",
        "skipped",
    )
    if revives_released:
        check_scheduled_posts_limit(db, current_user, adding=1)
    # Same reminder exemption as creation, keyed off the mode the row will HAVE
    # after this request: reviving or keeping a reminder costs nothing to
    # deliver, because nothing is ever delivered. Flipping a reminder to
    # Auto-publish, though, IS a new delivery we will have to pay for — without
    # that gate an out-of-credits user was told "Schedule updated" and the
    # delivery failed silently at send time.
    if (revives_released and prospective_mode == "auto") or (
        body.mode == "auto" and sp.mode != "auto"
    ):
        publish_credits.require_publish_credits(db, current_user, scheduled=True,
            prices=[publish_credits.post_price(db, current_user, sp.post, sp.social_connection)])

    if body.scheduled_at is not None:
        sp.scheduled_at = body.scheduled_at
        # Reset to pending if rescheduling a failed/cancelled/skipped/reminded post.
        # For 'reminded', re-arming to pending lets the scan nudge again at the new
        # time (it is not a "released" status, so it isn't cap-rechecked above).
        if sp.status in ("failed", "cancelled", "skipped", "reminded"):
            sp.status = "pending"
            sp.retry_count = 0
            sp.last_error = None
            sp.failure_code = None
            sp.media_reason = None
            sp.next_retry_at = None
            sp.cancel_requested_at = None
            # The row is live again: re-arm its failure alert and put a
            # draft/archived parent post back in the Scheduled tab, exactly as
            # the create route and the delivery plan already do.
            delivery_rearm.rearm_delivery(db, user_id=current_user.id, sp=sp)

    # Switch publish mode (auto <-> reminder). The status gate above already
    # restricts this to modifiable rows, so finalized posts can't be flipped.
    if body.mode is not None:
        if body.mode == "auto" and sp.mode != "auto":
            delivery_rearm.adopt_owner_delivery(sp, user_id=current_user.id)
        sp.mode = body.mode

    if body.status is not None:
        new_status = body.status.value
        if new_status not in ("cancelled", "skipped", "published"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only 'cancelled', 'skipped', or 'published' status is "
                "allowed via update",
            )
        if new_status in ("skipped", "published"):
            # Skip = gave up on an un-published reminder; published = the user
            # posted it manually (reminder mode never auto-publishes). Both apply
            # only to an active (pending or already-nudged 'reminded') reminder row.
            if sp.status not in ("pending", "reminded") or sp.mode != "reminder":
                verb = "skipped" if new_status == "skipped" else "marked as published"
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Only an active reminder can be {verb}.",
                )
        else:  # cancelled — pending/reminded/failed only (publishing handled above)
            if sp.status not in ("pending", "reminded", "failed"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot cancel a scheduled post with status '{sp.status}'.",
                )
        sp.status = new_status
        sp.next_retry_at = None
        if new_status == "published":
            # Manual publish: record the time, mirroring the publisher task. No
            # platform dispatch — the user already posted it themselves.
            sp.published_at = datetime.now(timezone.utc)
            refresh_media_retention_after_publish(db, sp.post_id, sp.published_at)
        db.flush()

        # Cancelled/skipped rows keep the parent post in 'scheduled' (they stay
        # visible with status chips); this reconcile only archives the post when
        # a published row exists. Deleting rows is what drops a post back to
        # draft — see reconcile_post_scheduled_status.
        reconcile_post_scheduled_status(db, sp.post_id)

    db.commit()
    db.refresh(sp)
    return _scheduled_post_to_response(sp)
