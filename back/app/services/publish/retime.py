"""The content check a delivery must still pass before it is re-timed.

Moving a queued delivery to another time re-affirms it: the copy, the account's
permissions and the media all have to be deliverable at the new time, exactly as
they had to be when the row was created. The web calendar's drag-and-drop
(``PATCH /api/scheduled-posts/{id}``) has run these two validations since it was
written; the AI-app re-time (``mcp/reschedule_ops.py``) has to run the SAME two,
or the two surfaces disagree about what a queued delivery may become.

So the block was lifted here verbatim rather than copied: one function, both
callers, and ``routes/scheduled_posts.py`` only got shorter. It keeps raising
``HTTPException`` because that is what the route's callers expect and what the
MCP error mapper already turns into a code an agent reads
(``mcp/errors.error_body``: 400 -> ``validation_failed``, 409 -> ``conflict``).

``check_media`` is the route's second condition, not a convenience: the media
preflight and the account-health gate run only when the request actually arms
an auto-publish delivery (a mode flip to ``auto``, or a re-time), never on a
bare reminder edit.
"""

from __future__ import annotations

from fastapi import HTTPException, status


def validate_retime(db, sp, *, prospective_mode: str, check_media: bool) -> None:
    """Raise unless ``sp`` may keep its delivery under ``prospective_mode``."""
    if sp.social_connection is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reconnect or remove this scheduled account before updating it",
        )
    from app.services.posts.repeat import refuse_in_series

    refuse_in_series(sp.post, [sp.social_connection])
    if prospective_mode == "auto" and check_media:
        # The request arms an Auto-publish delivery: the account must be able to
        # publish it. Account health first, as publish-now orders it.
        from app.services.networks.registry import require_publishing_enabled
        from app.services.schedule_token_check import require_credentials

        if sp.mode != "auto" or sp.status != "pending":
            require_publishing_enabled(sp.social_connection.platform)
        require_credentials([sp.social_connection])
    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_variants import effective_post_parts

    validate_effective_parts(
        sp.post,
        sp.social_connection,
        effective_post_parts(sp.post, sp.social_connection),
        require_publish_permissions=prospective_mode == "auto",
    )
    if prospective_mode == "auto" and check_media:
        from app.services.publish_media_preflight import validate_publish_media

        validate_publish_media(db, sp.post, [sp.social_connection])
    if prospective_mode == "auto":
        # A re-time re-affirms a reply the same way it re-affirms the copy: the
        # target can have been answered by hand, or gone, since the row was
        # queued. Same condition as the media preflight — a bare reminder edit
        # arms nothing, so it is not re-checked. Costs no query for a post with
        # no reply target, which is nearly all of them.
        from app.services.publish import reply_target

        reply_target.require_post_target(
            db, sp.post, sp.social_connection, user_id=sp.user_id
        )


__all__ = ["validate_retime"]
