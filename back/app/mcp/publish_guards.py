"""May this post go to THIS account at all — asked before consent is spent.

Split off ``publish_ops.py`` at the 500-line cap. The seam is what the code
answers: ``publish_ops`` / ``schedule_ops`` own the handshake (token, reconfirm,
dispatch); this module owns the post-status and double-post refusals, which
``run_preflight`` asks before a token is minted and ``run_publish`` /
``run_schedule`` ask again before the token is consumed. A user is never asked
to approve a delivery that can only be refused, and a refusal never burns the
approval they gave.

Every rule is PER ACCOUNT, because one post can be delivered to several of the
user's accounts (``posts_service.load_delivered_connection_ids``):

* a post delivered to @A is ``archived``; publishing it to @B is a first
  delivery, not a republish. Only a delivery to THIS account is
  ``already_published`` (overridable with ``allow_republish``);
* a post ``scheduled`` for @A may be published now to @B. That is the web's own
  "Post now, keep deliveries" shape and the settlement path already carries it:
  ``archive_post_if_settled`` keeps the post ``scheduled`` while A's row is
  live, and the scheduled publisher's reconcile archives it after the last
  delivery. A schedule for THIS account is replaced by the publish
  (``services/publish/takeover``, "…"),
  said as a
  warning beside the preview; one being sent now is ``already_publishing``;
* an archived post that was NEVER delivered was put away by hand — post-wide,
  restored from the Archive, as before.

These are pre-checks. The decisive checks run again under ``delivery_lock`` at
dispatch (``run_publish``'s in-flight and delivered-to checks,
``dispatch_direct_publish``'s claim across both tables, ``schedule_post``'s own
gates), so a pre-check that goes stale costs a later refusal, never a double
post.
"""

from __future__ import annotations

from typing import Optional

from app.mcp.errors import McpFailure
from app.mcp.links import draft_url
from app.services.publish import (
    SCHEDULABLE_POST_STATUSES,
    active_task_for,
    live_publish_claim,
    live_schedule_for,
)
from app.services.publish.takeover import holds_live_parts

#: Post statuses an MCP publish-now may start from. ``scheduled`` is here
#: because a schedule never blocks a publish: another account's stays, this one's
#: gives way.
PUBLISHABLE_STATUSES = ("draft", "scheduled", "archived")


def require_no_partial_delivery(db, post, target) -> None:
    """A fresh dispatch cannot resume an existing checkpoint, even if approved.

    Check both delivery kinds and every terminal failure state: a paused or
    cancelled scheduled thread may also have a live prefix. Web recovery owns
    resuming that original row and its approved snapshot.
    """
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    for model, kind, statuses in (
        (PublishTask, "publish", ("failed",)),
        (ScheduledPost, "schedule", ("failed", "cancelled", "skipped")),
    ):
        row = db.query(model).filter(
            model.user_id == post.user_id,
            model.post_id == post.id,
            model.social_connection_id == target.id,
            model.status.in_(statuses),
            model.published_part_count > 0,
        ).order_by(model.created_at.desc()).first()
        if row is not None:
            raise _partial_delivery(post, row, kind)


def _partial_delivery(post, row, kind: str) -> McpFailure:
    return McpFailure(
        "This delivery already has live thread parts. A new delivery "
        "would repeat them; resume the original delivery in Postory.",
        code="partial_delivery",
        task_id=str(row.id),
        delivery_kind=kind,
        published_part_count=row.published_part_count,
        platform_post_ids=[str(value) for value in (row.platform_post_ids or [])],
        permalink=row.platform_post_url,
        recovery_url=draft_url(post.id),
        hint=(
            "Open the post in Postory and retry its failed publish. "
            "For a scheduled delivery, change the existing delivery's time. "
            "The original row keeps the live parts and resumes the remaining thread. "
            "allow_republish cannot override this recovery requirement."
        ),
    )


def already_delivered_to(db, post, target) -> Optional[str]:
    """The permalink of a delivery THIS account already received, or None.

    ``""`` when the delivery is known but has no permalink. A thread that went
    out only partly (``published_part_count > 0`` on a failed row, either table)
    counts: part 1 is live on that account, and a fresh delivery re-posts it —
    the same rule ``post_status.was_ever_delivered`` applies post-wide.
    """
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services import posts as posts_service

    row = (
        db.query(PublishTask)
        .filter(
            PublishTask.post_id == post.id,
            PublishTask.social_connection_id == target.id,
            PublishTask.status == "success",
        )
        .order_by(PublishTask.created_at.desc())
        .first()
    )
    if row is not None:
        return row.platform_post_url or ""
    delivered = posts_service.load_delivered_connection_ids(db, [post.id]).get(post.id)
    if delivered and target.id in delivered:
        return ""
    for model in (PublishTask, ScheduledPost):
        partial = (
            db.query(model.platform_post_url)
            .filter(
                model.post_id == post.id,
                model.social_connection_id == target.id,
                model.status == "failed",
                model.published_part_count > 0,
            )
            .first()
        )
        if partial is not None:
            return partial[0] or ""
    return None


