"""``answer_replies`` call 1: the drafts, the prices, one proposal. Sends nothing.

The design — why real drafts, why offsets and not times — is
``reply_publish_ops``'s docstring. Call 2 is ``reply_send_ops.py``.

What is peculiar to this half:

* **it is idempotent by TARGET, not by a stored token.** Call 1 cannot record
  what it minted — ``confirm_store`` keeps a derived key, and a chat-approved
  record has no ``proposal_id`` at all — so the DRAFTS are the record. Each item
  derives a draft idempotency key from ``(grant, account, reply_to)``
  (:func:`draft_key`), which makes ``create_post`` replay the draft a lost first
  call already wrote instead of refusing ``reply_target_taken`` against itself.
  A repeat with new text reuses the same draft and rewrites it — one draft per
  (account, received reply), always, so "make it warmer and try again" costs
  nothing and leaves nothing behind;
* **the batch paces itself.** Ten replies one minute apart have to be refused
  item by item rather than passing against the database alone, so each item is
  checked at its own future instant with the batch's earlier items counted;
* **Postory's own chat (``caller.in_app``, ``services/studio_replies``) runs it
  too**: behind ``gates.require_in_app_publisher`` (the user state,
  not the AI-app switches), with no approval page — the click on the chat's card
  is the approval — and a token marked ``in_app`` that only a Studio call spends
  (``reply_send_ops``). Its drafts are keyed per user, not per grant (it has
  none): one draft per (account, received reply) across all the user's chats.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import select

from app.mcp import confirm_store, pace_ops, reply_target_ops, reply_queue_ops
from app.mcp.bulk_drafts_ops import _refusals
from app.mcp.accounts import RECEIVED_PLATFORMS
from app.mcp.common import resolve_write_target
from app.mcp.errors import McpFailure, error_body, public_issues, remedy_for_codes
from app.mcp.gates import publisher_for
from app.mcp.publish_ops import _display_cost, _preview, public_cost
from app.mcp.reconnect import reconnect_for_codes
from app.mcp.reply_publish_ops import DRAFT_NS, SPACING_NOTE, now, session, spacing
from app.models.x_received_reply import XReceivedReply
from app.services.publish import reply_pacing

#: A real batch was sent on a yes the user gave to the drafts,
#: before any price was shown — so the note leads with "not agreed yet".
_CHAT_NOTE = (
    "The user has NOT yet agreed to this batch; any earlier yes was "
    "before they saw it. Show them every reply below — who it answers and its "
    "exact text{price}; say replies use the account queue and "
    "are queued at least a minute apart (no exact finish time). Call "
    "answer_replies with this confirmation_token only after they explicitly "
    "say yes in this chat after seeing that."
)
#: A ``pst_`` key's preview: nothing to wait for.
_KEY_NOTE = (
    "API key: no approval and no yes to wait for. Call answer_replies with this "
    "confirmation_token to send the batch; replies use the account queue, at "
    "least a minute apart."
)
#: A draft this grant already made for this reply, found again after it has
#: left the drafts table. Its own code rather than the gate's
#: ``reply_target_answered`` because the thing that answered is THIS app's own
#: earlier batch, and the agent's next move is to look it up, not to retry.
_ALREADY_SENT = (
    "This reply has already been answered from this app — that answer is on its "
    "way or already out. Use get_publish_status or list_replies to see it."
)


def draft_key(caller, target, ref: str) -> uuid.UUID:
    """The draft idempotency key for one item of call 1.

    Deliberately NOT keyed on the text: the key's job is "one draft per account
    per received reply", so a retry with corrected wording finds the same row
    and rewrites it rather than creating a second post that would then refuse
    itself ``reply_target_taken``.
    """
    if getattr(caller, "in_app", False):
        # Postory's own chat has no grant: keyed per user, so every chat of theirs
        # finds the same draft for this comment.
        return uuid.uuid5(DRAFT_NS, f"studio:{caller.user_id}:{target.id}:{ref}")
    return uuid.uuid5(DRAFT_NS, f"{caller.grant_id}:{target.id}:{ref}")


#: Who writes a reply PLANNER's draft (``create_post(created_via=caller.created_via)``):
#: an AI app, an API key, Postory's chat. A composer draft (``web``) is never one.
_PLANNER_SOURCES = ("mcp", "api", "chat")


def _planner_key(post, target, ref: str) -> bool:
    """Whether ``post``'s idempotency key is one a reply plan mints for ``ref`` from
    ``target`` (:func:`draft_key`): an AI app's or API key's (its grant, or none), or
    Postory's chat's (per user)."""
    keys = {
        uuid.uuid5(DRAFT_NS, f"{post.mcp_grant_id}:{target.id}:{ref}"),
        uuid.uuid5(DRAFT_NS, f"studio:{post.user_id}:{target.id}:{ref}"),
    }
    return post.idempotency_key in keys


def _take_over_planner_drafts(db, user, target, ref: str, key) -> int:
    """Delete the other planners' unsent drafts answering ``ref`` (the
    owner's decision): a chat offer's leftover draft must not make an AI app's plan
    refuse ``reply_target_taken``, nor the other way round. Only a draft a reply plan
    made (:data:`_PLANNER_SOURCES` and a :func:`_planner_key`), still a draft, on this
    account, with no delivery or schedule row of any status; a composer draft, a
    queued or a sent answer still holds the comment. Returns how many went."""
    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.media import delete_post_media

    rows = (
        db.query(Post)
        .filter(
            Post.user_id == user.id,
            Post.social_connection_id == target.id,
            Post.reply_to_platform_post_id == str(ref),
            Post.status == "draft",
            Post.created_via.in_(_PLANNER_SOURCES),
            Post.idempotency_key.isnot(None),
            Post.idempotency_key != key,
        )
        .all()
    )
    gone = 0
    for post in rows:
        if not _planner_key(post, target, ref):
            continue
        if (db.query(PublishTask.id).filter(PublishTask.post_id == post.id).first() is not None
                or db.query(ScheduledPost.id).filter(ScheduledPost.post_id == post.id).first() is not None):
            continue
        delete_post_media(db, post.id)
        db.delete(post)
        gone += 1
    if gone:
        db.flush()
    return gone


def _capture_created(db, caller, user, created) -> None:
    """``post_created`` for a new reply draft, as soon as ``create_post`` committed it:
    a step after it that raised would leave it uncaptured, and the retry replays the
    key. An AI app or API key reads as an MCP draft (source ``mcp``,
    its ``created_via``). Postory's chat (an in-app caller with ``created_drafts``)
    is not captured here: a draft its card cannot send is deleted right after the
    plan, so ``studio_replies`` fires the drafts that remain (source ``chat``);
    an in-app caller without that list is captured here as chat."""
    from app.services.posts.created_event import capture_post_created_safe

    in_app = getattr(caller, "in_app", False)
    capture_post_created_safe(
        db=db,
        user=user,
        post=created.post,
        source="chat" if in_app else "mcp",
        connection=created.connection,
        created_via=None if in_app else caller.created_via,
    )


def _draft_for(db, caller, user, target, ref: str, text: str):
    """The one draft that answers ``ref`` from ``target``, created or reused.

    Two transactions, because ``create_post`` commits: the first holds the
    reply-claim lock across the claim check and the insert, the second re-takes
    it to write the target. Without the second pass the claim is invisible
    between the two commits, which is the race the lock exists for
    (``services/publish/locks.py``).
    """
    from app.schemas.post import CreatePostRequest, PartInput
    from app.services import posts as posts_service
    from app.mcp.replay_scope import check_created_scope
    from app.services.publish.locks import take_reply_target_lock

    key = draft_key(caller, target, ref)
    take_reply_target_lock(db, user.id, ref)
    # Under the same lock: another planner's unsent draft gives way to this plan.
    _take_over_planner_drafts(db, user, target, ref, key)
    # Resolves the received reply AND refuses a target somebody else answers.
    # `idempotency_key` is what excludes this app's own earlier draft from that
    # check — `reply_target_ops._replay_post_id`.
    answering = reply_target_ops.for_create(
        db, user, target, ref=ref, idempotency_key=key, part_count=1
    )
    if answering is None:  # pragma: no cover - `ref` is required by the surface
        raise McpFailure("Name the reply to answer.", code="validation_failed")
    parts = [PartInput(content=text)]
    # X prepends the @author itself, so part 1 is stored without it: the preview
    # the user approves and the text that actually goes out cannot disagree.
    # Threads and Bluesky add nothing, so the text is kept as written.
    if target.platform == "x":
        reply_target_ops.strip_new_parts(parts, answering)
    created = posts_service.create_post(
        db,
        user,
        CreatePostRequest(
            content=parts[0].content, parts=parts, social_connection_id=target.id
        ),
        created_via=caller.created_via,
        idempotency_key=key,
        # WHICH AI app wrote it, beside `created_via`'s "an AI app did".
        mcp_grant_id=caller.grant_id,
    )
    if not created.replayed:
        sink = getattr(caller, "created_drafts", None) if getattr(caller, "in_app", False) else None
        if sink is not None:
            # Postory's chat deletes a draft its card cannot send right after the
            # plan (`studio_replies._drop_blocked_drafts`): it fires the event for
            # the drafts that remain.
            sink.append(created.post.id)
        else:
            _capture_created(db, caller, user, created)
    check_created_scope(db, user, created, target.id)
    post = created.post
    if created.replayed:
        if post.status != "draft":
            raise McpFailure(_ALREADY_SENT, code="reply_already_answered", message_id="reply_already_sent")
        if (post.content or "") != parts[0].content:
            # A reworded retry. One part by rule (`require_pure` refuses a
            # multipart reply), and part 1 IS `Post.content`, so this is the
            # whole text (`services/posts/parts.py`).
            post.content = parts[0].content
            db.commit()
            db.refresh(post)
        return post
    take_reply_target_lock(db, user.id, ref)
    reply_target_ops.attach(post, answering)
    db.commit()
    db.refresh(post)
    return post


def _too_long(post, target) -> tuple[str, dict]:
    """A reply past what its account may publish: the same limit as a post's
    (``TextRules.publish_limit``, ``list_accounts`` limits.text_max — X 280 only
    for an account X told us is free, else 25,000), counted the network's way
    (``post_length``), so the model can shorten it to fit. An unread X tier is
    no refusal here: it passes with the post's ``over_280`` warning."""
    from app.mcp import networks
    from app.services.post_length import post_length

    length = post_length(target.platform, post.content or "", target)
    provider = networks.provider(target.platform)
    limit = provider.text.publish_limit(target) if provider is not None else None
    name = networks.name(target.platform)
    if limit is None:  # pragma: no cover - every reply network has a provider
        return f"This reply is {length} characters as {name} counts them, over its limit.", {"length": length}
    return (
        f"This reply is {length} characters as {name} counts them; this account "
        f"posts at most {limit}. Shorten it.",
        {"length": length, "limit": limit},
    )


