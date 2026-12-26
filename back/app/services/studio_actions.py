"""What a Studio chat may DO on the calendar — the SCHEDULE branch's writes.

Every op runs the MCP operations' own code with a Studio principal
(:class:`StudioPrincipal`): ``created_via="chat"``, no grant, and
``bind_snapshot=False`` — a chat schedule publishes the post's current version at
its time, as a web schedule does, because the user keeps editing it in the
composer (``mcp/schedule_ops.schedule_one`` reads the flag). The rules an AI app
meets hold here too, since a model picked the op and the time:

* the near horizon — 2 minutes (``MCP_MIN_LEAD``), checked here first so the
  refusal is a code, never a sentence. No 30-day far bound (``MCP_HORIZON``, an
  AI app's guard): a time the user wrote is theirs, as on the web, so a schedule,
  move or retry may go any distance out (``publish.far_bound``).
  Slot searches ("my best times", "next free slot") still look 30 days ahead;
* the per-account pace, decided under the account lock (``pace_ops``) — but as
  the web does, a WARNING, never a refusal (``pace_ops.pace_for``): the time is
  the user's own (``quoted_this_turn``) or a pace-clean next slot, so a schedule
  or move inside the pace is queued and its result carries ``pace_warnings``
  (each with ``next_allowed_at``);
* the batch credit check across a several-account schedule, and one
  ``RateClass.PUBLISH`` slot per delivery queued (both ``bulk_delivery_ops`` /
  ``schedule_ops``);
* no confirmation: a schedule queues inside Postory and a cancel undoes it.
  An immediate publish asks nothing here either (``studio_publish``).

What it does NOT run: the AI-app gates (``require_publisher``: the "pause AI
access" switch, the MCP kill switches) — this is the user in their own app.

Each op returns :class:`ActionResult` (never raises for a refusal the user can
act on); the graph turns the results into the reply's text and receipt cards.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User

logger = logging.getLogger(__name__)

#: Most ops one turn may run (the MCP batch size).
MAX_OPS = 10
#: Post statuses a saved draft may be reused in (not archived, not sent).
_REUSABLE = ("draft", "scheduled")


@dataclass(frozen=True)
class StudioPrincipal:
    """The caller the MCP operation code sees for a Studio chat.

    Duck-typed like ``McpCaller`` for the attributes the shared ops read:
    ``user_id``, ``grant_id`` (None: no AI-app grant), ``created_via``,
    ``credential`` and, read only by ``schedule_ops.schedule_one``,
    ``bind_snapshot`` and ``schedule_source``; ``in_app``, read by
    ``publish_ops`` (the user's click in Postory approves a publish now: no
    approval page, and only an in-app caller spends that token).
    """

    user_id: UUID
    grant_id: None = None
    is_admin: bool = False
    created_via: str = "chat"
    credential: str = "studio"
    transport: str = "studio"
    bind_snapshot: bool = False
    schedule_source: str = "chat"
    scopes: frozenset = frozenset()
    access_paused: bool = False
    grant_paused: bool = False
    pricing_link: bool = False
    key_kind: None = None
    key_name: None = None
    in_app: bool = True
    #: The reply drafts ``reply_plan_ops._draft_for`` newly created for an in-app
    #: caller, by post id: ``services/studio_replies`` fires their ``post_created``
    #: once the drafts the card cannot send are gone.
    created_drafts: list = field(default_factory=list, compare=False, hash=False)


@dataclass
class ActionResult:
    """One op's outcome. ``code`` is what the reply says (``schedule_finalize``):
    an ok code (``draft_saved``, ``scheduled``, ``queued``, ``moved``,
    ``cancelled``, ``archived``, ``restored``) or the refusal's own code."""

    op: str
    ok: bool
    code: str
    params: dict = field(default_factory=dict)
    post_id: Optional[str] = None
    session_post_id: Optional[str] = None
    scheduled_post_ids: list = field(default_factory=list)
    connection_ids: list = field(default_factory=list)
    at: Optional[str] = None
    next_allowed_at: Optional[str] = None
    issues: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def credit_params(parts: Sequence[Mapping[str, Any]]) -> dict:
    """``{"credits": {"needed", "available"}}`` of the credit gate's refusal among ``parts`` (an MCP error body,
    a preflight's issues), else ``{}``: the numbers the reply says (``agents/graph/credit_refusals``)."""
    for part in parts:
        if not isinstance(part, Mapping) or part.get("code") != "credit_limit":
            continue
        needed, available = part.get("credits_needed"), part.get("credits_available")
        if needed is not None and available is not None:
            return {"credits": {"needed": float(needed), "available": float(available)}}
    return {}


