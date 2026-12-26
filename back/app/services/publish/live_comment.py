"""Add a comment under a post that already went out, now or up to two hours later.

The web's dialog, the Postory Agent, MCP's ``comment_on_published_post`` and
``POST /api/v1/posts/{post_id}/comment-on-network`` run this one writer. Each live
delivery takes the comment as one more part of its own chain, a reply to part 1
(``post_plan``'s first comment), so the waiting status, the stop button, the retries
and the alert of a thread's later part are the comment's too. ``added_comment``
holds what keeps the post's own record as it was.

No network is called here: the continuation scanner sends the part within 30 seconds
of its time. Postory's copy of the post takes the comment as its first comment where
it had none, so the post opened in Postory shows it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.coded_http_error import CodedHTTPException
from app.services.networks.registry import PROVIDERS
from app.services.post_plan import (
    COMMENT_OVERRIDE_KEY,
    KIND_COMMENT,
    REPLY_ROOT,
    comment_text,
    remaining_schedule,
)
from app.services.publish import added_comment
from app.services.publish.platform_delete import Delivery, _require_post, load_deliveries

logger = logging.getLogger(__name__)

#: No named account can take the comment; ``deliveries`` says why for each.
NOT_POSSIBLE = "comment_not_possible"

#: Why a delivery takes no comment, as English sentences; clients word the code.
REASONS = {
    "disconnected": "The account it went out on is no longer connected.",
    "deleted": "It was deleted from its network.",
    "not_live": "It did not go out completely. Retry it first.",
    "sending": "It is being sent right now. Try again in a minute.",
    "ghost": "A ghost post takes no comment.",
    "reply": "It is itself a reply, and takes no comment from here.",
    "story": "A story takes no comment.",
    "on_cloud": "This account is connected on Postory Cloud. Add the comment there.",
    "post_gone": "The post was deleted in Postory.",
    "too_many_parts": "It has as many parts as a post can have.",
    "paused": "This account is paused in Postory: it is past the channels included.",
    "reconnect_required": "This account needs to be reconnected in Postory.",
}


def _live_ids(row) -> list[str]:
    ids = [str(pid) for pid in (row.platform_post_ids or []) if pid]
    return ids or ([str(row.platform_post_id)] if row.platform_post_id else [])


def _story(row) -> bool:
    first = next(iter(row.resolved_parts or []), None)
    return isinstance(first, dict) and (first.get("network_settings") or {}).get("post_type") == "story"


def refusal(d: Delivery, post: Optional[Post]) -> Optional[tuple[str, str]]:
    """``(code, sentence)`` of why this delivery takes no comment now, or None. A network
    that takes none answers its capability state as the code."""
    from app.services.cloud_accounts import on_cloud
    from app.services.networks.capability_copy import capability_reason
    from app.services.post_delivery_validation import MAX_PARTS
    from app.services.post_variants import effective_connection_settings
    from app.tasks.publisher import chain

    row, provider = d.row, PROVIDERS.get(d.platform)
    code = None
    if d.connection is None or provider is None:
        code = "disconnected"
    elif post is None:
        code = "post_gone"
    elif d.ids[0] in d.done:
        code = "deleted"
    elif on_cloud(d.connection):
        code = "on_cloud"
    elif row.status == "publishing" or added_comment.is_open(row):
        if not chain.is_waiting(row) or not (row.published_part_count or 0) or chain.lease_live(row):
            code = "sending"
    elif row.status not in ("published", "success"):
        code = "not_live"
    if code is None:
        if effective_connection_settings(post, d.connection.id)["is_ghost"]:
            code = "ghost"
        elif post.reply_to_platform_post_id:
            code = "reply"
        elif _story(row):
            code = "story"
        elif len(row.resolved_parts or []) >= MAX_PARTS:
            code = "too_many_parts"
    if code is not None:
        return code, REASONS[code]
    state = provider.capability_state(d.connection, "first_comment")
    if state != "available":
        return state, capability_reason("first_comment", state, provider.network_name) or REASONS["not_live"]
    return None


def describe_comment(db: Session, d: Delivery) -> dict:
    """What the published post's dialogs read of one delivery's comment."""
    from app.services.networks.base import CAP_STATES
    from app.tasks.publisher import chain

    why = refusal(d, db.get(Post, d.row.post_id) if d.row.post_id else None)
    provider = PROVIDERS.get(d.platform)
    waits = d.row.next_part_at if chain.is_waiting(d.row) else None
    return {
        "comment_capability": "available" if why is None else why[0] if why[0] in CAP_STATES else "unsupported",
        "comment_refusal": why[0] if why else None,
        "comment_limit": provider.text.publish_limit(d.connection) if why is None else None,
        "next_part_at": waits.isoformat() if waits else None,
        "comment_waits": waits is not None and added_comment.is_open(d.row),
    }


def _face(d: Delivery) -> dict:
    conn = d.connection
    return {
        "delivery_id": str(d.id),
        "connection_id": str(conn.id) if conn is not None else None,
        "network": d.platform,
        "handle": (conn.platform_username or conn.platform_display_name) if conn is not None else None,
    }


def _chosen(deliveries: list[Delivery], delivery_ids: Iterable, connection_ids: Iterable) -> list[Delivery]:
    """The named deliveries, else each account's newest one (an account can hold two copies)."""
    named = {str(i) for i in delivery_ids}
    if named:
        return [d for d in deliveries if str(d.id) in named]
    accounts = {str(i) for i in connection_ids}
    newest: dict[str, Delivery] = {}
    for d in deliveries:  # oldest first
        if not accounts or str(d.connection_id) in accounts:
            newest[str(d.connection_id or d.id)] = d
    return list(newest.values())