def may_be_live_on(db, post, target) -> bool:
    """Whether a failed delivery of this post to THIS account may have gone out:
    the network never confirmed it (``publish_failure_codes.may_be_live``)."""
    from app.services.publish.claims import unconfirmed_accounts

    return bool(unconfirmed_accounts(db, [post.id], [target.id]))


def _require_no_conflict(db, post, target) -> None:
    """The refusals no flag overrides: wrong status, or in flight here."""
    if post.status not in PUBLISHABLE_STATUSES:
        raise McpFailure(
            f"Only a draft can be published; this post is {post.status}.",
            code="conflict",
        )
    queued = live_schedule_for(db, post.id, target.id)
    if queued is not None and queued.status == "publishing":
        raise McpFailure(
            "The scheduled delivery of this post to that account is being sent now.",
            code="already_publishing",
            scheduled_post_id=str(queued.id),
            hint="list_scheduled shows how it ended.",
            hint_id="scheduled_sending",
        )
    if queued is not None and holds_live_parts(queued):
        raise _partial_delivery(post, queued, "schedule")
    in_flight = active_task_for(db, post.id, target.id)
    if in_flight is not None:
        raise McpFailure(
            "A delivery of this post to that account is already in progress.",
            code="already_publishing",
            task_id=str(in_flight.id),
            hint="Poll get_publish_status with that task_id.",
            hint_id="poll_task",
        )
    require_no_partial_delivery(db, post, target)


def _republish_refusal(db, post, target) -> Optional[McpFailure]:
    """What ``allow_republish=true`` overrides, or None."""
    found = _republish_kind(db, post, target)
    return None if found is None else _refusal_of(*found)


def _refusal_of(kind: str, permalink: Optional[str]) -> McpFailure:
    if kind == "archived":
        # Since `archive_draft`, the archive also holds drafts put away that
        # never went out. Same code as a delivered post (coordinator);
        # only the wording follows the delivery history.
        return McpFailure(
            "This post is archived (it may never have been published) and must "
            "be restored from the Archive in Postory (Calendar → List) before publishing.",
            code="already_published",
            hint="restore_draft makes one that never went out a draft again; duplicate_draft copies any post.",
            hint_id="restore_or_copy",
        )
    if kind == "unconfirmed":
        return McpFailure(
            "An earlier delivery of this post to that account was never confirmed by the platform: "
            "it may already be live.",
            code="outcome_unconfirmed",
            hint="Ask the user to check the account. Pass allow_republish=true only once they say it is not there.",
        )
    return McpFailure(
        "This post has already been published to that account.",
        code="already_published",
        permalink=permalink or None,
        hint="Pass allow_republish=true to post it again, or create a new draft.",
    )


def _archived_never_sent(db, post) -> bool:
    """A draft put away by hand (``archive_draft``) that never went out."""
    from app.services import post_status

    return post.status == "archived" and not post_status.was_ever_delivered(db, post.id, post.user_id)


def _republish_kind(db, post, target) -> Optional[tuple[str, Optional[str]]]:
    """``("archived", None)`` for a draft put away that never went out,
    ``("published", permalink)`` for one delivered to THIS account,
    ``("unconfirmed", None)`` for one that may have been, else None."""
    if _archived_never_sent(db, post):
        return "archived", None
    permalink = already_delivered_to(db, post, target)
    if permalink is not None:
        return "published", permalink
    if may_be_live_on(db, post, target):
        return "unconfirmed", None
    return None


def require_publishable(db, post, target, *, allow_republish: bool) -> None:
    """Every publish-now refusal for (post, THIS account). Raises McpFailure."""
    _require_no_conflict(db, post, target)
    if not allow_republish:
        refusal = _republish_refusal(db, post, target)
        if refusal is not None:
            raise refusal


def preflight_publish_warnings(db, post, target) -> list[dict]:
    """The preflight's half: refuse what nothing overrides, WARN about the rest.

    ``preflight_publish`` takes no ``allow_republish``, so a deliberate
    republish must still get a token. What only that flag overrides is shown
    to the user as a warning next to the preview instead of being discovered
    after they approved.
    """
    _require_no_conflict(db, post, target)
    warnings = _replaces_schedule(db, post, target)
    found = _republish_kind(db, post, target)
    if found is None:
        return warnings
    refusal = _refusal_of(*found)
    return [*warnings, {
        "field": "post_id",
        "code": refusal.code,
        "message": (
            f"{refusal.message} publish_draft refuses it unless "
            "allow_republish=true is passed."
        ),
        "message_id": f"republish_warning.{found[0]}",
    }]


