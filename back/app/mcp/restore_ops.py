"""What ``restore_draft`` and ``duplicate_draft`` DO — how a post comes back to the drafts.

The DB half of ``tools_restore.py`` (the
app's Archive → Restore and its Duplicate, over MCP and ``/api/v1``). Both run
the web's own code: a restore is ``posts.return_to_draft`` (the draft branch
of ``PATCH /api/posts/{id}/status``), a copy ``posts.duplicate_post`` with its
events (``capture_duplicated``). Which posts a caller may restore is this
module's rule, as the app offers it: an archived post that never went out.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.mcp import identity
from app.mcp.drafts_ops import draft_body, require_visible
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

RESTORED_MESSAGE = "Post was restored to drafts"
ALREADY_DRAFT_MESSAGE = "Post is already a draft"


def restorable(db, post) -> bool:
    """Whether ``restore_draft`` takes this post: archived and never delivered (the
    app offers no Restore past that). The archive answers offer a restore by it."""
    from app.services.post_status import was_ever_delivered

    return post.status == "archived" and not was_ever_delivered(db, post.id, post.user_id)


def _restorable(db, user, post) -> None:
    """Refuse a post ``restorable`` turns down, saying why."""
    if restorable(db, post):
        return
    if post.status == "scheduled":
        raise McpFailure(
            "This post is scheduled, not archived.",
            code="conflict",
            hint="cancel_scheduled with its delivery id returns it to a draft.",
            hint_id="cancel_to_remove",
        )
    if post.status != "archived":
        raise McpFailure(f"Only an archived post can be restored; this post is {post.status}.", code="conflict")
    raise McpFailure(
        "This post was published, so it cannot be restored.",
        code="conflict",
        hint="duplicate_draft makes a new draft from it.",
        hint_id="duplicate_to_repost",
    )


def restore(caller, post_id: UUID) -> dict:
    from app.database import SessionLocal
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        post, connection = posts_service.get_post(db, user, post_id, for_update=True)
        identity.noted(connection)
        require_visible(post)
        if post.status == "draft":
            # Idempotent: a retry after a lost answer is a success.
            return {**draft_body(db, post, connection, lean=True), "message": ALREADY_DRAFT_MESSAGE}
        _restorable(db, user, post)
        post = posts_service.return_to_draft(db, user, post)
        return {**draft_body(db, post, connection, lean=True), "message": RESTORED_MESSAGE}
    finally:
        db.close()


def duplicate(caller, post_id: UUID, idempotency_key: Optional[UUID]) -> dict:
    from app.database import SessionLocal
    from app.services import posts as posts_service
    from app.services.posts.duplicate import IdempotencyConflict, capture_duplicated

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        src, connection = posts_service.get_post(db, user, post_id)
        identity.noted(connection)
        # Hidden posts stay hidden; a post on a paused network is no new draft.
        require_visible(src, write=True)
        try:
            dup = posts_service.duplicate_post(
                db, user, src.id, created_via=caller.created_via,
                idempotency_key=idempotency_key, mcp_grant_id=caller.grant_id,
            )
        except IdempotencyConflict:
            raise McpFailure(
                "This idempotency key belongs to a different post. Use a new key for this copy.",
                code="idempotency_conflict",
            ) from None
        # After the commit, best-effort: the copy exists whatever product analytics does.
        try:
            capture_duplicated(db, user, dup, created_via=caller.created_via)
        except Exception:  # noqa: BLE001 — analytics never fail the write
            import logging

            logging.getLogger(__name__).warning("duplicate events failed", exc_info=True)
        body = draft_body(db, dup.post, dup.connection, replayed=dup.replayed, lean=not dup.replayed)
        if dup.not_copied:
            # A fact, not a failure: those source files are no longer stored (expired or
            # removed). Only the call that copied knows it; a replay says nothing of it.
            body["media_not_copied"] = dup.not_copied
            body["message"] = (
                f"{dup.not_copied} of the source post's files {'was' if dup.not_copied == 1 else 'were'} "
                "not copied: no longer stored."
            )
        return body
    finally:
        db.close()
