"""Scheduling a ``generate_post`` request's own new posts by its words (
Architecture 5).

With the publish scope (``generation_turn.may_schedule``, read again from the live grant as the post is queued)
a schedule runs as ``schedule_draft`` does: the same gates, horizon, pace, preflight, credits and rate limit, under the
app's own principal (:func:`principal`), bound to the copy it validated. Without it, or refused, the draft is dated at the
time asked and the answer warns (``params.not_scheduled`` on its result, :func:`queue_or_date`).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional, Sequence
from uuid import UUID, uuid5

from app.services import generation_scope

logger = logging.getLogger(__name__)

#: No right to schedule: no publish scope, publishing off, the app or AI access paused, revoked.
SCHEDULE_NOT_ALLOWED = "schedule_not_allowed"
#: Namespace of a generation's delivery keys.
_KEY_NS = UUID("2c1c7a34-8f0e-4b8f-9b7e-5a0a3d1f6c22")


def principal(db, user):
    """The app that made the running generation, as its own calls are made; :class:`Denied` when it may not publish now."""
    from app.mcp.auth import McpCaller
    from app.mcp.errors import Denied
    from app.mcp.gates import require_publisher
    from app.mcp.registry import SCOPE_PUBLISH, SCOPE_READ
    from app.models.post_generation import PostGeneration
    from app.services.publish.mcp_authorization import grant_denial

    row = db.get(PostGeneration, generation_scope.current())
    if row is None or row.user_id != user.id or grant_denial(
            db, user_id=user.id, grant_id=row.grant_id, token_version=user.token_version or 0) is not None:
        raise Denied("This app may not schedule posts now.", code=SCHEDULE_NOT_ALLOWED)
    caller = McpCaller(
        user_id=user.id, is_admin=bool(user.is_admin), scopes=frozenset({SCOPE_READ, SCOPE_PUBLISH}),
        grant_id=row.grant_id, transport="rest" if row.created_via == "api" else "mcp",
        is_app_reviewer=bool(user.is_app_reviewer),
    )
    require_publisher(db, caller)
    return caller


def delivery_key(post_id: Any, connection_id: Any) -> Optional[UUID]:
    """One per post and account of the running generation: a turn run again queues nothing twice."""
    generation = generation_scope.current()
    return uuid5(_KEY_NS, f"{generation}:{post_id}:{connection_id}") if generation is not None else None


def _ahead(at: Any) -> bool:
    return isinstance(at, datetime) and (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > datetime.now(timezone.utc)


def queue_or_date(db, user, post, accounts: Sequence, at, *, allowed: bool, session_post_id: Optional[str] = None,
                  after: Optional[datetime] = None, before: Optional[datetime] = None) -> list[dict]:
    """``schedule_queue.schedule_post`` of one of the running generation's new drafts when ``allowed``; else, or with
    nothing queued, the draft dated at the time (a queue: the one it would take), its result's
    ``params.not_scheduled`` saying why. A post scheduled, published or archived elsewhere meanwhile keeps
    its own time and status, and the result says that alone."""
    from app.agents.graph.pipeline.schedule_queue import queue_time, schedule_post
    from app.agents.graph.pipeline.schedule_undo import QUEUED_CODES
    from app.services.publish.queue import NEXT_SLOT
    from app.services.studio_actions import ActionResult
    from app.services.studio_post_ops import move_draft

    post_id = post.id
    results: list[dict] = []
    if allowed:
        results = schedule_post(db, user, post, accounts, at, session_post_id=session_post_id, after=after, before=before)
        if any(r.get("ok") and r.get("code") in QUEUED_CODES for r in results) or any(
                r.get("code") == "already_scheduled" for r in results):
            return results
    why = next((str(r.get("code")) for r in results), SCHEDULE_NOT_ALLOWED)
    if at == NEXT_SLOT:
        at = queue_time(db, user, post, accounts, after=after, before=before)[0]
        if at == NEXT_SLOT:
            at = None  # each account's own slot: no one date to put
    dated = move_draft(db, user, post_id, at) if _ahead(at) else None
    if lost := _scheduled_elsewhere(db, user, post_id, session_post_id):
        return [lost]
    logger.info("[STUDIO] generation: post %s not scheduled (%s), dated=%s", post.id, why, bool(dated and dated.ok))
    if dated is None or not dated.ok:
        return [{**r, "params": {**(r.get("params") or {}), "not_scheduled": why}} for r in results] or [ActionResult(
            op="schedule", ok=False, code=SCHEDULE_NOT_ALLOWED, post_id=str(post.id), session_post_id=session_post_id,
            connection_ids=[str(c) for c in accounts], params={"not_scheduled": why}).as_dict()]
    reasons = [r for r in results if r.get("code") != SCHEDULE_NOT_ALLOWED]
    return [*reasons, ActionResult(
        op="schedule", ok=True, code="draft_saved", post_id=str(post.id), session_post_id=session_post_id,
        connection_ids=[str(c) for c in accounts], at=at.isoformat(), params={"placed": True, "slot": False, "not_scheduled": why},
    ).as_dict()]


def _scheduled_elsewhere(db, user, post_id, session_post_id: Optional[str]) -> Optional[dict]:
    """The result of a post that is no draft any more (nothing was dated); None for a draft."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.coded_http_error import POST_STATUS_CHANGED
    from app.services.studio_actions import ActionResult, _iso, _owned_post

    post = _owned_post(db, user, post_id)
    if post is not None:
        db.refresh(post)
        if post.status == "draft":
            return None
    queued = db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post_id, ScheduledPost.user_id == user.id, ScheduledPost.status.in_(("pending", "reminded")),
    ).order_by(ScheduledPost.scheduled_at).all()
    return ActionResult(
        op="schedule", ok=False, code="already_scheduled" if queued else POST_STATUS_CHANGED, post_id=str(post_id),
        session_post_id=session_post_id, scheduled_post_ids=[str(r.id) for r in queued],
        connection_ids=[str(r.social_connection_id) for r in queued], at=_iso(queued[0].scheduled_at) if queued else None,
    ).as_dict()


__all__ = ["SCHEDULE_NOT_ALLOWED", "delivery_key", "principal", "queue_or_date"]
