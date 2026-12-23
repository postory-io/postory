"""``answer_replies`` call 2: spend the token and allocate the approved account queue.

The design — offsets not times, the per-item lock, why a retry is answered from
the database — is ``reply_publish_ops``'s docstring. Call 1 is
``reply_plan_ops.py``.

Allocate in item order. Every insert re-takes the account lock and searches
its current gaps, so another batch or a delayed delivery cannot reset this
batch to now. Item 0 dispatches directly only when its slot is free now;
otherwise it is scheduled too. Partial commits replay from either table.

Postory's own chat (``caller.in_app``, ``services/studio_replies``)
spends only a token its own plan minted for it (``in_app`` on the
record), behind ``gates.require_in_app_publisher``; an AI app never spends such
a token and the chat never spends an AI app's. A replay reads only rows this
same kind of caller wrote (``_ours``): the Studio has no grant, like an API key,
so the grant alone cannot tell their rows apart.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional
from uuid import UUID

from app.mcp import confirm_store, pace_ops, publish_guards, reply_target_ops, reply_queue_ops
from app.mcp.bulk_drafts_ops import _refusals
from app.mcp.confirm_store import spend_token
from app.mcp.common import iso, resolve_write_target
from app.mcp.accounts import RECEIVED_PLATFORMS
from app.mcp.errors import McpFailure, RateLimited, error_body
from app.mcp.gates import publisher_for
from app.mcp.publish_ops import post_and_target, reconfirm
from app.mcp.ratelimit import RateClass, take
from app.mcp.reply_publish_ops import (
    MAX_ITEMS, SPACING_NOTE, TOOL_NAME, derived_key, now, session,
)
from app.services.post_length import post_length

_BROWSER_REQUIRED = (
    "This account now requires approval in Postory for every reply, so a chat "
    "confirmation no longer counts. Call answer_replies again without a "
    "confirmation_token and give the user its approval_url."
)

_IN_PROGRESS = "A delivery of this reply is already in progress."

#: A token minted for Postory's own chat handed to an AI app, or the other way
#: round. Refused, and refused before anything is burnt.
_OTHER_SURFACE = (
    "That token was issued for a different batch. Call answer_replies for the "
    "replies to send."
)


def _ours(row, caller) -> bool:
    """A delivery row this caller's own batch wrote: its grant AND its surface.

    ``mcp_grant_id`` alone is None for Postory's chat and for an API key alike,
    so ``created_via`` (``chat`` / ``api`` / ``mcp``) keeps a Studio replay off
    another grant-less caller's rows and the other way round.
    """
    return row.mcp_grant_id == caller.grant_id and row.created_via == caller.created_via


def _require_surface(record: Optional[dict], caller) -> None:
    """Refuse a token minted for the other surface (Studio vs AI app)."""
    if record is not None and bool(record.get("in_app")) != bool(getattr(caller, "in_app", False)):
        raise McpFailure(_OTHER_SURFACE, code="confirmation_mismatch", message_id="batch_token_mismatch")

# `publish_ops.reconfirm`'s own draft_changed text sends the model to
# preflight_publish, which is the single-post path: for a batch reply it is
# refused by the reply slot this very batch just took.
_DRAFT_CHANGED = (
    "This reply's text changed after this preview (a newer answer_replies "
    "preview rewrites the same draft), so it was not sent and not charged. "
    "Call answer_replies again with the replies still to send, show that "
    "preview, and confirm with its confirmation_token after the user's yes. "
    "Do not use preflight_publish or publish_draft for replies."
)
#: An API key is the consent: nothing is waited for.
_DRAFT_CHANGED_KEY = _DRAFT_CHANGED.replace(
    "show that preview, and confirm with its confirmation_token after the user's yes. ",
    "and confirm with its confirmation_token. ",
)


def _reconfirm(db, caller, user, post, target, entry: dict):
    """``reconfirm`` with the batch remedy for a changed reply; code kept."""
    try:
        return reconfirm(db, user, post, target, entry)
    except McpFailure as exc:
        if exc.code != "draft_changed":
            raise
        text = _DRAFT_CHANGED_KEY if confirm_store.by_api_key(caller) else _DRAFT_CHANGED
        raise McpFailure(text, code="draft_changed", message_id="reply_draft_changed") from exc


def _changed_note(results: list, rest: bool = False) -> Optional[str]:
    """One body-level line when items failed as draft_changed (``rest``: in
    ``/api/v1`` words; it is appended to the batch's own note)."""
    changed = sum(
        1 for line in results
        if not line.get("ok") and (line.get("error") or {}).get("code") == "draft_changed"
    )
    if not changed:
        return None
    replies = "reply was" if changed == 1 else "replies were"
    return (
        f"{changed} {replies} not sent because the text changed after this preview; "
        + ("one new POST /api/v1/replies preview (no confirmation_token) of the replies still to send covers them."
           if rest else "one new answer_replies preview of the replies still to send covers them.")
    )


def _replay(db, caller, user, token: str) -> Optional[dict]:
    """The answer a retried call 2 gets, rebuilt from the rows that exist.

    Probed for a consumed or expired token, never a fresh approval. Both tables are read for every slot,
    because any item, including item 0, can be queued; a crash mid-batch
    returns only the subset whose commits actually landed.
    """
    from app.models.post import Post
    from app.services.publish.error_summary import public_delivery_error
    from app.services.publish import (
        schedule_for_idempotency_key, task_for_idempotency_key,
    )

    results: list = []
    deliveries: dict[str, object] = {}
    for index in range(MAX_ITEMS):
        key = derived_key(token, index)
        row = task_for_idempotency_key(db, user.id, key)
        if row is not None and _ours(row, caller):
            post_id = str(row.post_id)
            deliveries[post_id] = row
            results.append({
                "index": index, "ok": row.status != "failed", "kind": "sent",
                "post_id": post_id, "task_id": str(row.id),
                "status": row.status, "permalink": row.platform_post_url,
                # A retried reply that went out keeps the publisher's old
                # last_error: only a failed one carries it.
                "last_error": (public_delivery_error(
                                   row.failure_code, row.last_error, row.status, row.media_reason)
                               if row.status == "failed" else None),
            })
            continue
        queued = schedule_for_idempotency_key(db, user.id, key)
        if queued is not None and _ours(queued, caller):
            post_id = str(queued.post_id)
            deliveries[post_id] = queued
            results.append({
                "index": index, "ok": queued.status not in ("failed", "cancelled", "skipped"),
                "kind": "queued", "post_id": post_id,
                "scheduled_post_id": str(queued.id),
                "status": queued.status,
                "scheduled_at": iso(queued.scheduled_at),
                "permalink": queued.platform_post_url,
                "last_error": (public_delivery_error(
                                   queued.failure_code, queued.last_error, queued.status,
                                   queued.media_reason)
                               if queued.status in ("failed", "cancelled", "skipped")
                               else None),
            })
    if not results:
        return None
    # Revalidate the immutable delivery accounts, not the caller's current
    # default or a mutable draft's account. This is a read-only replay.
    platforms = {}
    for connection_id in {row.social_connection_id for row in deliveries.values()}:
        if connection_id is None:
            raise McpFailure("The reply account is no longer connected.", code="account_gone")
        platforms[connection_id] = resolve_write_target(
            db, caller, connection_id, platforms=RECEIVED_PLATFORMS
        ).platform
    posts = {
        str(post.id): post for post in db.query(Post).filter(
            Post.user_id == user.id,
            Post.id.in_([UUID(line["post_id"]) for line in results]),
        ).all()
    }
    from app.services.publish.reply_target import read_target

    for line in results:
        post = posts.get(line["post_id"])
        line["reply_to"] = post.reply_to_platform_post_id if post else None
        delivery = deliveries[line["post_id"]]
        snapshot = delivery.resolved_parts
        # Counted as the platform counts it, as the preview was (`_preview`).
        platform = platforms[delivery.social_connection_id]
        parts = [
            {"text": part["text"], "chars": post_length(platform, part["text"])}
            for part in snapshot if isinstance(part, dict) and isinstance(part.get("text"), str)
        ] if isinstance(snapshot, list) else []
        if post is not None and parts:
            line["preview"] = {"reply_to": read_target(post), "parts": parts}
    results.sort(key=lambda line: line["index"])
    from app.mcp.reply_publish_ops import spacing
    body = _body(results, replayed=True, gap=int(spacing().total_seconds()))
    for line in results:
        if line["kind"] == "sent" and line["status"] in ("pending", "publishing"):
            row = deliveries[line["post_id"]]
            body["_pending"] = {
                "task_id": line["task_id"], "status": line["status"],
                "post_id": line["post_id"],
                "connection_id": str(row.social_connection_id) if row.social_connection_id else None,
            }
            break
    return body


def _body(results: list, *, replayed: bool = False, approval_mode=None,
          credits: Optional[float] = None, gap: Optional[int] = None) -> dict:
    def _count(kind: str) -> int:
        return sum(
            1 for line in results if line.get("ok") and line.get("kind") == kind
        )

    body = {
        "results": results,
        "sent": _count("sent"),
        "queued": _count("queued"),
        "failed": sum(1 for line in results if not line.get("ok")),
        "note": SPACING_NOTE,
    }
    if gap is not None:
        body["spacing_seconds"] = gap
    if replayed:
        body["replayed"] = True
    if approval_mode:
        body["approval_mode"] = approval_mode
    if credits:
        body["credits"] = credits
    return body


def _result_preview(preview: object) -> dict:
    """Only the target and exact approved copy from a minted reply preview."""
    if not isinstance(preview, dict):
        return {}
    parts = preview.get("parts")
    return {
        "reply_to": preview.get("reply_to"),
        "parts": [
            {"text": part.get("text"), "chars": part.get("chars")}
            for part in parts if isinstance(part, dict)
        ] if isinstance(parts, list) else [],
    }


def _send_now(db, caller, user, record: dict, entry: dict, *, at, key) -> dict:
    """Item 0: dispatch if idle, otherwise join the account queue."""
    from app.services.publish import (
        AlreadyPublishing, account_pace_lock, active_task_for,
        dispatch_direct_publish,
    )

    post, target = post_and_target(
        db, caller, user, UUID(entry["post_id"]), UUID(entry["connection_id"])
    )
    publish_guards.require_publishable(db, post, target, allow_republish=False)
    pf = _reconfirm(db, caller, user, post, target, entry)
    # Account lock FIRST, then the post's (`services/publish/locks.py`). Both
    # live until the commit `dispatch_direct_publish` makes, so the pace check
    # below is still held when the row lands.
    with account_pace_lock(db, user.id, target.id):
        chosen, _ = reply_queue_ops.slot(
            db, target, at, texts=pace_ops.pf_texts(pf), exclude_post_id=post.id
        )
        if chosen > at:
            return _queue(db, caller, user, record, entry, at=chosen, key=key)
        # Choose the route before taking the delivery lock: the schedule path
        # takes its post row lock first, so falling back later reverses locks.
        # The post's row lock next, as `_queue` does (pace → row → delivery):
        # a chat's Cancel deletes the shared reply draft under this same lock
        # (`studio_replies._delete_drafts`), so the draft is re-read under it —
        # never a delivery row for a post that Cancel deleted meanwhile.
        from app.services.posts.locking import lock_post
        from app.services.publish.locks import take_delivery_lock
        if not lock_post(db, user.id, post.id):
            raise McpFailure("Draft not found.", code="not_found")
        take_delivery_lock(db, user.id, post.id, target.id)
        publish_guards.require_no_partial_delivery(db, post, target)
        # The decisive re-check, under the lock (see `publish_guards`).
        in_flight = active_task_for(db, post.id, target.id)
        if in_flight is not None:
            raise McpFailure(
                _IN_PROGRESS, code="already_publishing", task_id=str(in_flight.id)
            )
        try:
            with reply_target_ops.typed_refusals():
                row = dispatch_direct_publish(
                    db, user, post, target,
                    created_via=caller.created_via,
                    mcp_grant_id=caller.grant_id,
                    idempotency_key=key,
                    # The parts the fingerprint was computed over, not a fresh
                    # resolve: the row must store what the user approved.
                    resolved_parts=pf.resolved_parts,
                    confirmed_settings=pf.confirmed_settings,
                    mcp_grant_token_version=record["grant_token_version"],
                    # Charge only when the insert wins, before its commit.
                    on_created=lambda: take(user.id, RateClass.PUBLISH),
                )
        except AlreadyPublishing as exc:
            raise McpFailure(
                _IN_PROGRESS, code="already_publishing",
                task_id=str(exc.task_id) if exc.task_id else None,
            ) from exc
    return {
        "kind": "sent", "post_id": str(post.id),
        "task_id": str(row.id), "status": row.status, "_slot": at,
    }


def _queue(db, caller, user, record: dict, entry: dict, *, at, key) -> dict:
    """Any queued item: ordinary ``scheduled_posts`` rows, one spacing apart.

    ``check_mcp_horizon`` is deliberately NOT called — it is what would refuse a
    row less than two minutes out, and it has never been part of the schedule
    write itself (``services/publish/schedule.py``, beside ``MCP_MIN_LEAD``).
    """
    from app.services.publish import (
        account_pace_lock, cancel_scheduled_post, live_schedule_for,
        load_post_for_schedule, schedule_entry, schedule_post, take_delivery_lock,
    )

    post, target = post_and_target(
        db, caller, user, UUID(entry["post_id"]), UUID(entry["connection_id"])
    )
    publish_guards.require_schedulable(db, post, target)
    existing = live_schedule_for(db, post.id, target.id)
    if existing is not None:
        return {
            "kind": "queued", "post_id": str(post.id),
            "scheduled_post_id": str(existing.id), "status": existing.status,
            "scheduled_at": iso(existing.scheduled_at), "already_scheduled": True,
            "_slot": existing.scheduled_at,
        }
    pf = _reconfirm(db, caller, user, post, target, entry)
    # Held until `schedule_post`'s one commit after its insert: the `with` marks
    # the region, the transaction is what actually holds the advisory lock.
    with account_pace_lock(db, user.id, target.id):
        at, _ = reply_queue_ops.slot(
            db, target, at, texts=pace_ops.pf_texts(pf), exclude_post_id=post.id
        )
    locked = load_post_for_schedule(db, user, post.id)
    take_delivery_lock(db, user.id, post.id, target.id)
    publish_guards.require_no_partial_delivery(db, locked, target)
    with reply_target_ops.typed_refusals():
        result = schedule_post(
            db, user, locked, [schedule_entry(target.id, at)],
            mode="auto", created_via=caller.created_via, mcp_grant_id=caller.grant_id,
            source=getattr(caller, "schedule_source", "mcp"), confirmed_parts=pf.resolved_parts,
            confirmed_settings=pf.confirmed_settings,
            mcp_grant_token_version=record["grant_token_version"],
            idempotency_key=key,
        )
    if not result.created:
        existing = live_schedule_for(db, post.id, target.id)
        return {
            "kind": "queued", "post_id": str(post.id),
            "scheduled_post_id": str(existing.id) if existing else None,
            "already_scheduled": True,
            "status": existing.status if existing else None,
            "scheduled_at": iso(existing.scheduled_at) if existing else None,
            "_slot": existing.scheduled_at if existing else at,
        }
    row = result.created[0]
    try:
        take(user.id, RateClass.PUBLISH)
    except Exception:
        # The row goes back out if the bucket refuses, as in `schedule_ops`.
        cancel_scheduled_post(db, user, row, return_to_draft=True)
        raise
    return {
        "kind": "queued", "post_id": str(post.id),
        "scheduled_post_id": str(row.id), "status": row.status,
        "scheduled_at": iso(row.scheduled_at), "_slot": row.scheduled_at,
    }


def run_send(caller, params: dict) -> dict:
    """Call 2: spend the token and allocate each approved reply in order.

    ``_pending`` carries item 0's dispatch when there is one — the surface
    awaits its real outcome, outside this session.
    """
    db = session()
    try:
        user = publisher_for(db, caller)
        token = params["confirmation_token"]
        peeked = confirm_store.peek(token)
        # Before the replay and the spend: the other surface's token is neither
        # read back nor burnt (the user may still need it where it belongs).
        _require_surface(peeked, caller)
        # consume keeps a consumed record until TTL: replay must not require
        # Redis expiry first. Neither a pending nor a foreign token can replay.
        expected = {
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "kind": confirm_store.KIND_REPLIES,
            "grant_token_version": user.token_version or 0,
        }
        own = peeked is not None and all(peeked.get(k) == v for k, v in expected.items())
        consumed_here = own and peeked.get("state") == "consumed"
        if peeked is None or consumed_here:
            replayed = _replay(db, caller, user, token)
            if replayed is not None:
                return replayed
        if own and peeked.get("state") == "pending":
            # A reply that changed while its batch waits: the approval page offers no
            # Allow for it any more, so "wait for the user" would wait for nothing.
            for entry in peeked.get("items") or []:
                post, target = post_and_target(
                    db, caller, user, UUID(entry["post_id"]), UUID(entry["connection_id"]))
                _reconfirm(db, caller, user, post, target, entry)
        record = spend_token(
            caller, user, token,
            kind=confirm_store.KIND_REPLIES, preview_tool=TOOL_NAME,
        )
        # Again on the consumed record: the peek above is not atomic with it.
        _require_surface(record, caller)
        # A chat yes does not count once the user requires approval in Postory
        # (`publish_ops.verify_token`, same rule) — for an AI app; the user's
        # own click in Postory is that approval.
        if (user.mcp_require_browser_approval and not record.get("in_app")
                and record.get("approved_via") == confirm_store.APPROVED_VIA_CHAT):
            raise McpFailure(_BROWSER_REQUIRED, code="browser_approval_required", message_id="reply_browser_required")
        entries = list(record.get("items") or [])
        gap = timedelta(seconds=int(record.get("spacing_seconds") or 60))
        # From the moment of APPROVAL, not of the preview: that is the whole
        # reason the payload stores offsets (`reply_publish_ops`).
        consumed_at = now()
        results: list = []
        stopped = None
        pending = None
        order = range(len(entries))
        earliest = consumed_at
        for index in order:
            entry = entries[index]
            line = {
                "index": index, "reply_to": entry.get("reply_to"),
                "preview": _result_preview(entry.get("preview")),
            }
            if stopped is not None:
                results.append({**line, "ok": False, "error": stopped})
                continue
            at = earliest
            key = derived_key(token, index)
            try:
                if index == 0:
                    line.update(
                        _send_now(db, caller, user, record, entry, at=at, key=key)
                    )
                    if line["kind"] == "sent":
                        pending = {
                            "task_id": line["task_id"], "status": line["status"],
                            "post_id": line["post_id"],
                            "connection_id": entry["connection_id"],
                            # Counted in ``credits`` below; the surface takes
                            # it back out if the platform rejects the reply.
                            "credits": (entry.get("cost") or {}).get(
                                "credits_per_delivery") or 0,
                        }
                else:
                    line.update(
                        _queue(db, caller, user, record, entry, at=at, key=key)
                    )
            except RateLimited as exc:
                # A spent bucket stops the rest of the batch, as in
                # `bulk_delivery_ops.run`.
                db.rollback()
                stopped = error_body(exc)
                results.append({**line, "ok": False, "error": stopped})
                continue
            except _refusals() as exc:
                db.rollback()
                results.append({**line, "ok": False, "error": error_body(exc)})
                continue
            actual_slot = line.pop("_slot", at)
            earliest = actual_slot + gap
            results.append({**line, "ok": True})
        results.sort(key=lambda line: line["index"])
        body = _body(
            results,
            approval_mode=confirm_store.approval_mode(record),
            credits=_charged_credits(entries, results),
            gap=int(gap.total_seconds()),
        )
        changed = _changed_note(results, rest=caller.transport == "rest")
        if changed:
            body["note"] = f"{body['note']} {changed}"
        if pending is not None:
            body["_pending"] = pending
        return body
    finally:
        db.close()


def _charged_credits(entries: list, results: list) -> float:
    """What this call actually cost, for the answer and the activity row.

    Only deliveries this call CREATED count: an item that found its delivery
    already queued created nothing and cost nothing. Rounded like the plan's
    ``credits_total``, so the number the user approved and the number logged
    cannot disagree (``bulk_delivery_ops._charged_credits``).
    """
    created = {
        line["index"] for line in results
        if line.get("ok") and not line.get("already_scheduled")
    }
    per = [
        (entry.get("cost") or {}).get("credits_per_delivery") or 0
        for entry in entries if entry.get("index") in created
    ]
    return round(sum(per), 2)


__all__ = ["run_send"]
