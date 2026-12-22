"""Moving a queued delivery to another time — ``bulk_deliveries`` action
``reschedule`` (``bulk_delivery_ops.py``), in its own module because it is the
only action that MUTATES a row it did not create.

Why it exists: without it an AI app re-times a post by cancelling it and
scheduling it again. That destroys the approved price and the MCP provenance on
the row and spends a second publish against the per-account pace. A reschedule
**retimes in place** — the only column that changes is ``scheduled_at``, so
``created_via``/``mcp_grant_id``, ``resolved_parts`` (the copy that was
validated) and the row's approved cost all survive, and nothing new is queued,
so nothing is charged. It takes no confirmation:
the post still leaves only at its time, and the calendar shows it.

What may move: a row of THIS user, on an account this grant may target, with
``status == "pending"`` and ``mode == "auto"``. A reminder delivers nothing and a
row that is publishing, published or already ended is not a queue entry any more.
Ownership and the grant's account scoping are established exactly as
``delivery_ops.run_cancel`` establishes them — the same query on ``user_id`` and
the same ``publish_connection_by_id`` remapped to the same "not found", so a foreign or
out-of-scope id can never be told apart from one that does not exist. Rows the
user created on the web are as eligible as MCP-created ones.

**Check** runs the horizon (an AI app's 2 minutes .. 30 days; Postory's own
chat, ``caller.in_app``, only the 2 minutes: ``far_bound``), the same content/media validation the web retime
runs (``services/publish/retime.validate_retime``) and the per-account pace for
the NEW time with this row itself left out — ``exclude_post_id`` drops every
undelivered row of that post on that account, which is exactly the row being
moved. The batch's earlier items count, as they do for ``schedule``. **Which
pace** is ``pace_ops.require_pace_for``'s call: a queued reply is held to the
reply floor and reply cap, everything else to the post gap and post cap.

**Apply** takes the locks in the order ``services/scheduled_posts_write.py`` declares —
account pace lock, then the advisory delivery lock, then the row lock — re-reads
the row, refuses if its status, mode or time moved since the check
(``delivery_changed``), re-checks the pace and writes the one column. Nothing
commits between the first lock and that write, and a refusal raises before the
commit, so the caller's rollback releases every lock (no lock outlives a refusal,
see db_locks.py).
"""

from __future__ import annotations

from sqlalchemy.orm import lazyload

from app.mcp import delivery_ops, identity, pace_ops, reply_target_ops
from app.mcp.common import (
    iso,
    paused_owned_connection,
    publish_connection_by_id,
    publish_connections,
    refuse_paused,
    same_instant,
)
from app.mcp.errors import McpFailure, RateLimited
from app.services.publish import pacing, reply_pacing

#: The one answer for every miss, ``delivery_ops._CANCEL_NOT_FOUND``'s twin: a
#: foreign id, an off-platform account and an id that never existed read alike.
_NOT_FOUND = (
    "That scheduled delivery was not found. It may already be cancelled or "
    "published — check list_scheduled."
)
_CHANGED = (
    "This delivery changed while it was being moved: it is no longer queued "
    "for the time it had. Check list_scheduled and try again."
)
#: Never two accounts in one answer. The
#: handles ride in ``handle`` / ``batch_handle`` (``errors.py``: never in a
#: sentence).
_OTHER_ACCOUNT = (
    "This delivery is on another account than this batch: one batch acts on "
    "one account. Send that account's deliveries in a separate call."
)


def batch_connection(db, caller, sp, account: dict, missing: McpFailure):
    """``sp``'s connection for a cancel or reschedule batch item.

    A batch acts on ONE account: that of its first item that passed
    (``account``, empty until then). A later item on another account is
    refused as that item's own error. The visibility check is
    ``publish_connection_by_id``'s (the caller's X, Threads, Bluesky and LinkedIn
    connections; anything else is
    ``missing``), minus its ``acting_as`` note: only an item that passes notes
    its handle (``claim_batch_account``), so a refused item never marks the
    answer mixed. An account on a paused network the owner may otherwise use is
    theirs too (``common.paused_owned_connection``): a cancel stops its post; a
    re-time never gets here (``_row`` refuses it ``network_paused``).
    """
    connection = next(
        (c for c in publish_connections(db, caller) if c.id == sp.social_connection_id),
        None,
    ) or paused_owned_connection(db, caller.user_id, sp.social_connection_id)
    if connection is None:
        raise missing
    if account and connection.id != account["id"]:
        raise McpFailure(
            _OTHER_ACCOUNT, code="invalid_argument",
            handle=connection.platform_username, batch_handle=account["handle"],
        )
    return connection


