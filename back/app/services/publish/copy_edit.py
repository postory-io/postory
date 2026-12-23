"""A draft edit changes only the queued deliveries whose effective copy changed."""

from copy import deepcopy


def _rows(db, post, user_id):
    from app.models.scheduled_post import ScheduledPost
    from app.services.delivery_rearm import OWNER_RELEASABLE_STATUSES

    return db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id,
        ScheduledPost.user_id == user_id, ScheduledPost.status.in_(OWNER_RELEASABLE_STATUSES))


def _copy(db, post, connection):
    from app.services.post_plan import effective_delivery_plan, plan_to_snapshot
    from app.services.post_variants import effective_connection_settings

    parts = plan_to_snapshot(effective_delivery_plan(db, post, connection))
    return {"parts": parts,
            # An attachment keeps its id when another picture takes its place (``posts.media_swap``).
            "files": _files(db, parts),
            "settings": effective_connection_settings(post, connection.id),
            "reply_to": getattr(post, "reply_to_platform_post_id", None)}


def _files(db, parts) -> dict:
    from app.models.post_media import PostMedia

    ids = {media_id for part in parts for media_id in part["media_ids"]}
    if not ids:
        return {}
    return {str(row.id): row.r2_key for row in db.query(PostMedia.id, PostMedia.r2_key).filter(PostMedia.id.in_(ids))}


def capture(db, post, user_id) -> dict:
    """Stable per-row effective copies before mutation, under the parent lock."""
    from app.services.posts.locking import lock_post
    from app.services.publish_credits import delivery_accepted

    if _rows(db, post, user_id).first() is None or not lock_post(db, user_id, post.id):
        return {}
    return {row.id: deepcopy(_copy(db, post, row.social_connection))
            for row in _rows(db, post, user_id).populate_existing().all()
            if row.social_connection is not None and not delivery_accepted(row)}


def reconcile(db, post, user_id, before: dict, *, owner_edit: bool) -> None:
    """Owner edits release changed approvals; AI/API edits only reprice legacy web copies."""
    from app.services.delivery_rearm import adopt_owner_delivery
    from app.services.publish.locks import take_delivery_lock
    from app.services.publish.mcp_authorization import is_mcp_delivery
    from app.services.publish_credits import PRICE_KEYS, PRICING_VERSION, delivery_accepted

    if not before:
        return
    # capture holds the post lock. Every sender takes post → delivery → row too.
    rows = _rows(db, post, user_id).all()
    for connection_id in sorted({row.social_connection_id for row in rows if row.id in before}, key=str):
        take_delivery_lock(db, user_id, post.id, connection_id)
    db.flush()
    db.expire(post, ["segments", "media"])
    for row in _rows(db, post, user_id).with_for_update().populate_existing().all():
        if row.id not in before or row.social_connection is None or delivery_accepted(row):
            continue
        if before[row.id] == _copy(db, post, row.social_connection):
            continue
        if owner_edit:
            adopt_owner_delivery(row, user_id=user_id)
        elif (row.social_connection.platform == "x" and not is_mcp_delivery(row)
              and (row.confirmed_settings or {}).get("pricing_version") == 0):
            stored = dict(row.confirmed_settings or {})
            for key in PRICE_KEYS:
                stored.pop(key, None)
            row.confirmed_settings = {**stored, "pricing_version": PRICING_VERSION}
            row.resolved_parts = None
