"""Publish now from a Studio chat: at once, on the user's word.

:func:`publish` runs for the chat's ``publish`` action (the user's words plainly ask for it) and for the post
card's Publish now (its dialog named the accounts and the user confirmed): no confirmation card follows. Per
account, one ``publish_ops.preflight_body`` with the Studio principal (``in_app``: no approval page, no AI-app
gates, the pace never refuses), its spend token bound to post + account + content, then the dispatch through
``publish_ops.dispatch_confirmed`` — the AI apps' own checks (the account lock, in-flight and already-delivered
guards, the PUBLISH bucket). An account refused (content, reconnect, TikTok's own consent) is its own refusal and
the others go out; a balance that covers only some of them publishes none. An account the post is already queued
on (``pending`` or ``reminded``) publishes THAT delivery by the Calendar's own Publish now
(``publish/publish_now.publish_now``), never a second copy.

An AI app over MCP still asks first: its own preflight and token (``mcp/publish_ops``).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Mapping, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User
from app.services.studio_actions import ActionResult, StudioPrincipal, _error_body, _refusal, account_refusal

logger = logging.getLogger(__name__)

OP = "publish_now"


def _principal(user: User) -> StudioPrincipal:
    return StudioPrincipal(user_id=user.id, in_app=True)


def _refusals():
    from app.mcp.bulk_drafts_ops import _refusals as refusals

    return refusals()


def _account_label(target: Any) -> str:
    """"Bluesky @handle": the network's own name and the account — proper nouns, no copy."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(getattr(target, "platform", "") or "")
    name = provider.label if provider else str(getattr(target, "platform", "") or "").capitalize()
    handle = getattr(target, "platform_username", None)
    return f"{name} @{handle}" if handle else name


def publish(
    db: Session, user: User, post: Post, connection_ids: Sequence, *, session_post_id: Optional[str] = None,
) -> list[ActionResult]:
    """Publish ``post`` now to each of ``connection_ids`` (module docstring): one ``publishing`` result for the
    accounts it is going out to, then each refused account's own."""
    from app.mcp import publish_ops
    from app.mcp.publish_preview import _credits
    from app.services.publish.claims import unconfirmed_accounts

    base = {"post_id": str(post.id), "session_post_id": session_post_id}
    ids = list(dict.fromkeys(str(c) for c in connection_ids if c))
    if not ids:
        return [ActionResult(op=OP, ok=False, code="no_account", **base)]
    principal = _principal(user)
    results: list[ActionResult] = []
    targets: list[dict] = []
    # It may already be there: never sent again from here (``outcome_unconfirmed``).
    unsure = unconfirmed_accounts(db, [post.id], ids)
    if unsure:
        results.append(ActionResult(op=OP, ok=False, code="outcome_unconfirmed", connection_ids=unsure, **base))
    for cid in (c for c in ids if c not in unsure):
        try:
            _post, target = publish_ops.post_and_target(db, principal, user, post.id, UUID(cid))
            queued = _queued(db, user, post, target)
            body = (_queued_body(db, user, post, target) if queued is not None
                    else publish_ops.preflight_body(db, principal, user, post, target))
        except _refusals() as exc:
            db.rollback()
            results.append(account_refusal(db, user, OP, _error_body(exc), cid, **base))
            continue
        token = body.get("confirmation_token")
        if not body.get("ok") or not (token or queued is not None):
            results.append(_refusal(OP, {"code": "preflight_failed", "issues": body.get("issues") or []},
                                    connection_ids=[cid], **base))
            continue
        cost = body.get("cost") or {}
        credits = _credits(cost.get("credits_per_delivery"))
        targets.append({
            "connection_id": cid, "target": target, "token": token or "",
            "credits": credits if isinstance(credits, (int, float)) and not isinstance(credits, bool) else 0,
            # What it takes of the plan's X posts, so the accounts are counted together.
            **{key: cost[key] for key in ("x_parts", "x_overage") if cost.get(key)},
            "scheduled_post_id": str(queued.id) if queued is not None else None,
        })
    if not targets:
        return results
    if short := _short_of_credits(db, user, [t["connection_id"] for t in targets], base,
                                  prices=[_price_of(t) for t in targets]):
        return [*results, short]
    return [*_dispatch(db, user, post, targets, base), *results]


