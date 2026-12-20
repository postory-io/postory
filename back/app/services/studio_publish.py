"""Publish now from a Studio chat ("Publish now").

The one Studio action that asks first. Two halves, two turns:

* :func:`offer` — a turn that asks to publish (the planner's ``publish_now`` op, or
  the post card's "Publish now…"): one ``publish_ops.preflight_body`` per account,
  each minting its own spend token bound to post + account + content, with the
  Studio principal (``in_app``: the user's click in Postory is the approval, so
  no approval page and no AI-app gates). An account refused (content,
  reconnect) is its own refusal; the rest become ONE offer kept in the chat's
  state (``PUBLISH_OFFER_KEY``) and shown as one confirmation card — preview
  (each account's own version, labelled, when they differ), price, Publish now. The pace never refuses here: an account posted to too
  recently is a ``pace_warnings`` entry on the card, which also offers
  "Schedule at" its ``next_allowed_at`` (the latest one) as the gentler choice —
  the composer's rule for the user's own click (``pace_ops.pace_for``). Nothing
  is dispatched. An account the post is already queued on (``pending`` or
  ``reminded``) gets the same preview, price and pace with no token: its click
  publishes THAT delivery now (the AI apps' preflight refuses it
  as a second delivery);
* :func:`confirm` — the card's click (``intent="publish_now"`` + ``offer_id``),
  never a typed "yes": the offer must be the previous reply's own and unexpired;
  every account's preflight is re-run and its content digest compared (a post
  edited since the preview is refused whole, nothing spent); then each account's
  token is spent and its publish dispatched through
  ``publish_ops.dispatch_confirmed`` — the AI apps' own checks (the account
  lock, in-flight and already-delivered guards, the PUBLISH bucket; the pace
  only warns an in-app caller). A queued account's delivery is claimed and sent
  by the Calendar's own Publish now (``publish/publish_now.publish_now``).

Tokens never leave the server: the card carries only the offer's id.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User
from app.services.studio_actions import ActionResult, StudioPrincipal, _error_body, _owned_post, _refusal, account_refusal, credit_params

logger = logging.getLogger(__name__)

OP = "publish_now"
#: The idempotency namespace of a Studio publish: one key per (offer, account),
#: so a replayed click answers with the delivery it already made.
_KEY_NAMESPACE = uuid.UUID("6f1d2c3e-7a4b-4c59-9e1f-5b2a8d0c4e71")


def _principal(user: User) -> StudioPrincipal:
    return StudioPrincipal(user_id=user.id, in_app=True)


def _refusals():
    from app.mcp.bulk_drafts_ops import _refusals as refusals

    return refusals()


def _preview_text(body: Mapping[str, Any]) -> str:
    parts = (body.get("preview") or {}).get("parts") or []
    return "\n\n".join(str(part.get("text") or "") for part in parts if isinstance(part, dict))


#: The most one account's version carries on the card.
_PREVIEW_CHARS = 2000


def _account_label(target: Any) -> str:
    """"Bluesky @handle": the network's own name and the account — proper nouns, no copy."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(getattr(target, "platform", "") or "")
    name = provider.label if provider else str(getattr(target, "platform", "") or "").capitalize()
    handle = getattr(target, "platform_username", None)
    return f"{name} @{handle}" if handle else name


def _version_parts(body: Mapping[str, Any]) -> list[dict]:
    """One account's version as the card shows it: every part in delivery order, its
    kind (finisher, comment) and media (``mcp/publish_preview._preview``)."""
    out = []
    for part in (body.get("preview") or {}).get("parts") or []:
        if not isinstance(part, dict):
            continue
        out.append({
            "text": str(part.get("text") or ""),
            "kind": part.get("kind"),
            "media": [
                {"id": str(a.get("id")), "url": a.get("url"), "mime_type": a.get("mime_type"),
                 **{k: a[k] for k in ("width", "height") if a.get(k)}}
                for a in part.get("attachments") or [] if isinstance(a, dict) and a.get("id")
            ],
        })
    return out


