"""A Studio chat's calendar ops beside save, schedule and cancel: move a delivery or a
dated draft, retry a failed delivery, duplicate a post, and bring a calendar post onto
the board — served
as :mod:`app.services.studio_actions`' ops (that module imports this one at its end;
its helpers are read inside each call)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User

if TYPE_CHECKING:
    from app.services.studio_actions import ActionResult


def move_delivery(db: Session, user: User, scheduled_post_id, at: datetime) -> ActionResult:
    """Re-time one queued delivery in place (``reschedule_ops``: same row, same
    copy, the pace checked for the new time with the row left out)."""
    from app.mcp import reschedule_ops
    from app.mcp.bulk_drafts_ops import _refusals
    from app.services.studio_actions import ActionResult, StudioPrincipal, _error_body, _iso, _refusal, horizon_code

    base = {"scheduled_post_ids": [str(scheduled_post_id)]}
    sp = _owned_delivery(db, user, scheduled_post_id)
    if sp is None:
        return ActionResult(op="move", ok=False, code="not_found", **base)
    if sp.status == "failed":  # a failed post moved to a time is a retry then
        return retry_delivery(db, user, sp.id, at)
    refused = _not_movable(sp)
    if refused:
        return ActionResult(op="move", ok=False, code=refused, post_id=str(sp.post_id),
                            connection_ids=[str(sp.social_connection_id)], at=_iso(sp.scheduled_at), **base)
    if _same_minute(sp.scheduled_at, at):  # a repeat move: "Post 1 is already set for …"
        return ActionResult(op="move", ok=True, code="already_set", post_id=str(sp.post_id),
                            connection_ids=[str(sp.social_connection_id)], at=_iso(sp.scheduled_at), **base)
    code = horizon_code(at)
    if code:
        return ActionResult(op="move", ok=False, code=code, at=_iso(at), **base)
    principal = StudioPrincipal(user_id=user.id)
    try:
        entry = reschedule_ops.check(
            db, principal, user,
            {"scheduled_post_id": UUID(str(scheduled_post_id)), "scheduled_at": at},
            defaultdict(list), set(), {},
        )
        body = reschedule_ops.apply(db, principal, user, entry)
    except _refusals() as exc:
        db.rollback()
        return _refusal("move", _error_body(exc), **base)
    params = {"from": body.get("previous_scheduled_at")}
    if body.get("pace_warning"):
        params["pace_warnings"] = [body["pace_warning"]]
    return ActionResult(
        op="move", ok=True, code="moved", post_id=str(entry["post_id"]),
        connection_ids=[str(entry["connection_id"])], at=body.get("scheduled_at"),
        params=params, **base,
    )


def move_draft(db: Session, user: User, post_id, at: datetime) -> ActionResult:
    """Move a dated draft (no delivery) to another day and time: its ``event_date``, under the post's lock — one
    scheduled, published or archived meanwhile keeps its own (``not_found``)."""
    from app.services import post_generation_receipts as receipts
    from app.services.coded_http_error import CodedHTTPException
    from app.services.posts.locking import lock_post
    from app.services.studio_actions import ActionResult, _accounts, _iso, _owned_post, horizon_code

    post = _owned_post(db, user, post_id)
    if post is not None and lock_post(db, user.id, post.id):
        db.refresh(post)
    else:
        post = None
    if post is None or post.status != "draft":
        db.rollback()
        return ActionResult(op="move", ok=False, code="not_found", post_id=str(post_id))
    if _same_minute(post.event_date, at):
        same = ActionResult(op="move", ok=True, code="already_set", post_id=str(post.id), at=_iso(at),
                            connection_ids=_accounts(post))
        db.rollback()  # the lock
        return same
    if horizon_code(at) == "in_past":
        db.rollback()
        return ActionResult(op="move", ok=False, code="in_past", post_id=str(post_id), at=_iso(at))
    try:
        change = receipts.begin(db, post.id)
    except CodedHTTPException as refused:
        db.rollback()
        return ActionResult(op="move", ok=False, code=refused.code, post_id=str(post_id))
    previous = post.event_date
    post.event_date = at
    receipts.end(db, change)
    db.commit()
    return ActionResult(
        op="move", ok=True, code="moved", post_id=str(post.id), at=_iso(at),
        connection_ids=_accounts(post),
        params={"from": _iso(previous), "draft": True},
    )


def _same_minute(current: Optional[datetime], at: datetime) -> bool:
    if current is None:
        return False
    current = current if current.tzinfo else current.replace(tzinfo=timezone.utc)
    return current.replace(second=0, microsecond=0) == at.astimezone(timezone.utc).replace(second=0, microsecond=0)


def _owned_delivery(db: Session, user: User, scheduled_post_id):
    from app.models.scheduled_post import ScheduledPost

    try:
        row_id = scheduled_post_id if isinstance(scheduled_post_id, UUID) else UUID(str(scheduled_post_id))
    except (TypeError, ValueError):
        return None
    return db.query(ScheduledPost).filter(ScheduledPost.id == row_id, ScheduledPost.user_id == user.id).first()


def _not_movable(sp) -> Optional[str]:
    """Why a delivery cannot be re-timed from the chat, read from its row — the
    re-time's own refusal is one ``conflict`` for all of them (``reschedule_ops``)."""
    if sp.status == "publishing":
        return "already_publishing"
    if sp.status == "published":
        return "already_published"
    if sp.status not in ("pending", "reminded"):
        return "not_found"
    if sp.mode == "reminder":
        return "reminder_only"
    return None