def claim_batch_account(account: dict, connection) -> None:
    """An item passed: note its handle; the first one sets the batch's account."""
    identity.noted(connection)
    if not account:
        account.update(id=connection.id, handle=connection.platform_username)


def _row(db, caller, user, scheduled_post_id, *, locked: bool = False, account=None):
    """The user's delivery row plus the connection, or the shared refusal.

    ``locked`` re-reads it ``FOR UPDATE`` through ``lock_for_cancel``, which is
    the generic "re-read one delivery row under the row lock the scheduler also
    takes" (its name predates this caller). The scheduler claims a due row with
    its own conditional UPDATE and no advisory lock, so only that row lock
    orders us against a delivery that went out a moment ago.
    """
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish import lock_for_cancel

    missing = McpFailure(_NOT_FOUND, code="not_found", message_id="delivery_not_found")
    if locked:
        sp = lock_for_cancel(db, user, scheduled_post_id)
    else:
        # ``social_connection`` is ``selectin`` on the model for the web
        # calendar; the account here comes from ``publish_connection_by_id``.
        sp = (
            db.query(ScheduledPost)
            .options(lazyload(ScheduledPost.social_connection))
            .filter(
                ScheduledPost.id == scheduled_post_id,
                ScheduledPost.user_id == user.id,
            )
            .first()
        )
    if sp is None:
        raise missing
    # The user's own account on a paused network: the pause is the truth, never
    # "not found". Nothing there may be re-timed until it resumes.
    paused = paused_owned_connection(db, user.id, sp.social_connection_id)
    if paused is not None:
        refuse_paused(paused.platform)
    if account is not None:
        return sp, batch_connection(db, caller, sp, account, missing)
    try:
        connection = publish_connection_by_id(db, caller, sp.social_connection_id)
    except McpFailure as exc:
        raise missing from exc
    return sp, connection


def _require_movable(sp) -> None:
    if sp.status != "pending":
        raise McpFailure(
            f"This delivery is {sp.status}, so it can no longer be re-timed.",
            code="conflict",
        )
    if sp.mode != "auto":
        raise McpFailure(
            "This delivery is a reminder, not an auto-publish, so there is "
            "nothing queued to move. The user re-times a reminder in Postory.",
            code="conflict",
        )


def _require_creator_confirmation(user, sp, connection, at) -> None:
    """TikTok's creator confirms each delivery for one account, content and TIME
    (``publish/tiktok_consent``): moved in place, it would be refused when due
    (``tiktok_preview_changed``) and never go out. So the new time is confirmed on
    its preview page, as on the web (``scheduled_posts_write``); the queued one
    stands until then."""
    if connection.platform == "tiktok":
        from app.services.publish.tiktok_consent import preview_required

        raise preview_required(user, sp.post_id, connection, at)


def _instant(sp, at, text: str) -> pacing.Instant:
    """This batch's own uncommitted re-time, on the lane ``sp.post`` is on.

    A queued delivery can be a reply, and the lane test is the one
    ``pace_ops.require_pace_for`` uses. A reply built as a bare
    ``pacing.Instant`` is invisible to ``reply_pacing.check_reply_pace``, which
    counts only ``is_reply`` — so a batch of reply re-times would not see its
    own siblings and the 60-second floor would not hold inside it.
    """
    if getattr(sp.post, "reply_to_platform_post_id", None):
        return reply_pacing.reply_instant(at, sp.post_id, text)
    return pacing.Instant(at, sp.post_id, text)


def _texts(sp) -> list[str]:
    """The copy this delivery would send — its approved snapshot when it has
    one, the draft's version for this account otherwise. The duplicate-content
    rule is checked against exactly what would go out."""
    return delivery_ops._delivery_parts(sp)