def _combined_preview(versions: list[tuple[str, str, str, list[dict]]]) -> tuple[str, list[dict]]:
    """``(preview, previews)``: the one text every account gets and no ``previews``,
    or — when the accounts get different versions — each version once, under the
    accounts it goes to, as text and as ``previews`` (its full parts and media) the
    card renders block by block (the card showed the first account's text
    for every account)."""
    groups: dict[str, dict] = {}
    for label, cid, text, parts in versions:
        key = repr([(p["text"], p["kind"], [m["id"] for m in p["media"]]) for p in parts])
        group = groups.setdefault(key, {"labels": [], "connection_ids": [], "text": text, "parts": parts})
        group["labels"].append(label)
        group["connection_ids"].append(cid)
    if len(groups) <= 1:
        return next(iter(groups.values()), {"text": ""})["text"][:_PREVIEW_CHARS], []
    text = "\n\n".join(f"{', '.join(g['labels'])}:\n{g['text'][:_PREVIEW_CHARS]}" for g in groups.values())
    previews = [
        {"connection_ids": g["connection_ids"], "label": ", ".join(g["labels"]), "parts": g["parts"]}
        for g in groups.values()
    ]
    return text, previews


def offer(
    db: Session,
    user: User,
    post: Post,
    connection_ids: Sequence,
    *,
    session_post_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> tuple[list[ActionResult], Optional[dict]]:
    """``(results, offer)``: the offer of publishing ``post`` now to each account
    that passes its preflight, or None when none does (module docstring)."""
    from app.mcp import confirm_store, publish_ops
    from app.mcp.publish_preview import _credits
    from app.services.publish.claims import unconfirmed_accounts

    base = {"post_id": str(post.id), "session_post_id": session_post_id}
    ids = list(dict.fromkeys(str(c) for c in connection_ids if c))
    if not ids:
        return [ActionResult(op=OP, ok=False, code="no_account", **base)], None
    principal = _principal(user)
    results: list[ActionResult] = []
    targets: list[dict] = []
    warnings: list[dict] = []
    versions: list[tuple[str, str, str, list[dict]]] = []
    # It may already be there: no card offers it again (``outcome_unconfirmed``).
    unsure = unconfirmed_accounts(db, [post.id], ids)
    if unsure:
        results.append(ActionResult(op=OP, ok=False, code="outcome_unconfirmed", connection_ids=unsure, **base))
    for cid in (c for c in ids if c not in unsure):
        try:
            _post, target = publish_ops.post_and_target(db, principal, user, post.id, UUID(cid))
            queued = _queued(db, user, post, target)
            body = (_queued_body(db, principal, user, post, target) if queued is not None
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
        record = (confirm_store.peek(token) or {}) if token else {}
        cost = body.get("cost") or {}
        credits = _credits(cost.get("credits_per_delivery"))
        targets.append({
            "connection_id": str(target.id),
            "token": token or "",
            "content_digest": record.get("fingerprint") or body.get("fingerprint") or "",
            "credits": credits if isinstance(credits, (int, float)) and not isinstance(credits, bool) else 0,
            # What it takes of the plan's X posts, so the accounts are counted together.
            **{key: cost[key] for key in ("x_parts", "x_overage") if cost.get(key)},
            # Queued here already: the click publishes that delivery now, never a second copy.
            **({"scheduled_post_id": str(queued.id)} if queued is not None else {}),
        })
        if body.get("pace_warning"):
            warnings.append(body["pace_warning"])
        versions.append((_account_label(target), str(target.id), _preview_text(body), _version_parts(body)))
    if not targets:
        return results, None
    if short := _short_of_credits(db, user, [t["connection_id"] for t in targets], base, prices=[_price_of(t) for t in targets]):
        return [*results, short], None
    now = now or datetime.now(timezone.utc)
    preview, previews = _combined_preview(versions)
    made = {
        "offer_id": str(uuid.uuid4()),
        "post_id": str(post.id),
        "session_post_id": session_post_id,
        "target_ids": [t["connection_id"] for t in targets],
        "targets": targets,
        # The digest of what the card previews, every account's content together.
        "content_digest": "|".join(t["content_digest"] for t in targets),
        "credits": round(sum(t["credits"] for t in targets), 2),
        "preview": preview,
        "previews": previews,
        "expires_at": (now + timedelta(seconds=confirm_store.CONFIRM_TTL_SECONDS)).isoformat(),
        "pace_warnings": warnings,
        # "Schedule at" on the card: when every warned account is paced again.
        "next_allowed_at": _latest(w.get("next_allowed_at") for w in warnings),
    }
    results.insert(0, ActionResult(
        op=OP, ok=True, code="publish_offered", connection_ids=made["target_ids"],
        params={"offer_id": made["offer_id"], "credits": made["credits"], "pace_warnings": warnings}, **base,
    ))
    return results, made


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


def _queued_body(db: Session, principal: StudioPrincipal, user: User, post: Post, target: Any) -> dict:
    """``publish_ops.preflight_body``'s preview, price and pace for a post already queued on ``target``:
    no conflict guard (the click publishes that queued delivery, never a second one) and no token — the
    click runs the Calendar's own Publish now (``publish/publish_now``), which re-runs every gate."""
    from app.mcp import pace_ops
    from app.mcp.common import publish_platforms
    from app.mcp.errors import public_issues
    from app.mcp.publish_preview import _display_cost, _preview, public_cost
    from app.services.publish.preflight import preflight

    pf = preflight(db, user, post, target, scheduled_at=None, allowed_platforms=publish_platforms())
    verdict, pace_warning = pace_ops.pace_for(
        principal, db, target, datetime.now(timezone.utc),
        post=post, texts=pace_ops.pf_texts(pf), exclude_post_id=post.id,
    )
    cost = {**_display_cost(pf.cost), **pace_ops.cost_fields(verdict)}
    body = {
        "ok": pf.ok,
        "issues": public_issues(pf.issues),
        "preview": _preview(db, post, target, pf),
        "cost": {k: v for k, v in public_cost(cost).items() if k != "next_allowed_at"},
        "fingerprint": pf.fingerprint,
    }
    if pace_warning:
        body["pace_warning"] = pace_warning
    return body


def card(made: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """The offer as its reply's card (``schemas.session.ActionCard``): no tokens."""
    if not isinstance(made, Mapping) or not made.get("offer_id"):
        return None
    # The queued deliveries its click publishes: the post is scheduled already, and that alone
    # never settles the card (``sessions/board_view._placed_since``).
    queued = [str(t["scheduled_post_id"]) for t in made.get("targets") or []
              if isinstance(t, Mapping) and t.get("scheduled_post_id")]
    return {
        **({"scheduled_post_ids": queued} if queued else {}),
        "kind": "publish_offer",
        "offer_id": made["offer_id"],
        "post_id": made.get("post_id"),
        "session_post_id": made.get("session_post_id"),
        "connection_ids": list(made.get("target_ids") or []),
        "preview": made.get("preview") or "",
        "previews": list(made.get("previews") or []),
        "credits": made.get("credits") or 0,
        "expires_at": made.get("expires_at"),
        "pace_warnings": list(made.get("pace_warnings") or []),
        "next_allowed_at": made.get("next_allowed_at"),
    }


def _latest(values) -> Optional[str]:
    """The latest of some ISO times (None when there are none)."""
    times = []
    for value in values:
        try:
            times.append((datetime.fromisoformat(str(value)), str(value)))
        except ValueError:
            continue
    return max(times)[1] if times else None


def _expired(made: Mapping[str, Any], now: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(made.get("expires_at"))) <= now
    except ValueError:
        return True


def confirm(
    db: Session,
    user: User,
    made: Optional[Mapping[str, Any]],
    offer_id: Optional[str],
    *,
    now: Optional[datetime] = None,
) -> list[ActionResult]:
    """The Publish now click on the offer ``made`` (the previous reply's): re-check
    and dispatch, one delivery per account (module docstring)."""
    from app.mcp import publish_ops
    from app.services.networks.registry import publish_platforms
    from app.services.publish.preflight import preflight

    if not isinstance(made, Mapping) or not offer_id or made.get("offer_id") != offer_id:
        # A later turn spent it (only the newest reply's card is live), or it was never offered.
        return [ActionResult(op=OP, ok=False, code="publish_offer_spent", params={"offer_id": offer_id})]
    base = {"post_id": str(made.get("post_id")), "session_post_id": made.get("session_post_id")}
    now = now or datetime.now(timezone.utc)
    if _expired(made, now):
        return [ActionResult(op=OP, ok=False, code="publish_offer_expired", params={"offer_id": offer_id}, **base)]
    post = _owned_post(db, user, made.get("post_id"))
    if post is None:
        return [ActionResult(op=OP, ok=False, code="not_found", **base)]
    principal = _principal(user)
    ids = [str(t.get("connection_id")) for t in made.get("targets") or []]

    # Every account first: still the post the card previewed, still publishable.
    checked = []
    for entry in made.get("targets") or []:
        cid = str(entry.get("connection_id"))
        try:
            _post, target = publish_ops.post_and_target(db, principal, user, post.id, UUID(cid))
            pf = preflight(db, user, post, target, scheduled_at=None, allowed_platforms=publish_platforms(user))
        except _refusals() as exc:
            db.rollback()
            refused = account_refusal(db, user, OP, _error_body(exc), cid, **base)
            refused.params["offer_id"] = offer_id  # the click's: nothing went out (``refusal_line``)
            return [refused]
        if not pf.ok:
            params = credit_params([issue.to_dict() for issue in pf.issues])
            if params:  # every account of the offer is what the click asked to pay for
                params["credits"]["needed"] = sum(t["credits"] for t in made.get("targets") or [])
            return [ActionResult(op=OP, ok=False, code="preflight_failed", connection_ids=ids if params else [cid],
                                 issues=[issue.code for issue in pf.issues], params=params, **base)]
        if pf.fingerprint != entry.get("content_digest"):
            return [ActionResult(op=OP, ok=False, code="draft_changed", connection_ids=ids, **base)]
        checked.append((cid, entry, target))

    if short := _short_of_credits(db, user, ids, base, prices=[_price_of(entry) for _cid, entry, _target in checked]):
        return [short]
    results: list[ActionResult] = []
    tasks: list[tuple[str, str]] = []
    queued: list[tuple[str, str]] = []
    for cid, entry, target in checked:
        if entry.get("scheduled_post_id"):
            try:
                queued.append((cid, _publish_queued(db, user, str(entry["scheduled_post_id"]))))
            except _refusals() as exc:
                db.rollback()
                results.append(_refusal(OP, _error_body(exc), connection_ids=[cid], **base))
            except Exception:  # noqa: BLE001 — one account's failure never loses the others'
                db.rollback()
                logger.exception("[STUDIO:publish] publish now of the queued delivery to %s failed", cid)
                results.append(ActionResult(op=OP, ok=False, code="failed", connection_ids=[cid], **base))
            continue
        key = uuid.uuid5(_KEY_NAMESPACE, f"{offer_id}:{cid}")
        try:
            body = publish_ops.dispatch_confirmed(
                db, principal, user, post, target, token=str(entry.get("token") or ""), idempotency_key=key,
            )
        except _refusals() as exc:
            db.rollback()
            results.append(_refusal(OP, _error_body(exc), connection_ids=[cid], **base))
            continue
        except Exception:  # noqa: BLE001 — one account's failure never loses the others'
            db.rollback()
            logger.exception("[STUDIO:publish] dispatch to %s failed", cid)
            results.append(ActionResult(op=OP, ok=False, code="failed", connection_ids=[cid], **base))
            continue
        tasks.append((cid, str(body["task_id"])))
    if tasks or queued:
        from app.models.publish_task import PublishTask

        rows = db.query(PublishTask).filter(PublishTask.id.in_([UUID(task) for _, task in tasks])).all() \
            if tasks else []
        results.insert(0, ActionResult(
            op=OP, ok=True, code="publishing", connection_ids=[cid for cid, _ in tasks + queued],
            # The queued deliveries published now: the status line follows these rows (no publish task).
            scheduled_post_ids=[sp for _, sp in queued],
            params={
                "publish_task_ids": [task for _, task in tasks],
                # What GET /api/publish-tasks/status polls (the deliveries' Celery ids).
                "task_ids": [row.celery_task_id for row in rows if row.celery_task_id],
                "offer_id": offer_id,
            },
            **base,
        ))
    return results


def _publish_queued(db: Session, user: User, scheduled_post_id: str) -> str:
    """The queued delivery published now by the Calendar's own Publish now (``publish/publish_now``: it
    claims the row and re-runs every gate); a replayed click — the row going or gone out — answers with
    it again. Raises the refusal (an HTTPException) when it can no longer be published."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish.publish_now import publish_now

    row = db.query(ScheduledPost).filter(
        ScheduledPost.id == UUID(scheduled_post_id), ScheduledPost.user_id == user.id).first()
    if row is not None and row.status in ("publishing", "published"):
        return scheduled_post_id
    publish_now(UUID(scheduled_post_id), user, db)
    return scheduled_post_id


__all__ = ["card", "confirm", "offer"]