def _refusal(op: str, body: Mapping[str, Any], **base) -> ActionResult:
    """A refusal from an MCP error body (``mcp.errors.error_body``): its code, its
    ``next_allowed_at``, its issue codes, a credit refusal's numbers and the settings only the user can choose
    (``unset``: TikTok's audience on a first post) — never its sentence."""
    issues = [
        str(issue.get("code")) for issue in body.get("issues") or []
        if isinstance(issue, dict) and issue.get("code")
    ]
    unset = list(dict.fromkeys(
        str(issue.get("field") or "").removeprefix("settings.") for issue in body.get("issues") or []
        if isinstance(issue, dict) and issue.get("code") == "setting_required"))
    return ActionResult(
        op=op, ok=False, code=str(body.get("code") or "failed"),
        next_allowed_at=body.get("next_allowed_at"), issues=issues,
        params={**credit_params([body, *(body.get("issues") or [])]), **({"unset": unset} if unset else {})}, **base,
    )


def account_refusal(db: Session, user: User, op: str, body: Mapping[str, Any], connection_id: str,
                    **base) -> ActionResult:
    """:func:`_refusal` of one account of a post: ``not_found`` for an account that is gone (a ``target`` mark kept
    past its disconnect) is ``account_not_found``, never read as the post being gone."""
    from app.services.studio_plan_group import disconnected_ids

    if body.get("code") == "not_found" and disconnected_ids(db, user, [connection_id]):
        body = {**body, "code": "account_not_found"}
    return _refusal(op, body, connection_ids=[connection_id], **base)


def _error_body(exc: BaseException) -> dict:
    from app.mcp.errors import error_body

    return error_body(exc)


def horizon_code(at: datetime, *, now: Optional[datetime] = None) -> Optional[str]:
    """``in_past`` for a time already gone ("at 9" said at 14:00), ``too_soon`` for
    one inside the next 2 minutes, else None — no far bound (module docstring)."""
    from app.services.publish import MCP_MIN_LEAD

    now = now or datetime.now(timezone.utc)
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    if at < now:
        return "in_past"
    if at < now + MCP_MIN_LEAD:
        return "too_soon"
    return None


def _owned_post(db: Session, user: User, post_id) -> Optional[Post]:
    try:
        pid = post_id if isinstance(post_id, UUID) else UUID(str(post_id))
    except (TypeError, ValueError):
        return None
    return db.query(Post).filter(Post.id == pid, Post.user_id == user.id).first()


# --------------------------------------------------------------------------- #
# save
# --------------------------------------------------------------------------- #
def saved_draft(db, user, session_post: Mapping[str, Any]) -> tuple[Optional[Post], Optional[str]]:
    """``(draft, refusal)`` for the draft this board post was saved as.

    A board post is saved once; the card and the chat act on that draft from then
    on. When it is gone the act is refused, never answered with a new copy: a
    draft deleted or archived since (``post_deleted`` / ``post_archived``), or
    one that went out (``already_published`` — a scheduled post that published is
    archived by ``reconcile_post_scheduled_status``). Otherwise the draft is
    reused while it is still a draft (or scheduled) — a board post edited since
    updates it in place (:func:`save_draft`); ``(None, None)`` means save a new
    one (never saved)."""
    from app.services.post_status import was_ever_delivered

    saved_id = session_post.get("saved_draft_id")
    if not saved_id:
        return None, None
    post = _owned_post(db, user, saved_id)
    if post is None:
        return None, "post_deleted"
    if post.status == "published" or (post.status == "archived" and was_ever_delivered(db, post.id, user.id)):
        return None, "already_published"
    if post.status == "archived":
        return None, "post_archived"
    return (post, None) if post.status in _REUSABLE else (None, None)


def _accounts(post: Post) -> list[str]:
    """The accounts a draft is ticked for (its primary, then those marked ``target``) — what a
    receipt names. A version an unticked account still holds is no account of it (
    Move to Drafts on a post for X alone said "Saved to drafts · X, Threads")."""
    from app.services.post_variants import TARGET_KEY, draft_target_ids, has_own_version

    settings = getattr(post, "per_connection_settings", None) or {}
    unticked = {str(key) for key, entry in settings.items()
                if isinstance(entry, Mapping) and entry.get(TARGET_KEY) is not True and has_own_version(entry)}
    return [cid for cid in draft_target_ids(post) if cid not in unticked or cid == str(post.social_connection_id)]


