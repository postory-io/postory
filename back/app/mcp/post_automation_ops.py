"""What ``set_repeat`` and ``set_auto_plug`` DO — a post's repeat and its Auto-plug
(the composer's Repeat and Auto-plug).

The DB half of ``tools_post_automation.py``; ``PUT|DELETE
/api/v1/drafts/{post_id}/repeat`` and ``PUT …/auto-plug`` run the same
operations. Both are the app's own engines: the repeat
``services/posts/repeat.set_repeat`` / ``clear_repeat``, the plug
``plugs.config.apply_plug_fields`` + ``check_plug`` (a post not yet out) or
``plugs.runs.save_plug`` (one whose runs watch), the post locked FOR UPDATE.
What either sets remembers the caller's grant (``posts.repeat_mcp_grant_id``,
``plug_mcp_grant_id``), so revoking that grant stops it
(``publish/mcp_cancel.cancel_grant_deliveries``).

A plug that can never run is refused, never answered as set: a reply post (the
app offers none), a post that went out with no plug and has nothing left to
send, a post whose every account is a ghost or on a network that takes neither
action. Where only some accounts run it, ``auto_plug.accounts`` says which.

:func:`repeat_block` and :func:`auto_plug_block` are ``get_draft``'s read of
the same state.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from app.mcp import identity
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

#: ``set_repeat``'s ``interval`` values: the app's five, and ``off``.
OFF = "off"

#: The plug refused because no delivery of the post could run it (``reason``
#: names why: ``reply_post``, ``already_sent``, ``no_account``).
PLUG_UNAVAILABLE = "auto_plug_unavailable"

_X_DUPLICATE_TEXT = (
    "X refuses a post identical to a recent one from the same account, so a copy on X may be refused."
)

_REPEAT_PAUSED_TEXT = (
    "The repeat is set but paused: its latest copy (`paused_by_post_id`) is a draft that is not scheduled. "
    "Schedule, archive or delete that draft and the next copies follow."
)


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).isoformat()


def _local(user, value) -> Optional[str]:
    from app.mcp.user_time import local_iso, zone_of

    return local_iso(value, zone_of(user)[1]) if value is not None else None


# --------------------------------------------------------------------------- #
# repeat
# --------------------------------------------------------------------------- #
def _repeat_body(user, state) -> dict:
    body = {
        "interval": state.interval,
        "until": _iso(state.until),
        "until_local": _local(user, state.until),
        "next_occurrence_at": _iso(state.next_occurrence_at),
        "next_occurrence_at_local": _local(user, state.next_occurrence_at),
        "source_post_id": str(state.source_post_id) if state.source_post_id else None,
        "paused_by_post_id": str(state.paused_by_post_id) if state.paused_by_post_id else None,
    }
    if state.warnings:
        body["warnings"] = [
            {"code": w.code, "connection_ids": [str(c) for c in w.connection_ids], "message": _X_DUPLICATE_TEXT}
            for w in state.warnings
        ]
    return body


def repeat_block(db, user, post) -> Optional[dict]:
    """``get_draft``'s ``repeat``: only when the post repeats or is a copy of a series."""
    if post.repeat_interval is None and post.repeat_source_id is None:
        return None
    from app.services.posts import repeat

    return _repeat_body(user, repeat.repeat_state(db, user, post.id))


#: What the post's Publish-now deliveries (``publish_tasks``) say, decided by
#: their status, never by a row existing: one still queued or sending →
#: in progress (its task id); else one that succeeded → sent; else (failed, or
#: none) → nothing went out by Publish now.
DIRECT_IN_PROGRESS = "in_progress"
DIRECT_SENT = "sent"


