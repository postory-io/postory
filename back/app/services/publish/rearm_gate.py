"""Owner-initiated publish-now preflight, shared by delivery rearm callers."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.user import User
from app.models.scheduled_post import ScheduledPost

def gate_publish_now(db: Session, user: User, sp: ScheduledPost) -> None:
    """Run the preflights a real publish runs, before the row is claimed.

    publish-now used to check only the plan-cap suspension, flip the row to
    ``publishing`` and dispatch Celery — so the composer toasted "Post
    published!" for an account that needed reconnecting, a thread the platform
    would refuse, or a user with no credits, and the worker failed the row
    minutes later. Same order as ``/publish-tasks``: account health, then
    content, then media, then money.

    **Lock order.** This takes the post's row lock and then the advisory
    delivery lock itself, as the FIRST thing it does — account → post →
    delivery, the order ``dispatch_direct_publish``, ``schedule_post`` and
    ``reply_send_ops`` take — because the cross-table claim check at the end is
    only sound under the delivery lock. The caller must not take a delivery or
    ``scheduled_posts`` row lock before calling.
    Transaction-scoped, so the caller's
    commit (or rollback) releases both. 404 when the post is gone.
    """
    from app.services.delivery_rearm import connection_needs_reconnect, reconnect_required, refuse_superseded
    from app.services import plan_limits, publish_credits
    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_variants import effective_post_parts
    from app.services.publish import reply_target
    from app.services.publish.claims import DeliveryClaimConflict, live_publish_claim
    from app.services.publish.locks import take_delivery_lock
    from app.services.publish_media_preflight import validate_publish_media
    from app.services.posts.locking import lock_post
    from app.services.x_connector_auth import require_x_oauth2

    if not lock_post(db, user.id, sp.post_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    take_delivery_lock(db, user.id, sp.post_id, sp.social_connection_id)
    refuse_superseded(db, sp)

    conn = sp.social_connection
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reconnect or remove this scheduled account before updating it",
        )
    plan_limits.require_connection_active(db, user, conn.id)
    if sp.mode == "reminder":
        # Publish now turns this reminder into a new automatic delivery.
        from app.services.networks.registry import require_network_available, require_publishing_enabled

        require_network_available(user, conn.platform)
        require_publishing_enabled(conn.platform)
    # 409 with the structured x_reauth_required code the FE maps to the X
    # migration modal. No-op for non-X / already-OAuth2 accounts.
    require_x_oauth2(conn)
    if connection_needs_reconnect(conn):
        raise reconnect_required(conn)
    # A publish-now publishes whatever the row's mode is, so the auto-mode
    # permission checks apply to a reminder row too.
    validate_effective_parts(
        sp.post,
        conn,
        effective_post_parts(sp.post, conn),
        require_publish_permissions=True,
    )
    validate_publish_media(db, sp.post, [conn])
    # The database half of the reply rules — a publish-now sends the post, so
    # the target has to still be answerable NOW, not at the time the row was
    # queued (`publish/reply_target.py`). No query for an ordinary post.
    reply_target.require_post_target(db, sp.post, conn, user_id=user.id)
    publish_credits.require_publish_credits(db, user,
        prices=[publish_credits.post_price(db, user, sp.post, conn)])
    # The OTHER table, last because it is the only gate that is about someone
    # else's work rather than this request's inputs. publish-now claims its own
    # row with an UPDATE that reads `scheduled_posts` alone, so a `publish_tasks`
    # row pending or in flight for this same (post, account) is invisible to it
    # and both deliveries reach the platform. Read under the advisory lock taken
    # above, which is the lock `dispatch_direct_publish` holds around its own
    # guard-and-insert, so the two writers see each other rather than racing
    # (`services/publish/claims.py`).
    claim = live_publish_claim(db, sp.post_id, sp.social_connection_id)
    if claim is not None:
        raise DeliveryClaimConflict(claim)
