"""Apply connector scope to user-wide create idempotency replays."""

from app.mcp.errors import McpFailure


def check_created_scope(db, user, created, target_id) -> None:
    from app.mcp.drafts_ops import require_visible
    from app.services import posts as posts_service

    if created.replayed:
        # The shared service intentionally replays by user/key. Re-read under
        # the same aggregate lock as draft writes before serializing anything.
        created.post, created.connection = posts_service.get_post(
            db, user, created.post.id, for_update=True
        )
    require_visible(created.post)
    if created.post.social_connection_id != target_id:
        raise McpFailure(
            "This idempotency key belongs to a different draft target. "
            "Use a new idempotency key for this account.",
            code="idempotency_conflict",
        )
