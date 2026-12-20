"""A Studio chat's archive and restore — the archive section of
:mod:`app.services.studio_actions`, which serves them as its ops (its helpers are read
inside each call: that module imports this one at its end). The agent never deletes a
post forever: that is the user's own act, in their Archive."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.user import User

if TYPE_CHECKING:
    from app.services.studio_actions import ActionResult


def archive_post(db: Session, user: User, post_id, *, session_post_id: Optional[str] = None) -> ActionResult:
    """The post goes to the archive (its queued deliveries cancelled, every account's —
    ``params.cancelled`` names them; ``services.posts.archive``): the click on an archive
    offer, or a board card's Remove. A post that went out stays on the network: it reads
    as published from its deliveries (a delivered post is ``archived`` in the table,
    ``post_status``), never a ``published`` status no post has."""
    from fastapi import HTTPException

    from app.services.post_status import was_ever_delivered
    from app.services.posts.archive import archive_post as archive
    from app.services.posts.locking import lock_post
    from app.services.studio_actions import ActionResult, _accounts, _error_body, _owned_post, _refusal

    base = {"post_id": str(post_id), "session_post_id": session_post_id}
    post = _owned_post(db, user, post_id)
    if post is None:
        return ActionResult(op="delete", ok=False, code="not_found", **base)
    if post.status == "archived" and was_ever_delivered(db, post.id, user.id):
        return ActionResult(op="delete", ok=False, code="published_stays", **base)
    if post.status == "archived":
        return ActionResult(op="delete", ok=True, code="archived", params={"already": True}, **base)
    was_scheduled = post.status == "scheduled"
    # The post's lock before the read of what the archive cancels: a delivery scheduled or revived
    # between the two (writers take this lock first) was cancelled unnamed, never re-armed.
    lock_post(db, user.id, post.id)
    cancelled = _queued(db, user, post.id)  # every account's: the reply names them all
    try:
        archive(db, user, post)
    except HTTPException as exc:  # a delivery is mid-publish
        db.rollback()
        return _refusal("delete", {**_error_body(exc), "code": "publishing_now"}, **base)
    return ActionResult(
        op="delete", ok=True, code="archived",
        connection_ids=_accounts(post),
        params={"was_scheduled": was_scheduled, "cancelled": cancelled}, **base,
    )


def archive_if_queued(db: Session, user: User, post_id, *, session_post_id: Optional[str] = None) -> Optional[ActionResult]:
    """:func:`archive_post` for a board card's post that has a publish queued or out now — the chat's
    "delete post 2" and the card's Remove post alike (a card archived alone left its delivery to go
    out); None when nothing is queued (the post stays as it is). A delivery out now — a row the
    scheduler claimed (``publishing``) or a Publish now in flight — goes through it too, so its
    mid-publish guard refuses (``publishing_now``) and the card stays."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.posts.guards import IN_FLIGHT_PUBLISH_TASK_STATUSES

    queued = db.query(ScheduledPost.id).filter(
        ScheduledPost.user_id == user.id, ScheduledPost.post_id == post_id,
        ScheduledPost.status.in_(("pending", "reminded", "publishing")),
    ).first() or db.query(PublishTask.id).filter(
        PublishTask.user_id == user.id, PublishTask.post_id == post_id,
        PublishTask.status.in_(IN_FLIGHT_PUBLISH_TASK_STATUSES),
    ).first()
    return archive_post(db, user, post_id, session_post_id=session_post_id) if queued else None


def card_links(card: dict) -> list:
    """The posts a board card owns, each once: its saved draft (``saved_draft_id``) and its shadow
    (``db_post_id``), which the scheduler delivers too."""
    from uuid import UUID

    links = []
    for key in ("saved_draft_id", "db_post_id"):
        try:
            links.append(UUID(str(card.get(key))))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(links))


def _archive_waiting_draft(db: Session, user: User, card: dict) -> Optional[ActionResult]:
    """:func:`archive_post` on the card's saved draft with nothing queued; None when it has none, it is in
    the archive already or any of it went out (a restore could not bring that back)."""
    from app.services.post_status import was_ever_delivered
    from app.services.studio_actions import _owned_post

    draft_id = card.get("saved_draft_id")
    post = _owned_post(db, user, draft_id) if draft_id else None
    if post is None or post.status not in ("draft", "scheduled") or was_ever_delivered(db, post.id, user.id):
        return None
    return archive_post(db, user, post.id, session_post_id=str(card.get("id")))