def _publish_now_state(db, post) -> tuple[Optional[str], Optional[str]]:
    """``(state, task_id)`` of the post's Publish-now deliveries: in progress
    first (a ``pending`` or ``publishing`` task, parts out or none: not
    finished), then sent (a ``success`` task), else ``(None, None)``. The
    repeat engine starts a series only from a scheduled delivery (its
    ``scheduled_posts`` rows), as the composer offers Repeat only there."""
    from app.models.publish_task import PublishTask
    from app.services.publish.direct import ACTIVE_TASK_STATUSES

    rows = db.query(PublishTask.id, PublishTask.status).filter(PublishTask.post_id == post.id).all()
    active = sorted(str(task_id) for task_id, status in rows if status in ACTIVE_TASK_STATUSES)
    if active:
        return DIRECT_IN_PROGRESS, active[0]
    if any(status == "success" for _id, status in rows):
        return DIRECT_SENT, None
    return None, None


#: Our ``message`` when an account gate refuses (REST: ``v1_rest_text``).
ACCOUNT_GATE_MESSAGE = (
    "This post is not scheduled yet, and schedule_draft would refuse it for this account (issues): a repeat "
    "starts from a scheduled delivery. Once the account is fixed, call set_repeat again."
)


def _account_gate_refusal(db, user, post, targets) -> Optional[McpFailure]:
    """``schedule_draft``'s own ``preflight_failed`` for the accounts it would
    queue, when the schedule path's account gates refuse any of them — every
    account asked at once (``schedule_ops.account_issues``: ``preflight``'s
    gates run alone, read-only) and answered by the same body builder
    (``schedule_ops.preflight_refusal``: issues, remedy, ``reconnect_url``).
    ``connection_id``/``account`` name the first refused account; two or more
    refused add ``accounts`` (each one's issues). None when every one passes."""
    from app.mcp.default_account import label
    from app.mcp.errors import public_issues
    from app.mcp.schedule_ops import account_issues, preflight_refusal

    refused = [(target, issues) for target in targets if (issues := account_issues(db, user, post, target))]
    if not refused:
        return None
    first = refused[0][0]
    refusal = preflight_refusal(
        [issue for _target, issues in refused for issue in issues], ACCOUNT_GATE_MESSAGE,
        message_id="account_gate_then_repeat", post_id=str(post.id), connection_id=str(first.id),
        account=label(first),
    )
    if len(refused) > 1:
        refusal.fields["accounts"] = [
            {"connection_id": str(target.id), "account": label(target),
             "issues": public_issues(issues)}
            for target, issues in refused
        ]
    return refusal