def _require_account(db: Session, user, d: Delivery, text: str) -> None:
    """The account's own gates, before anything is written."""
    from app.services import plan_limits
    from app.services.delivery_rearm import connection_needs_reconnect, reconnect_required
    from app.services.networks.registry import require_network_available
    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_plan import PartText
    from app.services.posts.comment import _refuse_if_too_long

    require_network_available(user, d.platform)
    plan_limits.require_connection_active(db, user, d.connection.id)
    if connection_needs_reconnect(d.connection):
        raise reconnect_required(d.connection)
    _refuse_if_too_long(d.connection, text)
    sent = [str(item.get("text") or "") for item in d.row.resolved_parts or [] if isinstance(item, dict)]
    validate_effective_parts(d.row.post if isinstance(d.row, ScheduledPost) else db.get(Post, d.row.post_id),
                             d.connection, [*(sent or [_root_text(db, d)]), PartText(text, KIND_COMMENT)])


def _through_the_gates(
    db: Session, user, able: list[Delivery], text: str, skipped: list[dict], *, named: bool,
) -> list[Delivery]:
    """Those of ``able`` whose account may send ``text``. Named accounts are all or none: the
    first refusal is raised. With none named, one paused or signed-out account, or one the
    comment is too long for, is ``skipped`` with its reason and the others go on; the refusal
    is raised only when no account is left."""
    from app.services.plan_limits import LimitExceeded

    through, first = [], None
    for d in able:
        try:
            _require_account(db, user, d, text)
        except (HTTPException, LimitExceeded) as exc:
            if named:
                raise
            first = first or exc
            code = "paused" if isinstance(exc, LimitExceeded) else getattr(exc, "code", None) or "refused"
            skipped.append({**_face(d), "code": code, "reason": REASONS.get(code) or str(exc.detail)})
        else:
            through.append(d)
    if not through and first is not None:
        raise first
    return through


def _root_text(db: Session, d: Delivery) -> str:
    from app.services.publish.platform_edit import live_text

    return live_text(db, d) or ""