def archive_card(db: Session, user: User, card: dict, *, draft_too: bool = False) -> Optional[ActionResult]:
    """:func:`archive_if_queued` on every post the card owns (:func:`card_links`): None when neither
    has a publish queued; a refusal when one is mid-publish (checked on all before any is archived);
    else the archive, ``params.cancelled`` naming every delivery cancelled and
    ``params.cancelled_post_ids`` the posts archived, so a restore brings back the same ones.
    ``draft_too``: its saved draft whatever is queued — the chat's archive offer, which says the post goes
    to the Archive (an unscheduled post's draft stayed on the Calendar)."""
    links = card_links(card)
    session_post_id = str(card.get("id"))
    for link in links:  # one mid-publish refuses the whole remove, before anything is cancelled
        if (refusal := _in_flight(db, user, link, session_post_id)) is not None:
            return refusal
    done = [r for r in (archive_if_queued(db, user, link, session_post_id=session_post_id) for link in links) if r]
    if draft_too and not any(r.post_id == str(card.get("saved_draft_id")) for r in done):
        if (draft := _archive_waiting_draft(db, user, card)) is not None:
            done.insert(0, draft)
    if not done:
        return None
    if refused := next((r for r in done if not r.ok), None):
        return refused
    cancelled = sorted((q for r in done for q in (r.params or {}).get("cancelled") or []), key=lambda q: q["at"] or "")
    first = done[0]
    first.params = {**(first.params or {}), "cancelled": cancelled,
                    "cancelled_post_ids": [r.post_id for r in done if not (r.params or {}).get("already")]}
    return first


def _in_flight(db: Session, user: User, post_id, session_post_id: Optional[str] = None) -> Optional[ActionResult]:
    """The ``publishing_now`` refusal when a delivery of the post is out now
    (``posts.guards.refuse_if_mid_publish``'s read), else None — itself, never :func:`archive_post`'s
    answer, which reads an already archived post as archived."""
    from fastapi import HTTPException

    from app.services.posts.guards import refuse_if_mid_publish
    from app.services.studio_actions import _error_body, _refusal

    try:
        refuse_if_mid_publish(db, [post_id], user.id)
    except HTTPException as exc:
        db.rollback()
        return _refusal("delete", {**_error_body(exc), "code": "publishing_now"},
                        post_id=str(post_id), session_post_id=session_post_id)
    return None


def archive_with_shadow(db: Session, user: User, post_id, shadow_id=None) -> ActionResult:
    """:func:`archive_post` on a calendar post; when it is a board card's saved draft, the card's
    shadow (``shadow_id``) has its queued publishes cancelled too (:func:`archive_if_queued`) — else the
    archive offer's calendar entry for a card would leave the shadow's delivery to go out. A shadow mid-publish refuses before anything is archived; ``params.cancelled``
    names both posts' deliveries, ``params.cancelled_post_ids`` the posts they were on."""
    if shadow_id and str(shadow_id) != str(post_id):
        if (refusal := _in_flight(db, user, shadow_id)) is not None:
            refusal.post_id = str(post_id)
            return refusal
    result = archive_post(db, user, post_id)
    if not result.ok or not shadow_id or str(shadow_id) == str(post_id):
        return result
    shadow = archive_if_queued(db, user, shadow_id)
    gone = (shadow.params or {}).get("cancelled") or [] if shadow is not None and shadow.ok else []
    if gone:
        own = (result.params or {}).get("cancelled") or []
        result.params = {**(result.params or {}), "cancelled": sorted([*own, *gone], key=lambda q: q["at"] or ""),
                         "cancelled_post_ids": [str(post_id), str(shadow_id)]}
    return result