def _not_scheduled_refusal(db, caller, user, post) -> McpFailure:
    """What a post with no scheduled delivery is told: the next call named is
    one the server takes, decided by the guards that call meets — each asked
    in its own home, never a copy of its list.

    The boundary: this answers the POST STATE (an archived draft that
    never went out), LIVE PARTS (an account with thread parts out), a DELIVERY
    IN FLIGHT (a Publish now still going), the ACCOUNT CHOICE
    (``publish_ops.post_and_target``: ``no_account``,
    ``account_choice_required``, …) and the ACCOUNT GATES of the schedule path
    (``preflight``'s issues on ``connection_id``: network paused, suspended,
    unsupported platform, reauth, needs reconnect, …; see
    :func:`_account_gate_refusal`). The call's own inputs and the refusals of
    the content at send — time, text length, media and network content rules,
    credits, burst limits, the scheduled-post quota — are ``schedule_draft``'s
    to say when it is called; pointing there is correct.

    In order: an archived draft that never went out → ``draft_archived``
    (restore it), whatever its accounts; a Publish now still going → poll it;
    an account with live thread parts → ``partial_delivery`` (resume it in
    Postory); sent by Publish now → the account gates of the accounts its copy
    would be queued to, else duplicate it (``duplicate_draft`` is open to every
    post that reaches here); the account choice's refusal; what
    ``require_schedulable`` refuses for an account; the account gates; else
    schedule it."""
    from app.mcp import draft_accounts, publish_guards
    from app.mcp.accounts import ACCOUNT_CHOICE_CODE, CHOICE_ASK
    from app.mcp.default_account import label
    from app.mcp.publish_ops import post_and_target
    from app.services.networks.capability_gate import capability_refusal
    from app.services.posts import repeat

    archived = publish_guards.draft_archived_refusal(db, post)
    if archived is not None:
        archived.fields = {"post_id": str(post.id), **archived.fields}
        return archived
    direct, task_id = _publish_now_state(db, post)
    if direct == DIRECT_IN_PROGRESS:
        return McpFailure(
            "This post is being published by Publish now and has not finished: a repeat starts only from a "
            "scheduled delivery.",
            code="conflict", task_id=task_id, post_id=str(post.id),
            hint="Poll get_publish_status with that task_id; once it has ended, call set_repeat again for "
            "what to do next.",
            hint_id="poll_task_then_repeat",
        )
    # The accounts `schedule_draft` (no connection_id) would queue, chosen as it chooses them.
    choice = None
    try:
        _post, target = post_and_target(db, caller, user, post.id, None)
        several = draft_accounts.current_targets(db, post) if draft_accounts.is_multi(post) else []
        targets = several if len(several) >= 2 else [target]  # as schedule_draft_accounts
    except McpFailure as refusal:
        choice, targets = refusal, draft_accounts.current_targets(db, post)

    def _for(target, refusal: McpFailure) -> McpFailure:
        refusal.fields = {"post_id": str(post.id), "connection_id": str(target.id),
                          "account": label(target), **refusal.fields}
        return refusal

    for target in targets:
        try:
            publish_guards.require_no_partial_delivery(db, post, target)
        except McpFailure as refusal:
            return _for(target, refusal)
    # Scheduling it, or a copy of it, there would only refuse the repeat.
    for target in targets if direct == DIRECT_SENT or choice is None else ():
        if not repeat.takes_repeat(target.platform):
            refusal = capability_refusal(target, "repeat")
            return McpFailure(f"{refusal.detail}: this post goes there.", code=refusal.code,
                              post_id=str(post.id), **refusal.fields)
    if direct == DIRECT_SENT:
        gated = _account_gate_refusal(db, user, post, targets) if choice is None else None
        if gated is not None:
            return gated
        return McpFailure(
            "This post was sent by Publish now: a repeat starts only from a scheduled delivery.",
            code="conflict", post_id=str(post.id),
            hint="duplicate_draft copies it (draft.id); schedule_draft queues the copy; then set_repeat on it.",
            hint_id="duplicate_then_repeat",
        )
    if choice is not None:
        choice.fields = {"post_id": str(post.id), **choice.fields}
        if choice.code == ACCOUNT_CHOICE_CODE:
            # Its shared hint says "pass its connection_id": set_repeat takes none.
            choice.fields.update(
                hint=f"{CHOICE_ASK}; set_default_account makes the pick the default, or schedule_draft with its "
                "connection_id queues the post there; then call set_repeat again.",
                hint_id="account_choice_then_repeat",
            )
        elif choice.code == "account_gone":  # as above; a default does not revive the draft's account
            choice.fields.update(
                hint=f"{CHOICE_ASK}; schedule_draft with its connection_id queues the post there; then call "
                "set_repeat again.",
                hint_id="account_gone_then_repeat",
            )
        return choice
    for target in targets:
        try:
            publish_guards.require_schedulable(db, post, target)
        except McpFailure as refusal:
            return _for(target, refusal)
    gated = _account_gate_refusal(db, user, post, targets)
    if gated is not None:
        return gated
    return McpFailure(
        "This post is not scheduled yet: a repeat starts from its scheduled delivery time.",
        code="conflict", post_id=str(post.id), hint="schedule_draft queues it; then set the repeat.",
        hint_id="schedule_then_repeat",
    )