def _plan_item(db, caller, user, target, item, *, slot: int, batch: list, started):
    """One item of call 1: its draft, its preflight, its pace, its preview."""
    from app.services.publish import pacing, account_pace_lock
    from app.services.publish.preflight import preflight

    ref, text = item["reply_to"], item["text"]
    post = _draft_for(db, caller, user, target, ref, text)
    pf = preflight(
        db, user, post, target, scheduled_at=None, allowed_platforms=set(RECEIVED_PLATFORMS)
    )
    if not pf.ok:
        # The same body the single-post path builds (`publish_ops.reconfirm`):
        # the remedy that clears the refusal, then reconnect, which wins on a
        # key clash because a dead X token has its own `hint`. Merged rather
        # than two splats — a duplicate keyword would be a TypeError.
        codes = [issue.code for issue in pf.issues]
        message, sizes = "This reply cannot be sent as it is.", {}
        if "text_too_long" in codes:
            message, sizes = _too_long(post, target)
        raise McpFailure(
            message,
            code="preflight_failed",
            issues=public_issues(pf.issues),
            **sizes,
            **{**remedy_for_codes(codes), **reconnect_for_codes(codes)},
        )
    texts = pace_ops.pf_texts(pf)
    at = started + slot * spacing()
    if batch:
        at = max(at, batch[-1].at + spacing())
    # Draft creation commits, so take the account lock after it. Each proposed
    # slot sees a consistent account timeline plus this proposal's predecessors.
    with account_pace_lock(db, user.id, target.id):
        at, verdict = reply_queue_ops.slot(
            db, target, at, texts=texts, exclude_post_id=post.id, extra=batch
        )
        batch.append(
            reply_pacing.reply_instant(at, post.id, pacing.normalize_text(texts))
        )
    preview = _preview(db, post, target, pf)
    line = {
        "post_id": str(post.id),
        "preview": preview,
        "warnings": pf.warnings,
        "pace": pace_ops.cost_fields(verdict),
        "offset_seconds": max(0, int((at - started).total_seconds())),
    }
    stored = {
        "post_id": str(post.id),
        "connection_id": str(target.id),
        "reply_to": ref,
        # Resolved to a real time only at consumption (module docstring).
        "scheduled_at": None,
        "fingerprint": pf.fingerprint,
        "cost": _display_cost(pf.cost),
        "preview": preview,
    }
    return line, stored


