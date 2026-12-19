"""What ``archive_draft`` and ``delete_draft`` DO — the DB half of ``tools_removal.py``.

``archive_draft`` is an MCP tool and a REST route; ``delete_draft`` is a
REST-only operation (``DELETE /api/v1/drafts/{post_id}``,
a permanent delete is the user's own act — the public API may
do it, an AI app over MCP may not). An archive answer carries ``archive_url``
and a note saying so, so the model can give the user the Archive link.

Split out of ``drafts_ops.py`` / ``tools_drafts.py``, when
``archive_draft`` joined and both halves would have passed the 500-line cap.
The seam is how a draft LEAVES the workspace: archive (what
"remove" and "delete" mean by default ) and permanent
delete (only when the user says permanently). Same surface-vs-operation split as
``drafts_ops.py``: nothing here is a tool, and every function opens its own
``SessionLocal`` on a worker thread.

Neither asks for a confirmation, alone or in a batch (``bulk_drafts``): the
burst guard's ``drafts-remove`` family left and the batch token
What protects the record is the rule below — a
post that was ever DELIVERED (archived, or sent Back to Draft) is never deleted
here — and that "delete"
means archive unless the user says permanently.
"""

from __future__ import annotations

from uuid import UUID

from app.mcp import identity, links
from app.mcp.drafts_ops import require_visible
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

#: What the agent tells the user after an archive (verbatim).
ARCHIVED_MESSAGE = "Post was moved to archive"
ALREADY_ARCHIVED_MESSAGE = "Post is already in the archive"
#: No AI app deletes for good; the user does, by hand, in the
#: Archive. A fact for the model to pass on when the user asks for a permanent
#: delete. REST words by ``hint_id`` (``v1_rest_text``): the API may delete.
#: The restore and the Archive's delete are offered only where
#: ``restore_ops.restorable`` — the rule ``restore_draft`` enforces — takes the
#: post. One that went out is listed under Published, not in the Archive, and
#: the Archive's delete refuses it (409 ``post_delivered``): it is only copied.
_ONLY_USER_DELETES = "Only the user can delete it permanently, by hand in the Archive: {url}"
ARCHIVE_DELETE_NOTE = "restore_draft or the Postory Archive restores it. " + _ONLY_USER_DELETES
ARCHIVE_DELETE_HINT_ID = "delete_in_archive"
ARCHIVE_SENT_NOTE = "It went out, so it is not restored; duplicate_draft copies it into a new draft."
ARCHIVE_SENT_HINT_ID = "sent_in_archive"


def archived_answer(db, post, message: str) -> dict:
    """An archive's answer: the words for the user, the Archive link, whether it comes back and who deletes."""
    from app.mcp.restore_ops import restorable

    url = links.archive_url()
    back = restorable(db, post)
    return {
        "id": str(post.id),
        "status": "archived",
        "message": message,
        "archive_url": url,
        "note": ARCHIVE_DELETE_NOTE.format(url=url) if back else ARCHIVE_SENT_NOTE,
        "hint_id": ARCHIVE_DELETE_HINT_ID if back else ARCHIVE_SENT_HINT_ID,
    }


def _require_removable(post, verb: str, *, allow_archived: bool) -> None:
    """A draft — or, for the permanent delete, an archived post — and nothing else.

    A scheduled post is queued and a worker may be about to read it; it is
    returned to a draft by ``cancel_scheduled`` first, so nothing becomes
    unremovable. A ``scheduled`` post whose rows are all cancelled/skipped would
    slip past the active-delivery check, which is why the status is checked too.
    """
    require_visible(post)
    if post.status == "draft" or (allow_archived and post.status == "archived"):
        return
    if post.status == "scheduled":
        raise McpFailure(
            f"This post is scheduled, so it cannot be {verb}d.",
            code="conflict",
            hint=f"cancel_scheduled with its delivery id returns it to a draft, then {verb} it. "
            "The ids: get_draft `schedules` or list_scheduled status=all (cancelled ones too).",
            hint_id="cancel_to_remove",
        )
    raise McpFailure(
        f"Only a draft can be {verb}d; this post is {post.status}.",
        code="conflict",
    )


def _refuse_active_delivery(db, post, user, verb: str) -> None:
    """A queued, failed or in-flight schedule row blocks the removal.

    The status check cannot replace this one: a post whose direct publish is
    only ``pending`` is still a draft, and that is exactly the window in which
    the worker is about to read it. The web's archive would CANCEL a queued row;
    an agent does not get to cancel a delivery the user queued as a side effect
    of "remove" — ``cancel_scheduled`` is the tool for that.
    """
    from app.services import post_status

    if post_status.has_active_delivery(db, post.id, user.id):
        raise McpFailure(
            "This post still has a queued, failed or in-flight delivery.",
            code="conflict",
            hint=f"cancel_scheduled the delivery first, then {verb}.",
            hint_id="cancel_delivery_first",
        )


def archive(caller, post_id: UUID) -> dict:
    from app.database import SessionLocal
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        # `archive_draft` is addressed by a post id and resolves no account, so
        # the connection this load already returns is where `acting_as.x` comes
        # from. Same in `_delete` below.
        post, connection = posts_service.get_post(db, user, post_id, for_update=True)
        identity.noted(connection)
        require_visible(post)
        if post.status == "archived":
            # Idempotent: a retried call after a lost response is a success, not
            # a conflict the agent would report to the user as a failure.
            return archived_answer(db, post, ALREADY_ARCHIVED_MESSAGE)

        _require_removable(post, "archive", allow_archived=False)
        _refuse_active_delivery(db, post, user, "archive")
        # The web's archive path: cancels any live row (none survive the check
        # above) and refuses a delivery mid-publish, a pending direct publish
        # included (`refuse_if_mid_publish`).
        posts_service.archive_post(db, user, post)
        return archived_answer(db, post, ARCHIVED_MESSAGE)
    finally:
        db.close()


def delete(caller, post_id: UUID) -> dict:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        return _delete(db, user, post_id)
    finally:
        db.close()


def _delete(db, user, post_id: UUID) -> dict:
    from app.services import post_status
    from app.services import posts as posts_service

    post, connection = posts_service.get_post(db, user, post_id, for_update=True)
    identity.noted(connection)
    _require_removable(post, "delete", allow_archived=True)
    # The web's delete takes any post, but a DELIVERED post's row (and its
    # delivery history, which the FK cascade drops with it) is the only record
    # that something went live — an API client does not destroy it, whatever its
    # status: a published post sent Back to Draft is a draft again but was
    # delivered. A post that never went out may be deleted permanently.
    if post_status.was_ever_delivered(db, post.id, user.id):
        raise McpFailure(
            "This post was published, and its delivery history is the only "
            "record of that, so it cannot be deleted.",
            code="conflict",
            # Not "the user deletes it in the app": the Archive's delete refuses
            # a post that went out too (409 post_delivered).
            hint="duplicate_draft copies it into a new draft.",
            hint_id="duplicate_to_repost",
        )
    _refuse_active_delivery(db, post, user, "delete")
    # `delete_post` refuses a delivery mid-publish itself: the FK cascade
    # would drop a row out from under the Celery publisher.
    posts_service.delete_post(db, user, post_id)
    return {"deleted": True, "id": str(post_id)}