def _repeat_refusal(db, caller, user, post, exc) -> McpFailure:
    """The engine's coded refusal (``repeat.*`` codes) in our codes, its facts kept."""
    from app.services.posts import repeat

    code, fields = getattr(exc, "code", None), getattr(exc, "fields", None) or {}
    from app.services.networks.capability_gate import CAPABILITY_UNSUPPORTED

    if code == repeat.SERIES_COPY:
        return McpFailure(
            "This post is one copy of a repeating series; the repeat is set on its original post.",
            code="conflict", source_post_id=fields.get("source_post_id"),
        )
    if code == repeat.REPLY_POST:
        return McpFailure("A reply cannot repeat.", code="conflict")
    if code == repeat.NOT_SCHEDULED:
        return _not_scheduled_refusal(db, caller, user, post)
    if code == repeat.UNTIL_PAST:
        return McpFailure("`until` must be in the future.", code="invalid_argument", field="until")
    if code == repeat.UNTIL_BEFORE_FIRST:
        return McpFailure(
            "The repeat would end before its first copy.",
            code=repeat.UNTIL_BEFORE_FIRST, field="until", first_occurrence_at=fields.get("first_occurrence_at"),
        )
    if code == CAPABILITY_UNSUPPORTED:
        return McpFailure(f"{exc.detail}: this post has a delivery there.", code=code, **fields)
    return McpFailure(str(getattr(exc, "detail", exc)), code="conflict")


def _hold_caller_grant(db, user, caller) -> None:
    """Share-lock the caller's grant before the post (a revoke's own order:
    the grant, then the posts) and refuse when it was disconnected or lost its
    publish scope since the call was verified: a repeat or plug is never made
    an app's after that app's stop ran, where nothing would ever undo it. Its
    stop waits for this transaction otherwise, then undoes what it wrote."""
    from app.services.publish.mcp_authorization import grant_stopped, hold_grant

    grant_id = getattr(caller, "grant_id", None)
    if grant_id is None:
        return
    hold_grant(db, user_id=user.id, grant_id=grant_id)
    if grant_stopped(db, user_id=user.id, grant_id=grant_id):
        db.rollback()
        raise McpFailure(
            "This app or API key was disconnected or lost its publish permission while the call ran; nothing was set.",
            code="app_disconnected",
        )


def set_repeat(caller, post_id: UUID, interval: str, until: Optional[datetime]) -> dict:
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.drafts_ops import require_visible
    from app.mcp.id_kinds import raise_post_not_found
    from app.services import posts as posts_service
    from app.services.coded_http_error import CodedHTTPException
    from app.services.posts import repeat

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        _hold_caller_grant(db, user, caller)
        try:
            post, connection = posts_service.get_post(db, user, post_id, for_update=True)
        except HTTPException as exc:  # a delivery id? say so (id_kinds)
            raise_post_not_found(db, user.id, post_id, exc)
        identity.noted(connection)
        require_visible(post, write=True)
        if interval == OFF:
            if until is not None:
                raise McpFailure("`until` is only for a repeating interval.", code="invalid_argument", field="until")
            state = repeat.clear_repeat(db, user, post.id)
            message = "The post no longer repeats; copies already made stay."
        else:
            try:
                state = repeat.set_repeat(db, user, post.id, interval, until, grant_id=caller.grant_id)
            except CodedHTTPException as exc:
                db.rollback()
                raise _repeat_refusal(db, caller, user, post, exc) from None
            message = "The post repeats." if state.paused_by_post_id is None else _REPEAT_PAUSED_TEXT
        return {"post_id": str(post.id), "repeat": _repeat_body(user, state), "message": message}
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Auto-plug
# --------------------------------------------------------------------------- #
def _runs(db, post) -> list:
    from app.models.post_plug_run import PostPlugRun

    return db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).order_by(PostPlugRun.started_at.desc()).all()