def retry_delivery(db: Session, user: User, scheduled_post_id, at: datetime) -> ActionResult:
    """Re-arm one FAILED delivery at ``at`` — the calendar's own retry (PATCH
    ``/scheduled-posts/{id}`` with a time: back to pending, its alert re-armed, the
    post back on the Scheduled tab, ``delivery_rearm.rearm_delivery``). An account
    that must be reconnected first is said so (``delivery_rearm.connection_needs_reconnect``)."""
    from fastapi import HTTPException

    from app.services.studio_actions import ActionResult, _error_body, _iso, _refusal, horizon_code
    from app.schemas.scheduled_post import UpdateScheduledPostRequest
    from app.services.delivery_rearm import connection_needs_reconnect
    from app.services.plan_limits import LimitExceeded
    from app.services.publish_failure_codes import may_be_live
    from app.services.scheduled_posts_write import _update_scheduled_post

    base = {"scheduled_post_ids": [str(scheduled_post_id)]}
    sp = _owned_delivery(db, user, scheduled_post_id)
    if sp is None:
        return ActionResult(op="retry", ok=False, code="not_found", **base)
    base.update(post_id=str(sp.post_id), connection_ids=[str(sp.social_connection_id)])
    if sp.status != "failed":
        refused = _not_movable(sp)
        return ActionResult(op="retry", ok=False, code=refused or "not_failed", at=_iso(sp.scheduled_at), **base)
    if may_be_live(sp.failure_code, sp.media_reason):
        # It may already be on the account: only the person who looked there sends it again, by the post's own buttons.
        return ActionResult(op="retry", ok=False, code="outcome_unconfirmed", **base)
    if connection_needs_reconnect(sp.social_connection):
        return ActionResult(op="retry", ok=False, code="retry_needs_reconnect", **base)
    code = horizon_code(at)
    if code:
        return ActionResult(op="retry", ok=False, code=code, at=_iso(at), **base)
    try:
        body = _update_scheduled_post(sp.id, UpdateScheduledPostRequest(scheduled_at=at), user, db)
    except (HTTPException, LimitExceeded) as exc:  # LimitExceeded: credits short of the delivery's price
        db.rollback()
        return _refusal("retry", _error_body(exc), **base)
    return ActionResult(op="retry", ok=True, code="retried", at=_iso(getattr(body, "scheduled_at", None) or at), **base)