def _received_on(db, caller, items: list) -> Optional[uuid.UUID]:
    """The one account every named reply was received on, else None: a reply id names its account, so an unnamed
    call needs no default (n8n's Reply → Answer has no account field)."""
    found = db.execute(
        select(XReceivedReply.social_connection_id).where(
            XReceivedReply.user_id == caller.user_id,
            XReceivedReply.platform_post_id.in_([item["reply_to"] for item in items]),
        ).distinct()
    ).scalars().all()
    return found[0] if len(found) == 1 else None


def run_plan(caller, params: dict) -> dict:
    """Call 1: create the drafts, price them, mint ONE proposal over the batch."""
    db = session()
    try:
        user = publisher_for(db, caller)
        target = resolve_write_target(
            db, caller, params["connection_id"] or _received_on(db, caller, params["items"]),
            platforms=RECEIVED_PLATFORMS,
        )
        started = now()
        gap = int(spacing().total_seconds())
        batch: list = []
        lines: list = []
        sending: list = []
        stored: list = []
        for index, item in enumerate(params["items"]):
            line = {"index": index, "reply_to": item["reply_to"]}
            try:
                detail, entry = _plan_item(
                    db, caller, user, target, item, slot=len(stored), batch=batch, started=started
                )
            except _refusals() as exc:
                db.rollback()
                lines.append({**line, "will_send": False, "error": error_body(exc)})
                continue
            line = {**line, **detail, "will_send": True}
            lines.append(line)
            sending.append(line)
            stored.append(entry)
        # Survivors are re-indexed and re-slotted: a refused item must not leave
        # a minute-wide hole the rest of the batch waits out.
        for slot, (entry, line) in enumerate(zip(stored, sending)):
            entry["index"] = slot
            entry["offset_seconds"] = line["offset_seconds"]
        body = {
            "connection_id": str(target.id),
            "items": lines,
            "will_send": len(stored),
            "refused": len(lines) - len(stored),
            "spacing_seconds": gap,
            "note": SPACING_NOTE,
        }
        if stored:
            _mint(body, db, caller, user, target, stored, gap)
        return body
    finally:
        db.close()