def _append(db: Session, d: Delivery, row, text: str, delay: int, now: datetime, grant) -> tuple[int, datetime]:
    """``(the comment's place among the parts, when it goes)``: the part written on the locked ``row``."""
    from app.tasks.publisher import chain

    parts = list(row.resolved_parts or [])
    goes_at = now + timedelta(seconds=delay)
    if chain.is_waiting(row):  # between its parts: after the ones still to go
        left = remaining_schedule(parts, int(row.published_part_count or 0), row.next_part_at)
        last = datetime.fromisoformat(left[-1]["at"]) if left else row.next_part_at
        goes_at = max(goes_at, last)
        wait = int((goes_at - last).total_seconds())
        added_comment.mark_pinned(row)
    else:
        ids = _live_ids(row)
        count = max(int(row.published_part_count or 0), len(ids), 1)
        if len(parts) < count:  # sent before the row kept its parts: the post's own, as they stand
            from app.services.post_variants import effective_post_parts

            texts = effective_post_parts(db.get(Post, row.post_id), d.connection)
            parts = [{"text": texts[i] if i < len(texts) else texts[0], "media_ids": []} for i in range(count)]
        parts = parts[:count]
        scheduled = isinstance(row, ScheduledPost)
        added_comment.mark_open(
            row, went_out_at=(row.published_at if scheduled else row.completed_at) or row.created_at, grant=grant,
        )
        row.platform_post_ids = ids
        row.published_part_count = count
        row.next_part_at = goes_at
        row.continuation_claimed_at = None
        row.continuation_attempts = 0
        row.cancel_requested_at = None
        row.failure_code = row.last_error = row.media_reason = None
        if scheduled:
            row.retry_count = 0
            row.next_retry_at = None
        wait = delay
    parts.append({
        "text": text, "media_ids": [], **({"delay_seconds": wait} if wait else {}),
        "kind": KIND_COMMENT, "reply_to": REPLY_ROOT,
    })
    row.resolved_parts = parts
    return len(parts) - 1, goes_at


def _keep_on_post(db: Session, post: Post, added: list[Delivery], text: str, delay: int) -> None:
    """Postory's copy shows the comment: the post's first comment when every account of it
    took it, else those accounts' own. Where one is there already it stays (the delivery has
    both), and a repeating post stays as it repeats."""
    from app.services.post_variants import draft_target_ids

    if post.repeat_interval:
        return
    took = {str(d.connection_id) for d in added}
    settings = dict(post.per_connection_settings or {})
    others = {str(cid) for (cid,) in db.query(ScheduledPost.social_connection_id).filter(
        ScheduledPost.post_id == post.id)} | set(draft_target_ids(post))
    if post.social_connection_id:
        others.add(str(post.social_connection_id))
    own = any(isinstance((entry or {}).get(COMMENT_OVERRIDE_KEY), str)
              for entry in settings.values() if isinstance(entry, dict))
    if not (post.first_comment or "").strip() and not own and others <= took:
        post.first_comment = text
        post.first_comment_delay_seconds = delay or None
        return
    for cid in took:
        if not comment_text(post, cid):
            settings[cid] = {**(settings.get(cid) or {}), COMMENT_OVERRIDE_KEY: text}
    post.per_connection_settings = settings


def take_off_post(db: Session, row, unsent: list) -> None:
    """The other way of ``_keep_on_post``: comments of ``row`` that will never go leave
    Postory's copy of the post, on this account alone while another one still has them."""
    post = db.get(Post, row.post_id) if row.post_id else None
    texts = {str(p.get("text") or "").strip() for p in unsent if isinstance(p, dict) and p.get("kind") == KIND_COMMENT}
    cid = str(row.social_connection_id)
    if post is None or post.repeat_interval or not texts or comment_text(post, cid) not in texts:
        return
    settings = dict(post.per_connection_settings or {})
    own = {k: v for k, v in (settings.get(cid) or {}).items() if k != COMMENT_OVERRIDE_KEY}
    shared = (post.first_comment or "").strip()
    if shared in texts:
        elsewhere = any(
            str(p.get("text") or "").strip() == shared
            for d in load_deliveries(db, row.user_id, post.id) if d.row.id != row.id
            for p in d.row.resolved_parts or [] if isinstance(p, dict) and p.get("kind") == KIND_COMMENT
        )
        if elsewhere:
            own[COMMENT_OVERRIDE_KEY] = ""
        else:
            post.first_comment = post.first_comment_delay_seconds = None
            # Accounts stopped earlier said "none here" against it: nothing is left to say no to.
            settings = {k: {n: x for n, x in v.items() if (n, x) != (COMMENT_OVERRIDE_KEY, "")} if isinstance(v, dict) else v
                        for k, v in settings.items()}
    settings[cid] = own
    post.per_connection_settings = {k: v for k, v in settings.items() if v}