def _accounts(db, post, runs) -> list[dict]:
    """Per account of the post, whether its delivery runs the plug, and why not.

    ``runs``: a run watches it, or a delivery still to go out (a draft's
    account, a queued auto-publish) will start one. Else ``reason``:
    ``network`` (its network takes neither action set), ``ghost``,
    ``reminder`` (posted by hand), ``already_sent`` (went out without a plug),
    ``not_scheduled`` (no delivery of this post is queued for it)."""
    from app.mcp.default_account import label
    from app.models.post_plug_run import WATCHING
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection
    from app.services.plugs import config
    from app.services.posts.comment import _post_connections
    from app.services.posts.published import load_published_deliveries
    from app.services.publish.direct import ACTIVE_TASK_STATUSES
    from app.services.publish.schedule import ACTIVE_DELIVERY_STATUSES

    live: dict = {}
    for cid, mode in db.query(ScheduledPost.social_connection_id, ScheduledPost.mode).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
    ):
        live[cid] = "auto" if mode == "auto" or live.get(cid) == "auto" else mode
    for (cid,) in db.query(PublishTask.social_connection_id).filter(
        PublishTask.post_id == post.id, PublishTask.status.in_(ACTIVE_TASK_STATUSES),
    ):
        live[cid] = "auto"
    sent = {d.social_connection_id for d in load_published_deliveries(db, post.user_id, [post.id]).get(post.id, [])}
    watching = {run.social_connection_id for run in runs if run.status == WATCHING}
    connections = {c.id: c for c in _post_connections(db, post)}
    missing = (set(live) | sent | {run.social_connection_id for run in runs}) - set(connections)
    if missing:
        connections.update({c.id: c for c in db.query(SocialConnection).filter(
            SocialConnection.user_id == post.user_id, SocialConnection.id.in_(list(missing)),
        )})
    out = []
    for cid, conn in connections.items():
        reason = None
        if cid in watching:
            pass
        elif not any(config.actions_for(post, conn.platform)):
            reason = "network"
        elif config.excluded(post, conn):
            reason = "ghost"
        elif cid in live:
            reason = None if live[cid] == "auto" else "reminder"
        elif cid in sent:
            reason = "already_sent"
        elif post.status != "draft":
            reason = "not_scheduled"
        entry = {"connection_id": str(cid), "label": label(conn),
                 "runs": reason is None}
        if reason:
            entry["reason"] = reason
        out.append(entry)
    return out


def _run_rows(runs, post) -> list[dict]:
    from app.services.plugs.runs import summary

    rows = []
    for run in runs:
        s = summary(run, post)
        rows.append({
            "connection_id": str(s["social_connection_id"]), "platform": s["platform"],
            "delivery_id": str(s["delivery_id"]), "status": s["status"], "likes": s["likes"],
            "deadline_at": _iso(s["deadline_at"]), "reply_status": s["reply_status"],
            "reply_url": s["reply_url"], "repost_status": s["repost_status"],
            **({"reason": s["reason"]} if s["reason"] else {}),
        })
    return rows


def _plug_body(db, post, runs) -> Optional[dict]:
    from app.services.plugs import config

    if post.plug_min_likes is None and not runs:
        return None
    body = {
        "min_likes": post.plug_min_likes,
        "window_minutes": config.window_minutes(post) if post.plug_min_likes is not None else None,
        "reply": post.plug_reply or "",
        "repost": bool(post.plug_repost),
    }
    if post.plug_min_likes is not None:
        body["accounts"] = _accounts(db, post, runs)
    if runs:
        body["runs"] = _run_rows(runs, post)
    return body


def auto_plug_block(db, post) -> Optional[dict]:
    """``get_draft``'s ``auto_plug``: only when one is set or the post has runs."""
    if post.plug_min_likes is None and post.status not in ("published", "scheduled"):
        return None
    return _plug_body(db, post, _runs(db, post))