def _queued(db: Session, user: User, post_id) -> list[dict]:
    """``[{connection_id, at}]`` of the post's queued deliveries, soonest first — what an
    archive cancels and the reply says it did."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.studio_actions import _iso

    rows = (
        db.query(ScheduledPost.social_connection_id, ScheduledPost.scheduled_at, ScheduledPost.id)
        .filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id == post_id,
                ScheduledPost.status.in_(("pending", "reminded")))
        .order_by(ScheduledPost.scheduled_at.asc())
        .all()
    )
    return [{"connection_id": str(cid), "at": _iso(at), "scheduled_post_id": str(sp_id)} for cid, at, sp_id in rows]


def restore_archived(db: Session, user: User, post_id, delivery_ids: Sequence = ()) -> ActionResult:
    """Undo an archive from chat (tester1: "restore it" said "Restored!" and the post stayed
    archived, its publish cancelled, the board empty): the draft is a draft again, and each delivery the
    archive cancelled (``delivery_ids``) goes out at its own time when that is still ahead
    (``_update_scheduled_post``: the calendar's re-time, the post back on Scheduled) — ``params.rearmed``;
    one whose time is gone (at or before now) — ``params.passed`` — and one the re-arm refused (credits, a
    limit, the horizon, a conflict) — ``params.refused`` — are deleted with every other cancelled row the
    post holds that ``publish.cancel.rows_to_keep_clause`` does not keep, as the web's Restore does
    (``posts.archive.return_to_draft``: a draft has zero schedule rows; a cancelled row left under it drew a
    second "Cancelled" card on the Calendar). A retry is "schedule it for …", never a second
    restore. Nothing to undo: ``not_archived``."""
    from uuid import UUID

    from fastapi import HTTPException

    from app.models.scheduled_post import ScheduledPost
    from app.schemas.scheduled_post import UpdateScheduledPostRequest
    from app.services.plan_limits import LimitExceeded
    from app.services.scheduled_posts_write import _update_scheduled_post
    from app.services.studio_actions import ActionResult, _error_body, _iso, _owned_post, credit_params

    from app.services.post_status import was_ever_delivered
    from app.services.posts.archive import restored_event_date
    from app.services.publish.cancel import rows_to_keep_clause

    ids = [UUID(str(i)) for i in delivery_ids or [] if i]
    post = _owned_post(db, user, post_id)
    if post is None or post.status != "archived":
        return ActionResult(op="restore", ok=False, code="not_archived", post_id=str(post_id))
    if was_ever_delivered(db, post.id, user.id):
        # Went out: it stays where it is (a copy is the way to post it again), never back to a draft.
        return ActionResult(op="restore", ok=False, code="went_out", post_id=str(post_id))
    # Its own day, by the web's Restore rule for a draft that drops nothing:
    # kept when today or later, else now. The cancelled rows stay here for the re-arm, so their
    # time is never the draft's (the draft jumped onto its kept row's day), nor is a dropped one's.
    post.event_date = restored_event_date(post.event_date, None)
    post.status = "draft"
    db.commit()
    rows = db.query(ScheduledPost).filter(ScheduledPost.id.in_(ids), ScheduledPost.user_id == user.id,
                                          ScheduledPost.post_id == post.id,
                                          ScheduledPost.status == "cancelled").all() if ids else []
    rearmed, passed, refused = [], [], []
    for sp in sorted(rows, key=lambda r: r.scheduled_at):
        line = {"connection_id": str(sp.social_connection_id), "at": _iso(sp.scheduled_at),
                "scheduled_post_id": str(sp.id)}
        at = sp.scheduled_at if sp.scheduled_at.tzinfo else sp.scheduled_at.replace(tzinfo=timezone.utc)
        if at <= datetime.now(timezone.utc):  # only a time gone is passed; a far or near one is re-timed
            passed.append(line)
            continue
        try:
            _update_scheduled_post(sp.id, UpdateScheduledPostRequest(scheduled_at=sp.scheduled_at), user, db)
            rearmed.append(line)
        except (HTTPException, LimitExceeded) as exc:  # LimitExceeded: the cap and a credit shortfall alike
            db.rollback()
            refused.append({**line, **credit_params([_error_body(exc)])})
    # What the re-arm left cancelled — passed, refused, and any older cancelled row — leaves the post: a
    # restored draft has no dead row, a re-armed post only its live ones.
    db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.user_id == user.id,
        ScheduledPost.status == "cancelled", ~rows_to_keep_clause(),
    ).delete(synchronize_session=False)
    db.commit()
    return ActionResult(op="restore", ok=True, code="restored", post_id=str(post.id),
                        params={"rearmed": rearmed, "passed": passed, "refused": refused})


def restore_card(db: Session, user: User, card: dict, *, draft_too: bool = False) -> Optional[ActionResult]:
    """The calendar half of a card coming back to the board: each post its archive cancelled deliveries on
    (``cancelled_delivery_post_ids``; a card archived before they were named: its saved draft) restored
    with them (:func:`restore_archived`); ``draft_too``: its saved draft whatever its archive cancelled
    (the web's restore). The ids leave the card: a refused re-arm is retried by "schedule it for …".
    None when the card names no such post."""
    ids = card.pop("cancelled_delivery_ids", None) or []
    recorded = [str(p) for p in card.pop("cancelled_delivery_post_ids", None) or [] if p]
    draft = card.get("saved_draft_id") if draft_too or not recorded else None
    parents = list(dict.fromkeys([str(draft)] * bool(draft) + recorded))
    if not parents:
        return None
    from app.services.studio_actions import ActionResult

    merged: dict = {"rearmed": [], "passed": [], "refused": []}
    ok, code = False, "not_archived"
    for parent in parents:
        result = restore_archived(db, user, parent, ids)
        if not result.ok:
            code = result.code if result.code == "went_out" else code
            continue
        ok = True
        for key in merged:
            merged[key] += (result.params or {}).get(key) or []
    return ActionResult(op="restore", ok=ok, code="restored" if ok else code, post_id=parents[0],
                        params=merged)


__all__ = ["archive_card", "archive_if_queued", "archive_post", "archive_with_shadow", "card_links", "restore_archived", "restore_card"]
