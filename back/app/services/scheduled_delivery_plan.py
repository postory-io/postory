"""Transactional mutations for a post's multi-account delivery plan."""

from collections import Counter
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.scheduled_post import UpdateDeliveryPlanRequest
from app.services import delivery_rearm, plan_limits
from app.services.plan_limits import check_scheduled_posts_limit, get_billing_period
from app.services.publish.claims import DeliveryClaimConflict, live_publish_claim
from app.services.publish.locks import account_pace_lock, take_delivery_lock
from app.services.publish.schedule_when import (
    is_next_slot,
    pace_warning,
    require_slots_on,
    resolve_next_slot,
)
from app.services.publish_credits import priced_settings, require_publish_credits
from app.services.post_status import reconcile_post_scheduled_status
from app.services.schedule_token_check import arms_auto, require_credentials
from app.services.networks.registry import require_publishing_enabled


ACTIVE_STATUSES = ("pending", "publishing", "reminded")
EDITABLE_STATUSES = ("pending", "reminded", "failed", "cancelled", "skipped")
REMOVABLE_STATUSES = ("cancelled", "failed", "skipped")
RELEASED_STATUSES = ("cancelled", "skipped")
#: A row an update with a time revives: it claims a new delivery.
REVIVED_STATUSES = ("failed", "cancelled", "skipped", "reminded")
SCHEDULABLE_POST_STATUSES = (
    "draft",
    "scheduled",
    "session_shadow",
    "archived",
)


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _refuse_partial_group(all_rows, rows_by_id, body: UpdateDeliveryPlanRequest) -> None:
    """409 ``delivery_changed`` when a row the mover did not name shares the time it
    moves from: an account added to the card after it was read, or one gone out since."""
    from app.services.studio_plan_group import source_rows

    moved = [rows_by_id[entry.scheduled_post_id] for entry in body.update if entry.scheduled_at is not None]
    left = next((row for row in source_rows(all_rows, moved) if row.id not in rows_by_id), None)
    if left is not None:
        raise delivery_rearm.changed_refusal(left)