def _unschedule(db: Session, user: User, post: Post) -> int:
    """Cancel every live delivery of ``post`` (back to a draft, the receipt's Cancel
    path); how many were cancelled."""
    from app.models.scheduled_post import ScheduledPost

    rows = (
        db.query(ScheduledPost.id)
        .filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.post_id == post.id,
            ScheduledPost.status.in_(("pending", "reminded")),
        )
        .all()
    )
    return sum(1 for (row_id,) in rows if cancel_delivery(db, user, row_id).ok)


def _gone_elsewhere(db, user, session_post: Mapping[str, Any], accounts: Sequence) -> Optional[Post]:
    """The saved draft that went out to OTHER accounts only, for a Queue or publish
    offer to ``accounts`` it never reached (sent, sending or partly out on none of
    them), else None. A delivered post stays schedulable to another account
    (``publish_guards.require_schedulable``): the card's other versions are queued on
    that one draft, never on a copy the card's per-account claims would not see."""
    from app.services.publish.claims import refusal_for_copy

    post = _owned_post(db, user, session_post.get("saved_draft_id"))
    if post is None or post.status != "archived" or not accounts:
        return None
    return None if refusal_for_copy(db, [post.id], accounts) else post


#: Namespace of a board post revision's save key (:func:`save_key`).
_SAVE_KEY_NS = UUID("5f0c8a52-6d0e-4c1a-9a51-7b1d2f3c4e10")


def save_key(session_post: Mapping[str, Any]) -> Optional[UUID]:
    """The save's idempotency key: one per board post revision (its id and
    ``updated_at``). A turn stopped after its save committed never wrote
    ``saved_draft_id`` back; the resend saves the same revision and gets that draft
    (``create_post`` replays the key), never a second one the post would go out from
    twice."""
    if not session_post.get("id"):
        return None
    from uuid import uuid5

    return uuid5(_SAVE_KEY_NS, f"{session_post.get('id')}:{session_post.get('updated_at') or ''}")


def save_draft(
    db: Session, user: User, state: Mapping[str, Any], session_post: Mapping[str, Any],
    *, unschedule: bool = False, reopen_for: Sequence = (),
):
    """``(ActionResult, Post | None)``: the board post as a draft, through the one
    Studio save path (``studio_drafts.save_session_post``). The caller records
    ``saved_draft_id`` / ``saved_revision`` on the board post from the result.

    ``unschedule`` (an explicit "save as draft"): a draft already scheduled goes
    back to a draft — its deliveries cancelled — and ``params.unscheduled`` counts
    them. A draft gone since it was saved is refused (:func:`saved_draft`) — except
    for ``reopen_for``, accounts a draft that went out elsewhere never reached
    (:func:`_gone_elsewhere`)."""
    from fastapi import HTTPException

    from app.services.studio_drafts import save_session_post

    base = {"session_post_id": str(session_post.get("id") or "") or None}
    reused, gone = saved_draft(db, user, session_post)
    if gone == "already_published" and (elsewhere := _gone_elsewhere(db, user, session_post, reopen_for)):
        reused, gone = elsewhere, None
    if gone is not None:
        return ActionResult(
            op="save_draft", ok=False, code=gone, post_id=str(session_post.get("saved_draft_id")), **base,
        ), None
    if reused is not None:
        params: dict = {"reused": True}
        if session_post.get("saved_revision") != session_post.get("updated_at"):
            # Edited on the board since its save: the same draft takes the edit.
            from app.services.studio_drafts import update_session_draft

            try:
                reused = update_session_draft(db, user, state, session_post, reused).post
            except HTTPException as exc:
                db.rollback()
                body = _error_body(exc)
                return _refusal(
                    "save_draft", {**body, "code": "save_failed", "issues": [{"code": body.get("code")}]}, **base,
                ), None
            params["updated"] = True
        if unschedule and reused.status == "scheduled":
            params["unscheduled"] = _unschedule(db, user, reused)
            db.refresh(reused)
        return ActionResult(
            op="save_draft", ok=True, code="draft_saved", post_id=str(reused.id),
            connection_ids=_accounts(reused), params=params, **base,
        ), reused
    from app.services.studio_placement import provenance

    try:
        saved = save_session_post(db, user, state, session_post, idempotency_key=save_key(session_post),
                                  **provenance(state))
    except HTTPException as exc:
        db.rollback()
        body = _error_body(exc)
        return _refusal("save_draft", {**body, "code": "save_failed", "issues": [{"code": body.get("code")}]}, **base), None
    post = saved.post
    if saved.replayed and post.status not in _REUSABLE:
        # This revision was saved before (a stopped turn's save the board never learned
        # of) and is gone since: refused as any gone draft is, never a second copy.
        from app.services.post_status import was_ever_delivered

        delivered = post.status == "published" or was_ever_delivered(db, post.id, user.id)
        code = "already_published" if delivered else "post_archived"
        return ActionResult(op="save_draft", ok=False, code=code, post_id=str(post.id), **base), None
    return ActionResult(
        op="save_draft", ok=True, code="draft_saved", post_id=str(post.id),
        connection_ids=_accounts(post), **base,
    ), post


