"""One live delivery claim per (post, account) — counted across BOTH tables.

``uq_publish_tasks_active`` stops two direct publishes of the same
(post, account). ``schedule_post``'s live-row check stops two schedules of it.
Neither could see the other: ``publish_tasks`` and ``scheduled_posts`` are
separate tables with separate uniqueness, so a direct publish and a queued
delivery for the same pair both passed their own guard and both reached X.

This module is the question both writers now ask — *is anything already claiming
this (post, account)?* — asked under ``locks.delivery_lock``, which is what makes
the two writers see each other instead of racing. There is deliberately no
cross-table constraint: Postgres has none that spans two tables, so enforcing it
in the database would mean a claims table or a trigger — a new durable object,
its own backfill and its own failure modes — for a window the shared advisory
lock already closes.

**What counts as a claim** is narrower than "an active row", and the difference
is the ``reminder`` mode. The scheduler only ever picks up ``mode == "auto"``
(``tasks/scheduler.py``), so a reminder row never sends by itself: it notifies
the user and waits for them to publish. Counting it as a claim would refuse
exactly that publish and make "Remind to post" undeliverable. A ``publishing``
row of either mode IS at the platform right now, so it is a claim.

Same-table uniqueness is unchanged and still stricter: a post still has at most
one ACTIVE scheduled row per account, reminder or not.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, or_

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.coded_http_error import DELIVERY_CLAIMED, CodedHTTPException


@dataclass(frozen=True)
class DeliveryClaim:
    """Whatever currently holds the delivery slot for one (post, account)."""

    #: ``publish`` — a ``publish_tasks`` row. ``schedule`` — a ``scheduled_posts`` row.
    kind: str
    id: object
    status: str
    mode: Optional[str] = None


class DeliveryClaimConflict(CodedHTTPException):
    """A second delivery was asked for while one is already claimed.

    409 with a plain string detail and the ``delivery_claimed`` code, like
    ``AlreadyPublishing``, so the composer reads it as the conflict it is; ``claim`` carries what holds the slot, which
    is what the MCP tools turn into ``already_publishing`` /
    ``already_scheduled`` with the winner's id.
    """

    def __init__(self, claim: DeliveryClaim) -> None:
        self.claim = claim
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This post is already being published to that account. "
                "Wait for it to finish before scheduling another delivery."
            ),
            code=DELIVERY_CLAIMED,
        )


def _scheduled_claim_clause():
    """The scheduled rows that deliver on their own, or are delivering now."""
    return or_(
        ScheduledPost.status == "publishing",
        and_(ScheduledPost.status == "pending", ScheduledPost.mode == "auto"),
    )


def live_publish_claim(
    db, post_id, connection_id, *, exclude_id=None
) -> Optional[DeliveryClaim]:
    """A ``publish_tasks`` row holding this pair's slot, or ``None``.

    ``exclude_id`` is the caller's own row — a batch retry re-arming a failed
    delivery must not be refused by the row it is re-arming.
    """
    from app.services.publish.direct import ACTIVE_TASK_STATUSES

    query = db.query(PublishTask).filter(
        PublishTask.post_id == post_id,
        PublishTask.social_connection_id == connection_id,
        PublishTask.status.in_(ACTIVE_TASK_STATUSES),
    )
    if exclude_id is not None:
        query = query.filter(PublishTask.id != exclude_id)
    row = query.order_by(PublishTask.created_at.asc()).first()
    if row is None:
        return None
    return DeliveryClaim(kind="publish", id=row.id, status=row.status)


def publishing_accounts(db, post_ids, connection_ids) -> list[str]:
    """The accounts among ``connection_ids`` a direct publish of any of
    ``post_ids`` still holds (``pending``, or ``publishing`` — a thread waiting
    on its next part too). A Studio board post is sent as its shadow or its
    saved draft: a Queue that saved a new copy of it would pass the per-post
    claim and send the thread twice (``graph/pipeline/schedule_ops``)."""
    from app.services.publish.direct import ACTIVE_TASK_STATUSES

    posts = _uuids(post_ids)
    accounts = {str(cid) for cid in connection_ids if cid}
    if not posts or not accounts:
        return []
    rows = db.query(PublishTask.social_connection_id).filter(
        PublishTask.post_id.in_(posts),
        PublishTask.status.in_(ACTIVE_TASK_STATUSES),
    ).all()
    return sorted({str(cid) for (cid,) in rows if cid and str(cid) in accounts})


def delivered_accounts(db, post_ids, connection_ids) -> dict[str, str]:
    """Which of ``connection_ids`` already got any of ``post_ids``: ``published``
    (a direct publish that succeeded, a delivery that published) or ``partial``
    (a thread that failed after some parts went live, either table — only the
    original row's retry resumes it; a fresh delivery repeats its parts, as
    ``mcp/publish_guards.require_no_partial_delivery`` holds for the MCP). A
    Studio board post is sent as its shadow or its saved draft
    (``graph/pipeline/schedule_ops``): a Queue that saved a new copy would pass
    every per-post check and send it again."""
    posts = _uuids(post_ids)
    accounts = {str(cid) for cid in connection_ids if cid}
    if not posts or not accounts:
        return {}
    out: dict[str, str] = {}
    for model, sent, broken in (
        (PublishTask, ("success",), ("failed",)),
        (ScheduledPost, ("published",), ("failed", "cancelled", "skipped")),
    ):
        rows = db.query(model.social_connection_id, model.status, model.published_part_count).filter(
            model.post_id.in_(posts),
            or_(model.status.in_(sent), and_(model.status.in_(broken), model.published_part_count > 0)),
        ).all()
        for cid, row_status, _parts in rows:
            key = str(cid) if cid else None
            if key in accounts and out.get(key) != "published":
                out[key] = "published" if row_status in sent else "partial"
    return out


def unconfirmed_accounts(db, post_ids, connection_ids) -> list[str]:
    """Which of ``connection_ids`` may already show one of ``post_ids``: a failed
    delivery, either table, the network never confirmed
    (``publish_failure_codes.may_be_live``)."""
    from app.services.publish_failure_codes import may_be_live

    posts, accounts = _uuids(post_ids), _uuids(connection_ids)
    if not posts or not accounts:
        return []
    return sorted({
        str(cid)
        for model in (PublishTask, ScheduledPost)
        for cid, code, reason in db.query(model.social_connection_id, model.failure_code, model.media_reason).filter(
            model.post_id.in_(posts), model.social_connection_id.in_(accounts), model.status == "failed",
        )
        if may_be_live(code, reason)
    })


def refusal_for_copy(db, post_ids, connection_ids) -> Optional[tuple[str, list[str]]]:
    """``(code, accounts)`` refusing a NEW copy of ``post_ids`` for
    ``connection_ids``, or None: ``already_publishing`` while a direct publish is
    still out (a thread waiting on part 2 too), ``already_published`` once it went
    out, ``partial_delivery`` when a thread reached the account only partly,
    ``outcome_unconfirmed`` when the network never said whether it went out."""
    sending = publishing_accounts(db, post_ids, connection_ids)
    if sending:
        return "already_publishing", sending
    out = delivered_accounts(db, post_ids, connection_ids)
    for code, kind in (("already_published", "published"), ("partial_delivery", "partial")):
        hit = sorted(cid for cid, value in out.items() if value == kind)
        if hit:
            return code, hit
    unsure = unconfirmed_accounts(db, post_ids, connection_ids)
    return ("outcome_unconfirmed", unsure) if unsure else None


def _uuids(values) -> list[UUID]:
    out = []
    for value in values:
        try:
            if value:
                out.append(value if isinstance(value, UUID) else UUID(str(value)))
        except ValueError:
            continue
    return out


def live_schedule_claim(
    db, post_id, connection_id, *, exclude_id=None
) -> Optional[DeliveryClaim]:
    """A ``scheduled_posts`` row holding this pair's slot, or ``None``."""
    query = db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post_id,
        ScheduledPost.social_connection_id == connection_id,
        _scheduled_claim_clause(),
    )
    if exclude_id is not None:
        query = query.filter(ScheduledPost.id != exclude_id)
    row = query.order_by(ScheduledPost.scheduled_at.asc()).first()
    if row is None:
        return None
    return DeliveryClaim(
        kind="schedule", id=row.id, status=row.status, mode=row.mode
    )


def live_claim(
    db, post_id, connection_id, *, exclude_task_id=None, exclude_schedule_id=None
) -> Optional[DeliveryClaim]:
    """The one live claim on this (post, account), from either table."""
    return live_publish_claim(
        db, post_id, connection_id, exclude_id=exclude_task_id
    ) or live_schedule_claim(
        db, post_id, connection_id, exclude_id=exclude_schedule_id
    )


__all__ = [
    "DeliveryClaim",
    "DeliveryClaimConflict",
    "delivered_accounts",
    "live_claim",
    "live_publish_claim",
    "live_schedule_claim",
    "publishing_accounts",
    "refusal_for_copy",
    "unconfirmed_accounts",
]