def apply_delivery_plan(
    db: Session,
    user: User,
    post_id: UUID,
    body: UpdateDeliveryPlanRequest,
) -> tuple[list[ScheduledPost], list[UUID], int, list[dict]]:
    """Validate and apply all delivery-plan changes with exactly one commit.

    Active cancellation deliberately stays outside this operation: publishing
    cancellation is best-effort and has a distinct 202 response, while pending
    cancellation requires explicit confirmation in the composer. This endpoint
    only removes rows that the existing DELETE endpoint may remove.

    A create entry with ``when: "next_slot"`` takes the account's next free
    posting slot. An explicit new or changed time that breaks the account's
    pace is applied and returned as a warning (the fourth item,
    ``schedule_when.pace_warning``).
    """
    # The pace lock of every account placed in its next slot, before the post
    # row lock (the order ``locks.account_pace_lock`` sets); transaction-scoped,
    # so it holds until the one commit below.
    for connection_id in sorted(
        {entry.social_connection_id for entry in body.create if entry.when is not None},
        key=str,
    ):
        with account_pace_lock(db, user.id, connection_id):
            pass
    locked_post_id = (
        db.query(Post.id)
        .filter(Post.id == post_id, Post.user_id == user.id)
        .with_for_update()
        .scalar()
    )
    post = db.query(Post).filter(Post.id == locked_post_id).first() if locked_post_id else None
    if post is None:
        raise _not_found("Post not found")

    update_ids = [entry.scheduled_post_id for entry in body.update]
    remove_ids = list(body.remove_ids)
    if len(set(update_ids)) != len(update_ids):
        raise _conflict("The delivery plan contains the same update more than once.")
    if len(set(remove_ids)) != len(remove_ids):
        raise _conflict("The delivery plan contains the same removal more than once.")
    if set(update_ids).intersection(remove_ids):
        raise _conflict("A scheduled delivery cannot be updated and removed together.")

    touched_ids = set(update_ids).union(remove_ids)
    # The advisory delivery lock, before the `scheduled_posts` row locks below.
    # It is the lock `dispatch_direct_publish` holds, so taking it here is what
    # lets this path see a direct publish in flight (and it see us) instead of
    # both writing a live delivery for the same (post, account).
    #
    # The order every delivery writer takes (`publish/locks.lock_post_delivery`):
    # the post row above, then these advisory locks, then the row locks — as
    # `POST /{id}/publish-now` does; acquiring them the other way round here
    # would be a deadlock on the pair. The key pre-read is unlocked
    # because it only picks lock keys, and a row's `social_connection_id` is
    # never updated by any path.
    claim_connection_ids = set(entry.social_connection_id for entry in body.create)
    if touched_ids:
        claim_connection_ids.update(
            connection_id
            for (connection_id,) in db.query(ScheduledPost.social_connection_id).filter(
                ScheduledPost.id.in_(touched_ids)
            )
            if connection_id is not None
        )
    for connection_id in sorted(claim_connection_ids, key=str):
        take_delivery_lock(db, user.id, post_id, connection_id)

    touched_rows = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.id.in_(touched_ids))
        .with_for_update()
        .all()
        if touched_ids
        else []
    )
    rows_by_id = {row.id: row for row in touched_rows}
    missing_ids = touched_ids.difference(rows_by_id)
    if missing_ids or any(
        row.user_id != user.id or row.post_id != post_id for row in touched_rows
    ):
        # Do not disclose whether another user's row exists.
        raise _not_found("One or more scheduled deliveries were not found for this post.")

    # The caller's read of each row, under the locks just taken: one that no
    # longer holds refuses the whole plan (a group's Undo is all or nothing).
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        delivery_rearm.refuse_unless_as_read(
            row, expect_status=entry.expect_status, expect_scheduled_at=entry.expect_scheduled_at
        )
        if entry.scheduled_at is not None:
            delivery_rearm.refuse_superseded(db, row)
        if body.keep_approved_copy and entry.scheduled_at is not None:
            delivery_rearm.refuse_approved_copy_release(row)
    for expected in body.expect_removed:
        delivery_rearm.refuse_unless_as_read(
            rows_by_id[expected.scheduled_post_id],
            expect_status=expected.expect_status,
            expect_scheduled_at=expected.expect_scheduled_at,
        )
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        if row.status not in EDITABLE_STATUSES:
            raise _conflict(
                f"Cannot update a scheduled delivery with status '{row.status}'. "
                "Refresh the post and try again."
            )
    for row_id in remove_ids:
        row = rows_by_id[row_id]
        if row.status not in REMOVABLE_STATUSES:
            if row.status == "publishing":
                detail = (
                    "This delivery is already publishing. Request cancellation "
                    "separately because it may still go live."
                )
            else:
                detail = "Cancel the active delivery before removing it from the plan."
            raise _conflict(detail)
        # A failed thread row that already landed part 1 is the only record of
        # those live parts. Unchecking the account in the composer would drop it
        # and leave them orphaned on the platform.
        delivery_rearm.require_removable(row)

    if body.create and post.status not in SCHEDULABLE_POST_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot schedule a post with status '{post.status}'.",
        )

    create_connection_ids = [entry.social_connection_id for entry in body.create]
    if len(set(create_connection_ids)) != len(create_connection_ids):
        raise _conflict("A delivery plan can contain only one new row per account.")
    connections = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id.in_(create_connection_ids),
            SocialConnection.user_id == user.id,
        )
        .all()
        if create_connection_ids
        else []
    )
    connections_by_id = {connection.id: connection for connection in connections}
    if set(create_connection_ids).difference(connections_by_id):
        raise _not_found("One or more social connections were not found.")
    # Next-slot entries on slots-off accounts: the whole plan refused.
    slot_ids = {entry.social_connection_id for entry in body.create if is_next_slot(entry)}
    if slot_ids:
        require_slots_on(db, [connections_by_id[cid] for cid in slot_ids])
    suspended_ids = plan_limits.suspended_connection_ids(db, user)
    if suspended_ids.intersection(create_connection_ids):
        raise _conflict(plan_limits.suspended_connection_message(user))

    # Lock every row for the post before checking the final active-destination
    # invariant. The post lock also serializes this with the legacy create API.
    all_rows = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.post_id == post_id)
        .with_for_update()
        .all()
    )
    if body.expect_whole_group:
        _refuse_partial_group(all_rows, rows_by_id, body)
    active_counts = Counter(
        row.social_connection_id for row in all_rows if row.status in ACTIVE_STATUSES
    )
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        if row.status in RELEASED_STATUSES or row.status == "failed":
            if entry.scheduled_at is not None:
                active_counts[row.social_connection_id] += 1
    for entry in body.create:
        active_counts[entry.social_connection_id] += 1
    if any(count > 1 for count in active_counts.values()):
        raise _conflict(
            "This post already has another active delivery for one or more "
            "selected accounts. Cancel the duplicate delivery first."
        )

    # The other table. The invariant above counts `scheduled_posts` only, so a
    # plan that gives an account a NEW auto delivery while a direct publish for
    # that same (post, account) is pending or in flight queues a second send
    # nothing can see. Only rows that gain a claim are checked: a reminder row is
    # never delivered, and an auto row that already held the claim is merely
    # being re-timed (`services/publish/claims.py`).
    claiming_connection_ids = {
        entry.social_connection_id for entry in body.create if entry.mode == "auto"
    }
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        if (entry.mode or row.mode) != "auto":
            continue
        revived = entry.scheduled_at is not None and row.status in REVIVED_STATUSES
        if revived or (entry.mode == "auto" and row.mode != "auto"):
            claiming_connection_ids.add(row.social_connection_id)
    for connection_id in sorted(claiming_connection_ids, key=str):
        claim = live_publish_claim(db, post_id, connection_id)
        if claim is not None:
            raise DeliveryClaimConflict(claim)

    from app.services.posts.repeat import refuse_in_series

    refuse_in_series(post, [connections_by_id[cid] for cid in create_connection_ids] + [
        rows_by_id[entry.scheduled_post_id].social_connection for entry in body.update
        if entry.scheduled_at is not None and rows_by_id[entry.scheduled_post_id].social_connection is not None
    ])
    auto_connections: dict[UUID, SocialConnection] = {}
    validation_connections: dict[UUID, tuple[SocialConnection, bool]] = {}
    for entry in body.create:
        connection = connections_by_id[entry.social_connection_id]
        validation_connections[entry.social_connection_id] = (
            connection,
            entry.mode == "auto",
        )
        if entry.mode == "auto" and connection.platform == "tiktok":
            from app.services.publish.tiktok_consent import preview_required

            raise preview_required(
                user, post.id, connection,
                resolve_next_slot(db, connection) if is_next_slot(entry) else entry.scheduled_at,
            )
        if entry.mode == "auto":
            auto_connections[entry.social_connection_id] = connection
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        if row.social_connection is None:
            raise _conflict(
                "A scheduled account was disconnected. Remove this delivery "
                "before updating the plan."
            )
        prospective_mode = entry.mode or row.mode
        if prospective_mode == "auto" and row.social_connection.platform == "tiktok" and (entry.scheduled_at or entry.mode == "auto"):
            from app.services.publish.tiktok_consent import preview_required

            raise preview_required(user, post.id, row.social_connection, entry.scheduled_at)
        validation_connections[row.social_connection_id] = (
            row.social_connection,
            prospective_mode == "auto",
        )
        if arms_auto(entry.mode, row.mode, entry.scheduled_at):
            auto_connections[row.social_connection_id] = row.social_connection
    # Account health before content, as publish-now orders it. The route
    # ran the live half before this transaction; this is the atomic re-check.
    for connection_id in claiming_connection_ids:
        require_publishing_enabled(auto_connections[connection_id].platform)
    require_credentials(auto_connections.values())
    if validation_connections:
        from app.services.post_delivery_validation import validate_effective_parts
        from app.services.post_plan import delivery_texts

        # Every part the delivery sends — the finisher and the first comment
        # too — as `schedule_post` and the publisher validate it.
        for connection, require_permissions in validation_connections.values():
            validate_effective_parts(
                post,
                connection,
                delivery_texts(db, post, connection),
                require_publish_permissions=require_permissions,
            )
    if auto_connections:
        from app.services.publish_media_preflight import validate_publish_media

        validate_publish_media(db, post, list(auto_connections.values()))

    # New rows and revived released rows consume allowance. A failed row already
    # consumes allowance; deleting one in this same transaction releases its
    # slot, so subtract it when it belongs to the current billing period.
    additions = len(body.create) + sum(
        1
        for entry in body.update
        if entry.scheduled_at is not None
        and rows_by_id[entry.scheduled_post_id].status in RELEASED_STATUSES
    )
    period_start, period_end = get_billing_period(user)
    released_by_removal = sum(
        1
        for row_id in remove_ids
        if rows_by_id[row_id].status == "failed"
        and period_start <= rows_by_id[row_id].created_at < period_end
    )
    # Only the AUTO ones are publishes. A reminder row is never delivered — the
    # scheduler picks up `mode == "auto"` only — so it can never reach
    # `charge_publish`, and charging the account for one would wall a free user
    # out of planning that costs nothing. Counted separately from `additions`,
    # which still governs the scheduled-posts cap: a reminder does occupy a slot.
    auto_additions = sum(1 for entry in body.create if entry.mode == "auto") + sum(
        1
        for entry in body.update
        if entry.scheduled_at is not None
        and rows_by_id[entry.scheduled_post_id].status in RELEASED_STATUSES
        and (entry.mode or rows_by_id[entry.scheduled_post_id].mode) == "auto"
    )
    # Flipping an existing reminder row to Auto-publish adds no slot (the row
    # already occupies one) but DOES add a delivery we will have to pay for. It
    # is counted separately from `auto_additions` so the slot-based clamp below
    # cannot swallow it: without this an out-of-credits user was told "Schedule
    # updated" and the delivery failed silently at send time.
    mode_switch_charges = sum(
        1
        for entry in body.update
        if entry.mode == "auto"
        and rows_by_id[entry.scheduled_post_id].mode != "auto"
        # A released row re-timed in the same entry is already in auto_additions.
        and not (
            entry.scheduled_at is not None
            and rows_by_id[entry.scheduled_post_id].status in RELEASED_STATUSES
        )
    )
    net_additions = additions - released_by_removal
    if net_additions > 0:
        check_scheduled_posts_limit(db, user, adding=net_additions)
    # Each net-new AUTO delivery is a publish the account will have to pay for on
    # a metered plan. Refused up front for the same reason as the create route:
    # better here than as a failed delivery later.
    if auto_additions + mode_switch_charges > 0:
        from app.services.publish_credits import post_price

        charge_connections = [connections_by_id[e.social_connection_id] for e in body.create if e.mode == "auto"]
        charge_connections += [rows_by_id[e.scheduled_post_id].social_connection
            for e in body.update if (e.mode or rows_by_id[e.scheduled_post_id].mode) == "auto"
            and ((e.scheduled_at is not None and rows_by_id[e.scheduled_post_id].status in RELEASED_STATUSES)
                 or (e.mode == "auto" and rows_by_id[e.scheduled_post_id].mode != "auto"))]
        # A removal releases a scheduling slot, never money for a different delivery.
        require_publish_credits(db, user, scheduled=True, prices=[
            post_price(db, user, post, conn) for conn in charge_connections])

    removed_times = [rows_by_id[row_id].scheduled_at for row_id in remove_ids]
    for row_id in remove_ids:
        db.delete(rows_by_id[row_id])

    changed_rows: list[ScheduledPost] = []
    rearmed: list[ScheduledPost] = []
    activated = False
    for entry in body.update:
        row = rows_by_id[entry.scheduled_post_id]
        if entry.scheduled_at is not None:
            row.scheduled_at = entry.scheduled_at
            if row.status in ("failed", "cancelled", "skipped", "reminded"):
                row.status = "pending"
                row.retry_count = 0
                row.last_error = None
                row.failure_code = None
                row.media_reason = None
                row.next_retry_at = None
                row.cancel_requested_at = None
                activated = True
                rearmed.append(row)
                delivery_rearm.adopt_owner_delivery(row, user_id=user.id)
                # notifications.upsert is ON CONFLICT DO NOTHING, so the row's
                # old post_failed alert would silence every later failure of it.
                delivery_rearm.clear_failure_alert(db, user.id, row.id)
        if entry.mode is not None:
            if entry.mode == "auto" and row.mode != "auto":
                delivery_rearm.adopt_owner_delivery(row, user_id=user.id)
            row.mode = entry.mode
        changed_rows.append(row)

    warnings = _pace_warnings(db, post, body, rows_by_id, connections_by_id)

    created_rows: list[ScheduledPost] = []
    for entry in body.create:
        row = ScheduledPost(
            post_id=post_id,
            social_connection_id=entry.social_connection_id,
            user_id=user.id,
            scheduled_at=(
                resolve_next_slot(db, connections_by_id[entry.social_connection_id])
                if is_next_slot(entry)
                else entry.scheduled_at
            ),
            status="pending",
            mode=entry.mode,
            confirmed_settings=priced_settings(
                db, user, post, connections_by_id[entry.social_connection_id]),
        )
        db.add(row)
        created_rows.append(row)
    if created_rows:
        activated = True

    db.flush()
    if activated:
        post.status = "scheduled"
    elif remove_ids:
        reconcile_post_scheduled_status(db, post_id)
        if post.status == "draft" and removed_times:
            post.event_date = max(removed_times)

    # The user's webhooks: new and re-armed rows, in this commit.
    from app.services.webhooks import events as webhook_events

    webhook_events.post_scheduled(db, [*rearmed, *created_rows])
    db.commit()
    response_ids = [row.id for row in [*changed_rows, *created_rows]]
    db.expire_all()
    response_rows = (
        db.query(ScheduledPost).filter(ScheduledPost.id.in_(response_ids)).all()
        if response_ids
        else []
    )
    by_id = {row.id: row for row in response_rows}
    ordered = [by_id[row_id] for row_id in response_ids if row_id in by_id]
    return ordered, remove_ids, len(created_rows), warnings


def _pace_warnings(db, post, body, rows_by_id, connections_by_id) -> list[dict]:
    """Every explicit new or changed time that breaks its account's pace."""
    from app.services.post_plan import delivery_texts

    timed = [
        (connections_by_id[entry.social_connection_id], entry.scheduled_at)
        for entry in body.create
        if entry.scheduled_at is not None
    ] + [
        (rows_by_id[entry.scheduled_post_id].social_connection, entry.scheduled_at)
        for entry in body.update
        if entry.scheduled_at is not None
    ]
    warnings = []
    for connection, at in timed:
        warning = pace_warning(
            db, connection, at,
            texts=delivery_texts(db, post, connection), exclude_post_id=post.id,
        )
        if warning is not None:
            warnings.append(warning)
    return warnings