# --------------------------------------------------------------------------- #
# schedule · next slot
# --------------------------------------------------------------------------- #
def schedule(
    db: Session,
    user: User,
    post: Post,
    connection_ids: Sequence,
    at,
    *,
    session_post_id: Optional[str] = None,
) -> list[ActionResult]:
    """Queue ``post`` to each account at ``at`` — an aware datetime, or
    ``queue.NEXT_SLOT`` for each account's next free posting slot.

    One ok result for the deliveries queued (``scheduled`` / ``queued``) and one
    refusal per account refused (its code, ``next_allowed_at`` for the pace). A
    several-account schedule is checked as a whole first (credits).
    """
    from app.mcp import bulk_delivery_ops
    from app.mcp.errors import McpFailure
    from app.services import generation_scope
    from app.services.publish.queue import NEXT_SLOT

    slot = at == NEXT_SLOT
    op = "schedule_next_slot" if slot else "schedule"
    base = {"post_id": str(post.id), "session_post_id": session_post_id}
    ids = [str(cid) for cid in dict.fromkeys(str(c) for c in connection_ids if c)]
    if not ids:
        return [ActionResult(op=op, ok=False, code="no_account", **base)]
    if not slot:
        code = horizon_code(at)
        if code:
            return [ActionResult(op=op, ok=False, code=code, at=_iso(at), connection_ids=ids, **base)]
    principal: Any = StudioPrincipal(user_id=user.id)
    items = [
        {"post_id": post.id, "scheduled_at": at, "connection_id": UUID(cid)}
        for cid in ids
    ]
    if generation_scope.current() is not None:
        # A ``generate_post`` request: the app's own gates and limits, as ``schedule_draft``.
        from app.mcp.errors import Denied
        from app.services import generation_schedule

        try:
            principal = generation_schedule.principal(db, user)
        except Denied:
            return [ActionResult(op=op, ok=False, code=generation_schedule.SCHEDULE_NOT_ALLOWED, connection_ids=ids, **base)]
        for item in items:
            item["idempotency_key"] = generation_schedule.delivery_key(post.id, item["connection_id"])
    try:
        lines = bulk_delivery_ops._schedule(db, principal, user, items, None, solo=True)
    except McpFailure as exc:  # the batch credit check (or slots off) refuses the whole call
        db.rollback()
        body = _error_body(exc)
        if body.get("code") == "slots_off":
            return [ActionResult(op=op, ok=False, code="slots_off", params={"accounts": body.get("accounts") or []},
                                 connection_ids=body.get("connection_ids") or ids, **base)]
        return [_refusal(op, body, connection_ids=ids, **base)]
    queued, already, results = [], [], []
    for cid, line in zip(ids, lines):
        if not line.get("ok"):
            results.append(account_refusal(db, user, op, line.get("error") or {}, cid, **base))
        elif line.get("already_scheduled"):
            already.append((cid, line))
        elif line.get("scheduled_post_id") and line.get("status") in ("pending", "reminded"):
            queued.append((cid, line))
        else:
            # A replayed key whose row is no longer queued: nothing was scheduled.
            results.append(ActionResult(op=op, ok=False, code="not_queued", connection_ids=[cid], **base))
    if queued:
        warnings = [line["pace_warning"] for _cid, line in queued if line.get("pace_warning")]
        params: dict = {"pace_warnings": warnings} if warnings else {}
        # Each account's own time when they differ (each one's next free slot):
        # the reply and the receipt name them apart (``schedule_finalize``).
        times = [{"connection_id": cid, "at": _iso(line.get("scheduled_at"))} for cid, line in queued]
        if len({t["at"] for t in times}) > 1:
            params["times"] = times
        results.insert(0, ActionResult(
            op=op, ok=True, code="queued" if slot else "scheduled",
            scheduled_post_ids=[line["scheduled_post_id"] for _cid, line in queued],
            connection_ids=[cid for cid, _line in queued],
            at=queued[0][1].get("scheduled_at"), params=params, **base,
        ))
    if already:
        results.append(ActionResult(
            op=op, ok=False, code="already_scheduled",
            scheduled_post_ids=[line["scheduled_post_id"] for _cid, line in already],
            connection_ids=[cid for cid, _line in already],
            at=already[0][1].get("scheduled_at"), **base,
        ))
    return results