def _mint(body: dict, db, caller, user, target, stored: list, gap: int) -> None:
    from app.config import settings
    from app.services.publish.approval_notify import notify_approval_pending

    record = {
        "user_id": str(user.id),
        "grant_id": str(caller.grant_id) if caller.grant_id else None,
        "kind": confirm_store.KIND_REPLIES,
        # ONE account for the whole batch: `answer_replies` resolves a single
        # write target, so there is nothing per item to disagree with.
        "connection_id": str(target.id),
        "grant_token_version": user.token_version or 0,
        "spacing_seconds": gap,
        "item_count": len(stored),
        "items": stored,
        # Every item is a publish-now delivery until the decision is made, so
        # the approval telemetry's `is_scheduled` is correctly false.
        "scheduled_at": None,
    }
    per = [entry["cost"].get("credits_per_delivery") or 0 for entry in stored]
    record["cost"] = {
        "deliveries": len(stored),
        "credits_per_delivery": stored[0]["cost"].get("credits_per_delivery"),
        "credits_total": round(sum(per), 2),
        "credits_available": stored[0]["cost"].get("credits_available"),
    }
    # The quote shows the approved total and per-delivery price. The record
    # retains the balance for the approval page and settlement.
    body["cost"] = public_cost(record["cost"])
    if getattr(caller, "in_app", False):
        # The user in Postory itself: the click on the chat's card is the
        # approval, so no approval page whatever the AI-app setting, and only a
        # Studio call may spend it (`reply_send_ops.run_send`). The token never
        # leaves the server (`services/studio_replies`).
        record["in_app"] = True
        body.update({
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "approval_required": False,
        })
    elif confirm_store.by_api_key(caller):
        body.update({
            "confirmation_token": confirm_store.mint_chat_approved(
                record, via=confirm_store.APPROVED_VIA_API_KEY),
            "approval_required": False,
            "approval_status": confirm_store.NOT_REQUIRED,
            "note": _KEY_NOTE,
            "hint_id": "reply_api_key",
        })
    elif user.mcp_require_browser_approval:
        token, proposal_id = confirm_store.mint_proposal(record)
        # One row for the whole batch — the user approves it as one decision.
        notify_approval_pending(db, proposal_id=proposal_id, record=record)
        body.update({
            "confirmation_token": token,
            "approval_required": True,
            "approval_status": "pending",
            "approval_url": (
                f"{settings.frontend_url.rstrip('/')}"
                f"/ai-apps/approve?proposal={proposal_id}"
            ),
        })
    else:
        body.update({
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "approval_required": False,
            "approval_status": confirm_store.NEEDS_CHAT_YES,
            "note": _CHAT_NOTE.format(
                price=" — and cost.credits_total" if (body["cost"].get("credits_total") or 0) > 0 else ""),
            "hint_id": "reply_chat_approval",
        })
    body["expires_in"] = confirm_store.CONFIRM_TTL_SECONDS


__all__ = ["draft_key", "run_plan"]