def _plug_input(post, changes: dict):
    """The sent values as the app's ``AutoPlugInput`` takes them (only those sent)."""
    from pydantic import ValidationError

    from app.mcp.publish_settings_ops import _invalid
    from app.schemas.auto_plug import AutoPlugInput

    sent = {k: v for k, v in changes.items() if v is not None}
    if not sent:
        raise McpFailure("Nothing to change: send at least one field.", code="invalid_argument")
    if "min_likes" not in sent and post.plug_min_likes is None:
        raise McpFailure("This post has no Auto-plug: `min_likes` sets one.", code="invalid_argument",
                         field="min_likes")
    data = {}
    if "min_likes" in sent:
        data["plug_min_likes"] = sent["min_likes"] or None  # 0 removes the plug
    if "window_minutes" in sent:
        data["plug_window_minutes"] = sent["window_minutes"]
    if "reply" in sent:
        data["plug_reply"] = sent["reply"]
    if "repost" in sent:
        data["plug_repost"] = sent["repost"]
    try:
        return AutoPlugInput(**data)
    except ValidationError as exc:
        raise _invalid(exc) from None


def _goes_out_again(db, post) -> bool:
    """A delivery of the post is still to go out (a live scheduled row or an
    active Publish now): it starts a run of its own, so a plug still applies."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish.direct import ACTIVE_TASK_STATUSES
    from app.services.publish.schedule import ACTIVE_DELIVERY_STATUSES

    return db.query(ScheduledPost.id).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
    ).first() is not None or db.query(PublishTask.id).filter(
        PublishTask.post_id == post.id, PublishTask.status.in_(ACTIVE_TASK_STATUSES),
    ).first() is not None


def _never_runs(message: str, reason: str, **fields) -> McpFailure:
    return McpFailure(message, code=PLUG_UNAVAILABLE, reason=reason, **fields)


def set_auto_plug(caller, post_id: UUID, changes: dict) -> dict:
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.drafts_ops import require_visible
    from app.mcp.id_kinds import raise_post_not_found
    from app.services import posts as posts_service
    from app.services.plugs import config
    from app.models.post_plug_run import WATCHING
    from app.services.plugs.runs import save_plug

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        _hold_caller_grant(db, user, caller)
        try:
            post, connection = posts_service.get_post(db, user, post_id, for_update=True)
        except HTTPException as exc:  # a delivery id? say so (id_kinds)
            raise_post_not_found(db, user.id, post_id, exc)
        identity.noted(connection)
        require_visible(post, write=True)
        if post.reply_to_platform_post_id:
            raise _never_runs("A reply post takes no Auto-plug.", "reply_post")
        if post.status == "archived":
            raise McpFailure("This post is archived.", code="conflict",
                             hint="restore_draft makes it a draft again.", hint_id="restore_archived")
        data = _plug_input(post, changes)
        runs = _runs(db, post)
        removing = data.plug_min_likes is None and "plug_min_likes" in data.model_fields_set
        # By the runs' status, never by a run existing: one still watching →
        # the app's own save of a sent post (its watching runs follow at once);
        # every run settled and no delivery left to go out → that save's 409
        # auto_plug_settled; else (no run yet, or a delivery still queued to
        # start one) → the composer's save, as for a post not yet out.
        watching = any(run.status == WATCHING for run in runs)
        if watching or (runs and not _goes_out_again(db, post)):
            save_plug(db, post, data, grant_id=caller.grant_id)
        else:
            config.apply_plug_fields(post, data, user=user, grant_id=caller.grant_id)
            config.check_plug(db, post, user.id)
            if config.plug_active(post):
                accounts = _accounts(db, post, runs)
                if not any(a["runs"] for a in accounts):
                    db.rollback()
                    if any(a.get("reason") == "already_sent" for a in accounts):
                        raise _never_runs(
                            "This post went out without an Auto-plug and has nothing left to send, so a plug "
                            "would never run.", "already_sent", accounts=accounts,
                        )
                    raise _never_runs("No account of this post would run this Auto-plug.", "no_account",
                                      accounts=accounts)
            db.commit()
        db.refresh(post)
        plug = _plug_body(db, post, _runs(db, post))
        if removing or not config.plug_active(post):
            message = "The Auto-plug was removed."
        else:
            message = "The Auto-plug is set."
        return {"post_id": str(post.id), "auto_plug": plug, "message": message}
    finally:
        db.close()


__all__ = ["auto_plug_block", "repeat_block", "set_auto_plug", "set_repeat"]