# --------------------------------------------------------------------------- #
# cancel (a move is ``studio_post_ops``)
# --------------------------------------------------------------------------- #
def cancel_delivery(db: Session, user: User, scheduled_post_id, *,
                    refuse_publishing: bool = False) -> ActionResult:
    """Cancel one delivery and return its post to a draft — the web's and
    ``delivery_ops.run_cancel``'s path (post row, delivery lock, row lock), minus
    the AI-app gates.

    ``refuse_publishing``: a row the scheduler claimed (``publishing`` under the
    lock) is left untouched — rolled back, no cancel request stamped — and refused
    ``publishing``, and a row no longer queued (cancelled or skipped since) is refused
    ``not_queued``; for a caller that cancels only as one step of a larger change it
    undoes when a step fails (the agent's setup change, /D8). ``params.mode``
    is the locked row's mode (``auto`` | ``reminder``)."""
    from fastapi import HTTPException

    from app.models.scheduled_post import ScheduledPost
    from app.services.publish import cancel_scheduled_post, lock_for_cancel
    from app.services.publish.locks import lock_post_delivery
    from app.services.publish.schedule import ACTIVE_DELIVERY_STATUSES

    base = {"scheduled_post_ids": [str(scheduled_post_id)]}
    try:
        row_id = UUID(str(scheduled_post_id))
    except (TypeError, ValueError):
        return ActionResult(op="cancel", ok=False, code="not_found", **base)
    sp = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.id == row_id, ScheduledPost.user_id == user.id)
        .first()
    )
    if sp is None:
        return ActionResult(op="cancel", ok=False, code="not_found", **base)
    try:
        # Post row → delivery lock → the row (`lock_post_delivery`).
        locked = lock_post_delivery(db, user.id, sp.post_id, sp.social_connection_id)
        sp = lock_for_cancel(db, user, sp.id) if locked else None
        if sp is None:
            db.rollback()
            return ActionResult(op="cancel", ok=False, code="not_found", **base)
        if refuse_publishing and sp.status == "publishing":
            db.rollback()
            return ActionResult(op="cancel", ok=False, code="publishing", **base)
        if refuse_publishing and sp.status not in ACTIVE_DELIVERY_STATUSES:
            # Cancelled or skipped in the Calendar since the caller looked: no cancel of its own.
            db.rollback()
            return ActionResult(op="cancel", ok=False, code="not_queued", **base)
        post_id, connection_id, at = sp.post_id, sp.social_connection_id, sp.scheduled_at
        mode = sp.mode or "auto"
        body = cancel_scheduled_post(db, user, sp, return_to_draft=True)
    except HTTPException as exc:
        db.rollback()
        return _refusal("cancel", _error_body(exc), **base)
    ok = body.get("status") == "cancelled"

    # What the reply says beside the cancel (``schedule_finalize``): the post's
    # deliveries still live on other accounts, and whether it is a draft again.
    still_live = [
        str(cid) for (cid,) in db.query(ScheduledPost.social_connection_id).filter(
            ScheduledPost.user_id == user.id, ScheduledPost.post_id == post_id,
            ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
        ).all()
    ]
    return ActionResult(
        op="cancel", ok=ok, code="cancelled" if ok else "cancel_requested",
        post_id=str(post_id), connection_ids=[str(connection_id)], at=_iso(at),
        params={"still_live": still_live, "draft": body.get("post_status") == "draft", "mode": mode}, **base,
    )


# The archive (``studio_archive``), served here as every other op. At the end: that module
# reads this one's helpers.
from app.services.studio_archive import archive_post  # noqa: E402
from app.services.studio_post_ops import (  # noqa: E402
    board_post, duplicate, move_delivery, move_draft, retry_delivery,
)

__all__ = [
    "MAX_OPS",
    "ActionResult",
    "StudioPrincipal",
    "archive_post",
    "cancel_delivery",
    "board_post",
    "duplicate",
    "horizon_code",
    "move_delivery",
    "move_draft",
    "retry_delivery",
    "save_draft",
    "save_key",
    "saved_draft",
    "schedule",
]