def _dispatch(db: Session, user: User, post: Post, targets: Sequence[Mapping[str, Any]],
              base: Mapping[str, Any]) -> list[ActionResult]:
    """Each checked account's delivery sent; one account's failure never loses the others'."""
    from app.mcp import publish_ops

    principal = _principal(user)
    refused: list[ActionResult] = []
    tasks: list[tuple[str, str]] = []
    queued: list[tuple[str, str]] = []
    for entry in targets:
        cid = entry["connection_id"]
        try:
            if entry["scheduled_post_id"]:
                queued.append((cid, _publish_queued(db, user, entry["scheduled_post_id"])))
                continue
            body = publish_ops.dispatch_confirmed(
                db, principal, user, post, entry["target"], token=entry["token"], idempotency_key=uuid.uuid4(),
            )
            tasks.append((cid, str(body["task_id"])))
        except _refusals() as exc:
            db.rollback()
            refused.append(_refusal(OP, _error_body(exc), connection_ids=[cid], **base))
        except Exception:  # noqa: BLE001
            db.rollback()
            logger.exception("[STUDIO:publish] dispatch to %s failed", cid)
            refused.append(ActionResult(op=OP, ok=False, code="failed", connection_ids=[cid], **base))
    if not (tasks or queued):
        return refused
    from app.models.publish_task import PublishTask

    rows = db.query(PublishTask).filter(PublishTask.id.in_([UUID(task) for _, task in tasks])).all() if tasks else []
    return [ActionResult(
        op=OP, ok=True, code="publishing", connection_ids=[cid for cid, _ in tasks + queued],
        # The queued deliveries published now: the status line follows these rows (no publish task).
        scheduled_post_ids=[sp for _, sp in queued],
        params={
            "publish_task_ids": [task for _, task in tasks],
            # What GET /api/publish-tasks/status polls (the deliveries' Celery ids).
            "task_ids": [row.celery_task_id for row in rows if row.celery_task_id],
        },
        **base,
    ), *refused]


def _price_of(target: Mapping[str, Any]) -> dict:
    return {"credits_per_delivery": target["credits"], "x_parts": target.get("x_parts"), "x_overage": target.get("x_overage")}


def _short_of_credits(db: Session, user: User, ids: list[str], base: Mapping[str, Any], *, prices=None) -> Optional[ActionResult]:
    """The refusal of publishing to all of ``ids`` when the balance covers only some: the preflight prices one."""
    from app.services.plan_limits import LimitExceeded
    from app.services.publish_credits import require_publish_credits

    try:
        require_publish_credits(db, user, count=len(ids), prices=prices)
    except LimitExceeded as exc:
        return _refusal(OP, _error_body(exc), connection_ids=ids, **base)
    return None


def _queued(db: Session, user: User, post: Post, target: Any):
    """The delivery of ``post`` queued on ``target`` (``pending`` or ``reminded``) the click publishes now,
    or None. One going out already is ``already_publishing`` (raised), never a dead-end conflict."""
    from app.mcp.errors import McpFailure
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish.schedule import ACTIVE_DELIVERY_STATUSES

    row = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id == post.id,
                ScheduledPost.social_connection_id == target.id,
                ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES))
        .order_by(ScheduledPost.scheduled_at.asc())
        .first()
    )
    if row is not None and row.status == "publishing":
        raise McpFailure("This post is already publishing to that account.", code="already_publishing")
    return row


def _queued_body(db: Session, user: User, post: Post, target: Any) -> dict:
    """``publish_ops.preflight_body``'s verdict and price for a post already queued on ``target``: no conflict
    guard (that queued delivery is published, never a second one) and no token — the Calendar's own Publish now
    (``publish/publish_now``) re-runs every gate."""
    from app.mcp.common import publish_platforms
    from app.mcp.errors import public_issues
    from app.mcp.publish_preview import _display_cost, public_cost
    from app.services.publish.preflight import preflight

    pf = preflight(db, user, post, target, scheduled_at=None, allowed_platforms=publish_platforms())
    return {"ok": pf.ok, "issues": public_issues(pf.issues), "cost": public_cost(_display_cost(pf.cost))}


def _publish_queued(db: Session, user: User, scheduled_post_id: str) -> str:
    """The queued delivery published now by the Calendar's own Publish now (``publish/publish_now``: it
    claims the row and re-runs every gate); a row going or gone out meanwhile answers with it. Raises the
    refusal (an HTTPException) when it can no longer be published."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish.publish_now import publish_now

    row = db.query(ScheduledPost).filter(
        ScheduledPost.id == UUID(scheduled_post_id), ScheduledPost.user_id == user.id).first()
    if row is not None and row.status in ("publishing", "published"):
        return scheduled_post_id
    publish_now(UUID(scheduled_post_id), user, db)
    return scheduled_post_id


__all__ = ["publish"]
