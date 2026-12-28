"""What the publish tools DO once a delivery already exists.

The seam with ``publish_ops.py`` / ``schedule_ops.py`` is the delivery itself:
those modules start one (preflight → publish → schedule, where the confirmation
token is spent, the PUBLISH bucket is charged and money moves); this one answers
for deliveries that are already on the books — stop one, list them, report one.

Split out because the six publish tools' bodies do not fit one file under the
500-line cap, and this is the line that leaves both halves readable: nothing
here mints or consumes a token, and nothing here can put a post on a platform.

Like every other ``*_ops`` module, each entry point owns its own
``SessionLocal`` (the tools run on a worker thread) and raises ``McpFailure``
for anything the agent is allowed to see.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import lazyload

from app.mcp.common import (
    bad_cursor,
    merged_read_connections,
    decode_cursor,
    encode_cursor,
    handles_for,
    iso,
    page_envelope,
    owned_platforms,
    paused_owned_connection,
    publish_connection_by_id,
)
from app.mcp.errors import McpFailure
from app.mcp.gates import require_publisher
from app.mcp.id_kinds import wrong_kind_fields
from app.mcp.reconnect import reconnect_for_delivery
from app.mcp.superseded import delivery_superseded
from app.mcp.user_time import localize
from app.models.post import Post
from app.services.publish import (
    ACTIVE_DELIVERY_STATUSES,
    added_comment,
    cancel_scheduled_post,
    delivery_status,
    lock_for_cancel,
)
from app.services.publish.locks import lock_post_delivery
from app.services.publish.error_summary import public_delivery_error
from app.services.delivery_supersede import superseded_ids


#: ``list_scheduled``'s ``status`` values and which way each one reads.
#: ``active`` is a queue, so soonest first; the other three are history, so
#: newest first — otherwise ``all`` opens on the oldest row ever queued and the
#: failure that just happened is on the last page.
LIST_STATUSES = ("active", "failed", "published", "all")
_NEWEST_FIRST = frozenset({"failed", "published", "all"})
#: A ``published``/``all`` page lists scheduled deliveries only: an empty one
#: read as "nothing went out" when a publish-now did (MCP job-health 10-22).
PUBLISH_NOW_NOTE = (
    "Publish-now posts are not in this scheduled list. list_published reads "
    "both direct and scheduled deliveries by actual send time, even when a "
    "direct post was later deleted on the platform."
)


#: Part-1 text in a list item, the same cap and convention as ``list_drafts``.
SUMMARY_TEXT_CAP = 140

#: One answer for every miss in ``run_cancel``. A cancel with ``return_to_draft``
#: DELETES the row (a draft has no schedule rows), so a second call on the same
#: id lands here — and a bare "not found" read to the agent as if the first
#: cancel had never happened. The same text for a foreign or off-platform id, so it
#: says nothing about whether the id exists.
_CANCEL_NOT_FOUND = (
    "That scheduled delivery was not found. It may already be cancelled "
    "(cancelling removes it from the queue) or published — check "
    "list_scheduled or get_publish_status."
)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _stop_waiting_parts(db, user, task_id: UUID) -> Optional[dict]:
    """A publish-now delivery whose next part waits (a thread's, or a comment added to the
    live post: ``live_comment``): that part and the ones after it never go out, what is live
    stays. None: the id is no such delivery."""
    from app.models.publish_task import PublishTask
    from app.services.publish.cancel import cancel_publish_task

    try:
        done = cancel_publish_task(db, user, task_id)
    except (LookupError, ValueError):
        return None
    post_id = db.query(PublishTask.post_id).filter(PublishTask.id == task_id).scalar()
    post = db.get(Post, post_id) if post_id else None
    return {
        "status": done["status"], "post_status": post.status if post is not None else None,
        "scheduled_post_id": str(task_id), "post_id": str(post_id) if post_id else None, "scheduled_at": None,
    }


def run_cancel(caller, params: dict) -> dict:
    from app.models.scheduled_post import ScheduledPost

    db = _session()
    try:
        user = require_publisher(db, caller)
        sp = (
            db.query(ScheduledPost)
            # ``social_connection`` is ``selectin`` on the model for the web
            # calendar; no MCP read here touches it (the handle comes from
            # ``publish_connection_by_id`` / ``handles_for``), so the eager query is
            # pure cost. Same option as ``tasks/scheduler`` and
            # ``reminder_notifications`` use on their own queries.
            .options(lazyload(ScheduledPost.social_connection))
            .filter(
                ScheduledPost.id == params["scheduled_post_id"],
                ScheduledPost.user_id == user.id,
            )
            .first()
        )
        if sp is None and (stopped := _stop_waiting_parts(db, user, params["scheduled_post_id"])) is not None:
            return stopped
        if sp is None:
            raise McpFailure(
                _CANCEL_NOT_FOUND, code="not_found", message_id="delivery_not_found",
                **wrong_kind_fields(
                    db, user.id, params["scheduled_post_id"], "scheduled_post_id"
                ),
            )
        # Like every other write tool, the account has to be one this surface
        # may target at all (X, Threads, Bluesky, LinkedIn). Remapped to `not_found`, exactly as
        # `run_get_status` does it — the agent named a scheduled_post_id, not a
        # connection_id, so `unsupported_platform` would confirm that this id
        # exists and is the user's while refusing to act on it: an existence
        # oracle over a surface that hides every foreign id the same way
        # (`common.require_post_in_scope` states the rule).
        # An account on a PAUSED network the owner may otherwise use is theirs:
        # stopping its pending post is what an outage needs most, so the cancel
        # goes through.
        if paused_owned_connection(db, user.id, sp.social_connection_id) is None:
            try:
                publish_connection_by_id(db, caller, sp.social_connection_id)
            except McpFailure as exc:
                raise McpFailure(_CANCEL_NOT_FOUND, code="not_found", message_id="delivery_not_found") from exc
        # The post row, then the delivery lock (`lock_post_delivery`): a cancel
        # writes the post (its status reconcile, ``return_to_draft``'s
        # unschedule), and a publish of it holds that row while it waits for
        # the delivery lock.
        if not lock_post_delivery(db, user.id, sp.post_id, sp.social_connection_id):
            raise McpFailure(_CANCEL_NOT_FOUND, code="not_found", message_id="delivery_not_found")
        # Re-read the row UNDER the lock, row-locked. The status above is a
        # value from before any lock: the scheduler claims a due row with
        # its own conditional UPDATE and takes no advisory lock, so between
        # that read and here the delivery may already be publishing —
        # cancelling it on the stale value deletes a row a worker is
        # mid-flight on and reports a cancellation that did not happen
        # (``publish/cancel.lock_for_cancel``).
        sp = lock_for_cancel(db, user, sp.id)
        if sp is None:
            raise McpFailure(_CANCEL_NOT_FOUND, code="not_found", message_id="delivery_not_found")
        # Read the ids BEFORE cancelling. With ``return_to_draft`` the web's
        # unschedule rules run afterwards and DELETE the cancelled row (a
        # draft has no schedule rows, or the calendar renders the post
        # twice) - so touching ``sp`` after the call raises
        # ObjectDeletedError instead of answering the agent.
        row_id, post_id, at = sp.id, sp.post_id, sp.scheduled_at
        body = cancel_scheduled_post(
            db, user, sp, return_to_draft=bool(params["return_to_draft"])
        )
        # The time it no longer goes out at, so the one-line reply can name
        # the post the user knows by its slot.
        return localize({
            "status": body["status"],
            "post_status": body["post_status"],
            "scheduled_post_id": str(row_id),
            "post_id": str(post_id),
            "scheduled_at": iso(at),
        }, user)
    finally:
        db.close()


def _delivery_parts(sp) -> list[str]:
    """The copy this delivery sends (or sent), part 1 first.

    The row's own snapshot when it has one — an MCP schedule is bound to the copy
    the user confirmed, and a delivered row records what went out — otherwise
    this account's effective version of the draft, which is what the worker
    resolves at send time (``tasks/scheduler``'s own fallback). ``sp.post`` and
    its ``segments`` are ``selectin`` relationships, so a page costs two batched
    queries, never one per row.
    """
    snapshot = sp.resolved_parts
    if isinstance(snapshot, list) and snapshot:
        return [
            (part.get("text") or "") if isinstance(part, dict) else ""
            for part in snapshot
        ]
    if sp.post is None:
        return []
    from app.services.post_variants import effective_post_parts

    return effective_post_parts(sp.post, sp.social_connection or sp.social_connection_id)


def _scheduled_item(
    sp, handle: Optional[str], *, with_account: bool = True, deleted: bool = False, superseded: bool = False,
) -> dict:
    """One row of a delivery listing.

    ``with_account`` is False only for a listing that is a SINGLE account's —
    ``run_list_scheduled`` names it once in the envelope instead of repeating
    the same id and handle on every item. ``superseded``: ``mcp/superseded``.

    ``last_error`` / ``permalink`` / ``created_via`` are present only when set:
    on a queued row all three are null, and a null key costs an agent tokens to
    read and nothing to know. ``deleted``: Postory deleted it from its
    platform (``posts/published.platform_deleted_ids``) — no ``permalink``, and
    ``deleted_from_platform`` says why.
    """
    parts = _delivery_parts(sp)
    text = parts[0] if parts else ""
    item = {
        "id": str(sp.id),
        "post_id": str(sp.post_id),
        "text": text[:SUMMARY_TEXT_CAP],
        "part_count": len(parts),
    }
    if with_account:
        item["connection_id"] = str(sp.social_connection_id)
        item["handle"] = handle
    item["scheduled_at"] = iso(sp.scheduled_at)
    item["status"] = sp.status
    if superseded:
        item["superseded"] = True
    # ``mode`` stays unconditional: it is always one of the two words, and which
    # one changes what a cancel does.
    item["mode"] = sp.mode
    last_error = public_delivery_error(
        sp.failure_code, sp.last_error, sp.status, sp.media_reason, comment=added_comment.failed(sp),
    )
    if last_error is not None:
        item["last_error"] = last_error
    if deleted:
        item["deleted_from_platform"] = True
    elif sp.platform_post_url:
        item["permalink"] = sp.platform_post_url
    if sp.created_via:
        item["created_via"] = sp.created_via
    if len(text) > SUMMARY_TEXT_CAP:
        item["text_truncated"] = True
    return item


def _next_post_at(db, user_id, connection_ids: list, params: dict, body: dict) -> Optional[datetime]:
    """An asked range that is not over yet and holds nothing: when the next
    queued post of these accounts goes out, wherever it is. The calendar card
    opens on its week instead of an empty one."""
    from sqlalchemy import func

    from app.models.scheduled_post import ScheduledPost

    now = datetime.now(timezone.utc)
    if params["cursor"] is not None or params["status"] not in ("active", "all") or params.get("tag"):
        return None
    if any(body.get(key) for key in ("items", "drafts", "published")):
        return None
    if params["until"] is not None and params["until"] <= now:
        return None
    return db.query(func.min(ScheduledPost.scheduled_at)).filter(
        ScheduledPost.user_id == user_id,
        ScheduledPost.social_connection_id.in_(connection_ids),
        ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
        ScheduledPost.scheduled_at >= now,
    ).scalar()


def run_list_scheduled(caller, params: dict) -> dict:
    from app.models.scheduled_post import ScheduledPost

    db = _session()
    try:
        from app.mcp.drafts_ops import caller_user

        user = caller_user(db, caller)
        # One account (named, the default, the only one), or — 2+ with none
        # named and no default — every account, merged (``merged_read_connections``).
        # A paused network's account is the user's own: its queue stays
        # listed (``common.owned_platforms``).
        scoped = merged_read_connections(
            db, caller, params["connection_id"],
            platforms=owned_platforms(db, user.id),
        )
        merged = len(scoped) > 1
        handles = handles_for(scoped)
        query = db.query(ScheduledPost).options(
            # Same reason as ``run_cancel``: the eager ``social_connection`` is
            # the web calendar's, and this page already knows the account.
            lazyload(ScheduledPost.social_connection)
        ).filter(
            ScheduledPost.user_id == user.id,
            ScheduledPost.social_connection_id.in_(list(handles)),
        )
        status = params["status"]
        if status == "active":
            query = query.filter(ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES))
        elif status in ("failed", "published"):
            query = query.filter(ScheduledPost.status == status)
            if status == "failed":
                # A failure a later delivery to its account replaced is history.
                from app.services.delivery_supersede import live_failure_clause

                query = query.filter(live_failure_clause())
        if params["since"] is not None:
            query = query.filter(ScheduledPost.scheduled_at >= params["since"])
        if params["until"] is not None:
            query = query.filter(ScheduledPost.scheduled_at < params["until"])
        # `tag`: a label name; one the user lacks matches nothing.
        from app.services import post_labels

        if params.get("tag"):
            label_id = post_labels.label_id_for_name(db, user.id, params["tag"])
            if label_id is None:
                from sqlalchemy import false

                query = query.filter(false())
            else:
                query = query.filter(post_labels.carries_label(ScheduledPost.post_id, label_id))

        newest_first = status in _NEWEST_FIRST
        cursor = params["cursor"]
        if cursor is not None:
            at, row_id = cursor
            if newest_first:
                query = query.filter(
                    (ScheduledPost.scheduled_at < at)
                    | ((ScheduledPost.scheduled_at == at) & (ScheduledPost.id < row_id))
                )
            else:
                query = query.filter(
                    (ScheduledPost.scheduled_at > at)
                    | ((ScheduledPost.scheduled_at == at) & (ScheduledPost.id > row_id))
                )
        order = (
            (ScheduledPost.scheduled_at.desc(), ScheduledPost.id.desc())
            if newest_first
            else (ScheduledPost.scheduled_at.asc(), ScheduledPost.id.asc())
        )
        limit = params["limit"]
        rows = query.order_by(*order).limit(limit + 1).all()
        has_more = len(rows) > limit
        rows = rows[:limit]
        last = rows[-1] if has_more and rows else None
        next_cursor = encode_cursor({
            "s": status, "f": iso(params["since"]), "t": iso(params["until"]),
            "g": _tag_key(params.get("tag")), "a": iso(last.scheduled_at), "i": str(last.id),
        }) if last else None
        labels = post_labels.labels_of(db, [sp.post_id for sp in rows])
        from app.services.posts.published import platform_deleted_ids

        gone = platform_deleted_ids(db, [sp.id for sp in rows if sp.status == "published"])
        replaced = superseded_ids(db, rows)
        items = []
        for sp in rows:
            # Merged, each row names its own account (``calendar_ops.stamp``).
            item = _scheduled_item(sp, None, with_account=False, deleted=sp.id in gone,
                                   superseded=sp.id in replaced)
            if merged:
                item["connection_id"] = str(sp.social_connection_id)
            if labels.get(sp.post_id):
                item["labels"] = [label.name for label in labels[sp.post_id]]
            items.append(item)
        body = page_envelope(items, has_more=has_more, next_cursor=next_cursor)
        # One account: the envelope names it once (with its avatar, for a
        # card). Merged: ``accounts`` lists them. Either way each row carries
        # its account and card facts (``calendar_ops``).
        if merged:
            from app.mcp.default_account import account_ref

            body["accounts"] = [account_ref(account) for account in scoped]
        else:
            body["account"] = _account_ref(scoped[0], handles)
        from app.mcp import calendar_ops

        if params.get("include") and cursor is None:
            calendar_ops.add_included(caller, params, scoped, body)
        if (not items and cursor is None and status in ("active", "all")
                and "drafts" not in (params.get("include") or ()) and calendar_ops.drafts_wait(caller, params, scoped)):
            body["drafts_not_queued"] = True
        calendar_ops.stamp(db, body["items"], scoped)
        calendar_ops.stamp_included(db, body, scoped)
        if params["period"] is not None:
            body["period"] = params["period"]
            upcoming = _next_post_at(db, user.id, list(handles), params, body)
            if upcoming is not None:
                body["next_post_at"] = iso(upcoming)
        if status in ("published", "all") and cursor is None:
            body["note"] = PUBLISH_NOW_NOTE
            body["hint_id"] = "publish_now_not_listed"
        if status == "failed" and cursor is None:
            failed_now = _publish_now_failures(
                db, user.id, scoped, merged, params["since"], params["until"], params.get("tag"))
            if failed_now:
                body["publish_now_failed"] = failed_now
        from app.mcp import credit_holds

        held = credit_holds.still_held(db, rows)
        credit_holds.mark(body["items"], held)
        body.update(credit_holds.answer(credit_holds.deliveries(db, held), user))
        from app.mcp import credit_outlook

        credit_outlook.add(db, user, body, check=cursor is None and status in ("active", "all"))
        return localize(body, user)
    finally:
        db.close()


#: Most failed Publish now deliveries one ``failed`` page names.
PUBLISH_NOW_FAILED_CAP = 50


def _publish_now_failures(db, user_id, scoped, merged: bool, since=None, until=None, tag=None) -> list[dict]:
    """The listed accounts' failed Publish now deliveries still waiting on the user, newest
    first: the "failed publishes" badge's and the web's Failed tab's rule
    (``delivery_supersede.live_task_failure_clause``). A Publish now has no
    schedule row, so the ``failed`` page names them apart: ``id`` reads with
    ``get_publish_status``; a retry is a new Publish now of the post. The page's own
    filters hold here too: its accounts, ``since``/``until`` on the attempt, and
    ``tag`` (a label the user lacks matches nothing), each item with its labels."""
    from sqlalchemy import and_

    from app.services import post_labels

    label_id = None
    if tag:
        label_id = post_labels.label_id_for_name(db, user_id, tag)
        if label_id is None:
            return []

    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.services.delivery_supersede import live_task_failure_clause, task_attempted_at
    from app.services.posts import not_a_reply

    attempted = task_attempted_at()
    query = (
        db.query(PublishTask)
        .join(Post, and_(Post.id == PublishTask.post_id, Post.user_id == PublishTask.user_id))
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.social_connection_id.in_([account.id for account in scoped]),
            Post.status != "session_shadow",
            not_a_reply(),
            live_task_failure_clause(),
        )
    )
    if since is not None:
        query = query.filter(attempted >= since)
    if until is not None:
        query = query.filter(attempted < until)
    if label_id is not None:
        query = query.filter(post_labels.carries_label(PublishTask.post_id, label_id))
    tasks = query.order_by(attempted.desc(), PublishTask.id.desc()).limit(PUBLISH_NOW_FAILED_CAP).all()
    labels = post_labels.labels_of(db, [task.post_id for task in tasks])
    out = []
    for task in tasks:
        item = {"id": str(task.id), "post_id": str(task.post_id), "platform": task.platform,
                "failed_at": iso(task.attempted_at or task.created_at), "status": "failed"}
        if merged:
            item["connection_id"] = str(task.social_connection_id)
        if labels.get(task.post_id):
            item["labels"] = [label.name for label in labels[task.post_id]]
        last_error = public_delivery_error(task.failure_code, task.last_error, "failed", task.media_reason)
        if last_error is not None:
            item["last_error"] = last_error
        out.append(item)
    return out


def _account_ref(account, handles: dict) -> dict:
    ref = {"id": str(account.id), "platform": account.platform, "handle": handles.get(account.id)}
    if account.platform_avatar_url:
        ref["avatar_url"] = account.platform_avatar_url
    return ref


def _tag_key(tag: Optional[str]) -> Optional[str]:
    return tag.strip().lower() if tag else None


def decode_scheduled_cursor(
    cursor: Optional[str], status: str, since=None, until=None, tag=None
):
    """``(scheduled_at, id)`` out of an opaque cursor, or ``None``.

    The cursor carries the ``status`` it was issued for, because the four lists
    do not share one ordering: an ``active`` cursor (ascending) replayed against
    ``all`` (descending) would silently skip or repeat rows. A cursor from
    another status — or one issued before it carried a status — is refused.
    """
    payload = decode_cursor(cursor)
    if not payload:
        return None
    if (payload.get("s") != status or payload.get("f") != iso(since)
            or payload.get("t") != iso(until) or payload.get("g") != _tag_key(tag)):
        raise bad_cursor()
    raw_at, raw_id = payload.get("a"), payload.get("i")
    if not isinstance(raw_at, str) or not isinstance(raw_id, str):
        raise bad_cursor()
    try:
        at = datetime.fromisoformat(raw_at)
        row_id = UUID(raw_id)
    except (TypeError, ValueError):
        raise bad_cursor()
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at, row_id


def run_get_status(caller, task_id: UUID) -> dict:
    db = _session()
    try:
        from app.mcp.drafts_ops import caller_user

        user = caller_user(db, caller)
        from app.models.publish_task import PublishTask
        from app.models.scheduled_post import ScheduledPost

        # Authorize the target before reading errors, media counts or permalinks.
        row = db.query(PublishTask).filter(
            PublishTask.id == task_id, PublishTask.user_id == user.id
        ).first()
        if row is None:
            row = db.query(ScheduledPost).options(
                lazyload(ScheduledPost.social_connection)
            ).filter(
                ScheduledPost.id == task_id, ScheduledPost.user_id == user.id
            ).first()
        if row is None:
            raise McpFailure(
                "Delivery not found.", code="not_found",
                **wrong_kind_fields(db, user.id, task_id, "task_id"),
            )
        conn = None
        if row.social_connection_id is None:
            # The account was disconnected AFTER this delivery. Only a
            # `PublishTask` can reach here: its FK is `SET NULL` because the row
            # is the per-cycle publish meter and must outlive the connection
            # (``models/publish_task.py``), while ``scheduled_posts`` cascades
            # and leaves nothing behind. The row is the user's own history and
            # carries the ``platform`` it went out on, so the platform scope is
            # read from there rather than refused — "what happened to the post I
            # published?" has to stay answerable after a disconnect, and the
            # ownership filter above is what protects it.
            if getattr(row, "platform", None) not in owned_platforms(db, user.id):
                raise McpFailure("Delivery not found.", code="not_found")
        else:
            # An account on a paused network the owner may otherwise use is
            # theirs: its delivery reads as any other.
            conn = paused_owned_connection(db, user.id, row.social_connection_id)
            if conn is not None:
                from app.mcp import identity

                identity.noted(conn)
            else:
                try:
                    conn = publish_connection_by_id(db, caller, row.social_connection_id)
                except McpFailure as exc:
                    raise McpFailure("Delivery not found.", code="not_found") from exc
        # The row and the connection are both already loaded and both already
        # authorised above — hand them over instead of letting the service read
        # the same two rows a second time.
        body = delivery_status(db, user, task_id, row=row, conn=conn)
        if body is None:
            raise McpFailure(
                "No publish or schedule with that id belongs to this account.",
                code="not_found",
            )
        if delivery_superseded(db, row):  # before the reconnect read (``mcp/superseded``)
            body["superseded"] = True
        if body.get("delivery_note"):  # it went out, but not all of it: say what the user should know
            from app.mcp.publish_outcome import DELIVERY_NOTES

            body["note"] = DELIVERY_NOTES.get(body["delivery_note"])
        # Only the user can fix a dead token: the link and what to click —
        # on the connection's state OR a row that failed on the token
        # (`reconnect.reconnect_for_delivery`). `publish_outcome` reads its
        # answer through here, so both tools say the same thing.
        body.update(reconnect_for_delivery(body))
        if body.get("kind") == "schedule" and isinstance(row, ScheduledPost):
            from app.mcp import credit_holds

            held = credit_holds.still_held(db, [row])
            body.update(credit_holds.answer(credit_holds.deliveries(db, held), user, one_delivery=True))
        return localize(body, user)
    finally:
        db.close()


__all__ = [
    "decode_scheduled_cursor",
    "run_cancel",
    "run_get_status",
    "run_list_scheduled",
]