def _replaces_schedule(db, post, target) -> list[dict]:
    """What this account's queued delivery meets: publishing now takes its place."""
    from app.mcp.common import iso

    queued = live_schedule_for(db, post.id, target.id)
    if queued is None:
        return []
    at = iso(queued.scheduled_at)
    return [{
        "field": "scheduled_at",
        "code": "replaces_schedule",
        "message": f"This post is scheduled to that account for {at}. Publishing it now cancels that delivery.",
        "scheduled_post_id": str(queued.id),
        "scheduled_at": at,
    }]


def draft_archived_refusal(db, post) -> Optional[McpFailure]:
    """``draft_archived`` for a draft put away that never went out, else None.

    The preflight already says restore it first, so scheduling it must not
    succeed (B5b qa). A delivered post is archived too and stays schedulable
    to another account; the delivery history tells the two apart. A post-level
    fact: whatever accounts the post has."""
    if not _archived_never_sent(db, post):
        return None
    return McpFailure(
        "This draft is archived and must be restored from the Archive in "
        "Postory (Calendar → List) before it can be scheduled.",
        code="draft_archived",
        hint="restore_draft makes it a draft again.",
        hint_id="restore_archived",
    )


def refuse_in_series(post, target) -> None:
    """``posts/repeat.refuse_in_series`` in our codes: the account may not join this post's series."""
    from app.services.coded_http_error import CodedHTTPException
    from app.services.posts import repeat

    try:
        repeat.refuse_in_series(post, [target])
    except CodedHTTPException as exc:
        raise McpFailure(
            exc.detail if exc.code == repeat.MIXED_ACCOUNTS else f"{exc.detail}, and this post repeats.",
            code=exc.code, **(exc.fields or {}),
        ) from None


def require_schedulable(db, post, target, *, allow_republish: bool = False) -> None:
    """The schedule refusals that can be known before the token is consumed.

    A post status ``schedule_post`` would refuse, and a direct publish of this
    post to this account already in flight — the other half of the one-live-
    claim rule (``services/publish/claims.py``). ``schedule_post`` re-checks the
    claim under the advisory lock, which is what actually decides; this exists
    so the agent gets ``already_publishing`` with the task to poll instead of a
    bare conflict, and so no token is minted or burnt on a refusal.

    A live schedule for this account is NOT a refusal: ``schedule_draft``
    answers it with the existing row (``already_scheduled``), so it is asked
    before the republish check. A post already published to THIS account (its
    ``connection_id`` and ``account`` named) is ``already_published`` unless
    ``allow_republish`` — as ``publish_draft`` holds it: a schedule a few days
    out passed the 24-hour duplicate check and sent it twice.
    The web composer and repeats do not come through here.
    """
    if post.status not in SCHEDULABLE_POST_STATUSES:
        raise McpFailure(
            f"Only a draft, scheduled or archived post can be scheduled; this "
            f"post is {post.status}.",
            code="conflict",
        )
    refusal = draft_archived_refusal(db, post)
    if refusal is not None:
        raise refusal
    refuse_in_series(post, target)
    in_flight = live_publish_claim(db, post.id, target.id)
    if in_flight is not None:
        raise McpFailure(
            "A delivery of this post to that account is already in "
            "progress, so it cannot also be scheduled.",
            code="already_publishing",
            task_id=str(in_flight.id),
            hint="Poll get_publish_status with that task_id.",
            hint_id="poll_task",
        )
    require_no_partial_delivery(db, post, target)
    # A repost already queued here answers `already_scheduled` with its row
    # (the caller's next check), not a refusal that hides it.
    if allow_republish or live_schedule_for(db, post.id, target.id) is not None:
        return
    permalink = already_delivered_to(db, post, target)
    if permalink is not None:
        from app.mcp.default_account import label

        account = label(target)
        raise McpFailure(
            f"This post has already been published to {account or 'that account'}.",
            code="already_published",
            connection_id=str(target.id),
            account=account,
            permalink=permalink or None,
            hint="Pass allow_republish=true to schedule_draft, with this connection_id, to post it there "
            "again, or create a new draft.",
            hint_id="schedule_republish",
        )
    if may_be_live_on(db, post, target):
        raise _refusal_of("unconfirmed", None)


__all__ = [
    "PUBLISHABLE_STATUSES",
    "already_delivered_to",
    "draft_archived_refusal",
    "may_be_live_on",
    "preflight_publish_warnings",
    "require_publishable",
    "require_schedulable",
]