def duplicate(db: Session, user: User, post_id, *, shadow: bool = False):
    """``(ActionResult, Post | None)``: a copy of the user's post as a new undated
    draft — the calendar's Duplicate (``services.posts.duplicate``: text, parts,
    media, labels; never a schedule). ``shadow``: the copy is a board card's
    session shadow (its media home), not a draft on the calendar."""
    from fastapi import HTTPException

    from app.services.plan_limits import LimitExceeded
    from app.services.posts.duplicate import duplicate_post
    from app.services.studio_actions import ActionResult, _accounts, _error_body, _owned_post, _refusal

    source = _owned_post(db, user, post_id)
    if source is None:
        return ActionResult(op="duplicate", ok=False, code="not_found", post_id=str(post_id)), None
    try:
        copy = duplicate_post(db, user, source.id).post
    except (HTTPException, LimitExceeded) as exc:  # LimitExceeded: a full media library
        db.rollback()
        return _refusal("duplicate", _error_body(exc), post_id=str(post_id)), None
    if shadow:
        copy.status = "session_shadow"
        db.commit()
    return ActionResult(
        op="duplicate", ok=True, code="duplicated", post_id=str(copy.id),
        connection_ids=_accounts(copy), params={"source_post_id": str(source.id)},
    ), copy


def retarget(db: Session, user: User, post: Post, account_ids: list[str]) -> Post:
    """The copy is for ``account_ids`` only ("duplicate post 1 for LinkedIn", tester1): the first
    is its account — its own version, when it had one, becomes the copy's text — the rest are targets."""
    from uuid import UUID as _UUID

    from app.services.post_variants import CONTENT_OVERRIDE_KEY, TARGET_KEY

    settings = {k: dict(v) for k, v in (post.per_connection_settings or {}).items()
                if k in account_ids and isinstance(v, dict)}
    own = settings.get(account_ids[0], {})
    if isinstance(own.get(CONTENT_OVERRIDE_KEY), str):
        post.content = own.pop(CONTENT_OVERRIDE_KEY)
    for cid in account_ids[1:]:
        settings.setdefault(cid, {})[TARGET_KEY] = True
    post.social_connection_id = _UUID(str(account_ids[0]))
    post.per_connection_settings = settings
    db.commit()
    db.refresh(post)
    return post


def board_accounts(post: Post) -> dict:
    """A saved post's accounts as a board post holds them: its main account, its per-account settings (target
    marks, own versions, network settings) and ``accounts_set`` — a draft's accounts are its own (main +
    targets), so an edit never widens them to the chat's. The ``open`` op's board post
    (:func:`board_post`) and a chat opened from a draft (``sessions/create.preload_source_post``). A draft on no
    account (no main, no target mark) is ``accounts_cleared``: the card is for none, never the chat's account
    (as ``draft_pull`` marks one)."""
    from app.services.post_variants import draft_main
    from app.services.sessions.card_edit import sync_primary_settings
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY, MAIN_GONE_KEY

    main, settings = draft_main(post)
    out = {"social_connection_id": main, "per_connection_settings": settings, ACCOUNTS_SET_KEY: True}
    if main is None:
        out[ACCOUNTS_CLEARED_KEY] = True
        if post.main_account_gone:
            out[MAIN_GONE_KEY] = True
    elif post.social_connection_id is None:
        sync_primary_settings(out, set())  # the post's own settings columns were its gone main account's
    return out


def board_post(post: Post) -> dict:
    """A saved draft as a board post linked to it (``saved_draft_id`` at this revision):
    the chat's edit then writes back onto that draft (``edit_drafts.write_saved_drafts``),
    a scheduled one keeping its time and taking the new text."""
    from uuid import uuid4

    now = datetime.now(timezone.utc).isoformat()
    segments = sorted(post.segments, key=lambda s: s.position)
    return {
        "id": str(uuid4()),
        "post": post.content or "",
        "parts": [post.content or "", *[s.content or "" for s in segments]] if segments else None,
        "part_delays": [None, *[s.delay_seconds for s in segments]],
        "is_thread": bool(segments),
        "created_at": now,
        "updated_at": now,
        "model": post.model,
        "topic_tag": post.topic_tag,
        "community_id": post.community_id,
        "share_with_followers": post.share_with_followers,
        "is_ghost": bool(post.is_ghost),
        **board_accounts(post),
        "saved_draft_id": str(post.id),
        "saved_revision": now,
    }


__all__ = ["board_accounts", "board_post", "duplicate", "move_delivery", "move_draft", "retarget", "retry_delivery"]