def check(db, caller, user, item, batch, seen, account) -> dict:
    """Check one re-time. Raises the item's refusal, or returns what
    :func:`apply` writes."""
    from app.services.publish import check_mcp_horizon, far_bound
    from app.services.publish.retime import validate_retime

    at = item["scheduled_at"]
    check_mcp_horizon(at, far=far_bound(caller))
    sp, connection = _row(db, caller, user, item["scheduled_post_id"], account=account)
    if sp.id in seen:
        raise McpFailure(
            "That delivery is already in this batch.", code="invalid_argument"
        )
    _require_movable(sp)
    # The reply gate inside `validate_retime` raises an HTTPException for its web
    # caller; without this the agent hears `conflict` instead of
    # `reply_target_answered` / `reply_target_taken`. The reply CAP is a pace
    # refusal on the reply lane (`reply_daily_limit`, raised just below).
    with reply_target_ops.typed_refusals():
        validate_retime(db, sp, prospective_mode="auto", check_media=True)
    texts = _texts(sp)
    pace_ops.pace_for(
        caller, db, connection, at, post=sp.post, texts=texts,
        exclude_post_id=sp.post_id, extra=batch[connection.id],
    )
    _require_creator_confirmation(user, sp, connection, at)
    batch[connection.id].append(_instant(sp, at, pacing.normalize_text(texts)))
    claim_batch_account(account, connection)
    seen.add(sp.id)
    return {
        "scheduled_post_id": sp.id,
        "post_id": sp.post_id,
        "connection_id": connection.id,
        "scheduled_at": at,
        # What the check SAW. The apply refuses if the row has since moved,
        # so a re-time never lands on top of somebody else's change.
        "from_scheduled_at": sp.scheduled_at,
    }


def apply(db, caller, user, entry: dict) -> dict:
    """Move one row. Commits on success; raises with nothing written otherwise."""
    from app.services.publish import account_pace_lock, check_mcp_horizon, far_bound
    from app.services.publish.locks import take_delivery_lock
    from app.services.publish.retime import validate_retime

    at = entry["scheduled_at"]
    check_mcp_horizon(at, far=far_bound(caller))
    row_id, post_id, connection_id = entry["scheduled_post_id"], entry["post_id"], entry["connection_id"]
    # Lock order, from `services/scheduled_posts_write.py`: the account pace lock first
    # (every AI-app dispatch path takes it before the delivery lock), then the
    # advisory delivery lock, then the row. Inverting it deadlocks against the
    # web routes on the same (post, account). All three are transaction-scoped
    # and released by the commit below — or by the caller's rollback (`bulk_delivery_ops._commit`).
    with account_pace_lock(db, user.id, connection_id):
        take_delivery_lock(db, user.id, post_id, connection_id)
        sp, connection = _row(db, caller, user, row_id, locked=True)
        if sp.post_id != post_id or sp.social_connection_id != connection_id:
            raise McpFailure(_CHANGED, code="delivery_changed", message_id="delivery_changed")
        _require_movable(sp)
        if not same_instant(sp.scheduled_at, entry.get("from_scheduled_at")):
            raise McpFailure(
                _CHANGED, code="delivery_changed", message_id="delivery_changed",
                scheduled_at=iso(sp.scheduled_at),
            )
        with reply_target_ops.typed_refusals():
            validate_retime(db, sp, prospective_mode="auto", check_media=True)
        try:
            # A Studio move to a time the user wrote is warned (`pace_for`).
            _verdict, pace_warning = pace_ops.pace_for(
                caller, db, connection, at, post=sp.post,
                texts=_texts(sp), exclude_post_id=sp.post_id,
            )
        except RateLimited as exc:
            # A pace refusal is about THIS account at THIS time, not a spent
            # per-user bucket: it refuses one item, never the rest of the batch.
            # Same code, message and `next_allowed_at`.
            raise McpFailure(exc.message, code=exc.code, **exc.fields) from exc
        sp.scheduled_at = at
        # Read back before the commit: afterwards every attribute is expired and
        # touching one costs a fresh SELECT outside the locks just released.
        body = {
            "scheduled_post_id": str(sp.id),
            "previous_scheduled_at": iso(entry["from_scheduled_at"]),
            "scheduled_at": iso(at),
            "status": sp.status,
        }
        if pace_warning:
            body["pace_warning"] = pace_warning
        db.commit()
    return body


__all__ = ["apply", "check", "batch_connection", "claim_batch_account"]