def stop_comments(db: Session, user, post_id, delivery_ids: Iterable = ()) -> dict:
    """Every comment added to the post and still waiting never goes out, on the named
    deliveries or all of them (``stop_waiting.stop``)."""
    from app.services.publish import stop_waiting

    return stop_waiting.stop(db, user, [post_id], delivery_ids, only=(stop_waiting.COMMENT,))


def add_comment(
    db: Session, user, post_id, text: str, *, delay_seconds: int = 0,
    delivery_ids: Iterable = (), connection_ids: Iterable = (), grant=None, via: str = "web",
) -> dict:
    """Queue ``text`` as a comment under part 1 of the post's live deliveries: the named
    ones, else every account's. All of those that can take it, or none on a refusal.

    ``{"added": [{…account, goes_out_at}], "skipped": [{…account, code, reason}]}``.
    With no id named an account that may not send it is skipped too (``_through_the_gates``).
    ``PostNotFound`` for a post that is not the user's; 404 ``not_found`` for an id that is
    no delivery of it; 409 ``comment_not_possible`` when none can take one; the publish
    gates' own refusals (view mode, a paused or signed-out account, length, credits).
    ``grant``: ``(id, token version)`` of the AI app or key that adds it."""
    from app.schemas.post import normalize_delay_seconds
    from app.services.access import require_write_access
    from app.services.analytics import capture
    from app.services.publish_credits import hold_added_comment
    from app.tasks.publisher import chain

    require_write_access(user)
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")
    delay = normalize_delay_seconds(delay_seconds or None) or 0
    deliveries = load_deliveries(db, user.id, post_id)
    _require_post(db, user.id, post_id, deliveries)
    unknown = [str(i) for i in delivery_ids if all(str(d.id) != str(i) for d in deliveries)]
    unknown += [str(i) for i in connection_ids if all(str(d.connection_id) != str(i) for d in deliveries)]
    if unknown:
        raise CodedHTTPException(404, "These ids are no published delivery (or account) of this post.",
                                 code="not_found", fields={"ids": unknown})
    post = db.get(Post, post_id)
    chosen = sorted(_chosen(deliveries, delivery_ids, connection_ids), key=lambda d: str(d.connection_id))
    skipped, able = [], []
    for d in chosen:
        why = refusal(d, post)
        if why is not None:
            skipped.append({**_face(d), "code": why[0], "reason": why[1]})
        else:
            able.append(d)
    if not able:
        raise CodedHTTPException(
            409, "This post takes no comment now; each delivery says why." if chosen
            else "This post never went out, so there is nothing to comment on.",
            code=NOT_POSSIBLE, fields={"deliveries": skipped},
        )
    able = _through_the_gates(db, user, able, text, skipped, named=bool(delivery_ids or connection_ids))
    now = datetime.now(timezone.utc)
    added = []
    try:
        for d in able:
            # The one lock order of every delivery writer: the post, then this delivery.
            row = chain.lock_row(db, d.row)
            if row is None:
                raise CodedHTTPException(409, REASONS["not_live"], code=NOT_POSSIBLE, fields={"deliveries": [_face(d)]})
            d.row = row
            why = refusal(d, post)  # read again: a stop or a send may have come first
            if why is not None:
                raise CodedHTTPException(409, why[1], code=NOT_POSSIBLE,
                                         fields={"deliveries": [{**_face(d), "code": why[0], "reason": why[1]}]})
            index, goes_at = _append(db, d, row, text, delay, now, grant)
            hold_added_comment(db, user, row, platform=d.platform, index=index)
            db.flush()
            added.append({**_face(d), "goes_out_at": goes_at.isoformat()})
        _keep_on_post(db, post, able, text, delay)
        db.commit()
    except Exception:
        db.rollback()
        raise
    logger.info("Comment added to %d live deliveries of post %s (%s)", len(added), post_id, via)
    capture(distinct_id=user.id, event="published_comment_added", properties={
        "post_id": str(post_id), "via": via, "delay_seconds": delay, "accounts": len(added),
        "networks": sorted({d.platform for d in able}), "skipped": len(skipped),
    })
    return {"added": added, "skipped": skipped}


__all__ = ["NOT_POSSIBLE", "REASONS", "add_comment", "describe_comment", "refusal", "stop_comments", "take_off_post"]
