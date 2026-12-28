"""What ``bulk_deliveries`` DOES — up to 10 schedules, re-times or cancels in
one call, and the several-account half of ``schedule_draft``.

**One call, no confirmation**: every action
here queues, moves or stops a delivery inside Postory; nothing leaves before
its time, and the calendar shows and undoes all of it.

Each call **checks every item first, then applies those that pass**; one
refused item never blocks the rest, and each answers on its own line — but a
``"next_slot"`` item on an account whose posting slots are off refuses the whole
call with ``slots_off`` (nothing queued):

* ``schedule`` (``{post_id, scheduled_at}``; ``scheduled_at: "next_slot"``
  takes the account's next free posting slot after the batch's earlier
  items, decided again under the account lock when it is queued) — the horizon,
  ``publish_guards.require_schedulable``, the preflight, and the per-account
  pace **with the batch's earlier items counted too**, so ten posts one minute
  apart are refused item by item. A draft with several accounts and no batch
  ``connection_id`` is one delivery per account
  (``draft_accounts.expand_deliveries``, inside the 10). The items that pass
  are queued by ``schedule_ops.schedule_one`` (pace decided again under the
  account lock, PUBLISH charged per delivery created);
* ``reschedule`` (``{scheduled_post_id, scheduled_at}``) — ``reschedule_ops``:
  moves a pending auto delivery in place, free, keeping its approved copy and
  price; the batch is paced as one set and written in one commit;
* ``cancel`` (``{scheduled_post_id, return_to_draft}``) — ``delivery_ops.run_cancel``,
  DELETE charged per cancel attempted.

A cancel or reschedule batch acts on one account. A spent per-user bucket
(``rate_limited``) stops the rest of the batch; a pace refusal is that item's.

**Credits are checked for the whole schedule batch**: the
preflight checks one delivery against the balance and publishing is charged at
delivery, so a batch costing more than the balance would fail hours later, out
of the chat. Such a batch is refused as a whole with ``credit_limit``
(``credits_needed``, ``credits_available``, ``affordable``, ``buy_url``;
nothing queued), as the web's fan-out does (``schedule.py``, ``batch.py``).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import lazyload

from app.edition_text import sold
from app.mcp import (
    credit_outlook, delivery_ops, draft_accounts, pace_ops, plan_end, publish_guards, reschedule_ops, schedule_ops,
)
from app.mcp.bulk_drafts_ops import MAX_ITEMS, _refusals
from app.mcp.errors import McpFailure, RateLimited, error_body
from app.mcp.gates import require_publisher
from app.mcp.publish_ops import post_and_target
from app.mcp.publish_preview import _credits
from app.mcp.ratelimit import RateClass, take
from app.mcp.user_time import localize
from app.services.publish import pacing, reply_pacing

ACTIONS = ("schedule", "cancel", "reschedule")

_SCHEDULED = "Each ok item is queued: Postory publishes it at its time and notifies the user"
_CANCELLED = "A cancel before then returns the post to a draft."


def scheduled_note(lines: list) -> str:
    """One note per answer, not one per item; it names credits only when a delivery
    it queued costs some (``created_credits``)."""
    charged = sold("; credits are charged when a post that costs them publishes") if created_credits(lines) else ""
    return f"{_SCHEDULED}{charged}. {_CANCELLED}"


#: A reply is never SCHEDULED in a batch: `answer_replies` sends replies (the
#: user reads who they answer first). `reschedule` and `cancel` of an
#: already-queued reply stay allowed. The CODE is unchanged
#: (`reply_one_at_a_time`) — clients key off it.
_REPLY_SOLO = "A reply is sent with `answer_replies`, not scheduled in a batch."


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def require_batch_credits(db, user, prices: list, *, outcome: str = "Nothing was scheduled.") -> None:
    """Refuse deliveries whose total price is more than the balance.

    ``prices`` are the net-new deliveries' prices from their own preflights
    (``publish_credits.publication_price``, counted together by ``request_total``).
    No-op where publishing is free or limits are off, as ``require_publish_credits``
    is; past a trial's posts on X it is ``TrialLimit``.
    """
    from app.mcp.links import buy_url, credits_way, purchase_links_allowed
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available, request_total

    if not prices or not enforcement_active(user):
        return
    needed = round(request_total(db, user, prices), 2)
    if needed <= 0:
        return
    available = publish_credits_available(db, user)
    if available >= needed:
        return
    affordable = 0
    for count in range(len(prices) - 1, 0, -1):
        if request_total(db, user, prices[:count]) <= available:
            affordable = count
            break
    have = round(available, 2)
    raise McpFailure(
        f"These {len(prices)} deliveries cost {needed:g} credits and this Postory "
        f"account has {have:g} — enough for {affordable}. {outcome} "
        + (
            f"They fit once the user {credits_way(user)} at buy_url"
            + (f"; or schedule {affordable} of them." if affordable else ".")
            if purchase_links_allowed()
            else (f"Schedule at most {affordable} of them." if affordable else "")
        ),
        code="credit_limit",
        credits_needed=needed, credits_available=have,
        affordable=affordable, buy_url=buy_url(),
    )


def _instant(post, at, text: str) -> pacing.Instant:
    """This batch's own not-yet-queued delivery, on the lane ``post`` is on
    (``pace_ops.require_pace_for``'s test): a reply built as a bare
    ``pacing.Instant`` would be invisible to the reply floor."""
    if getattr(post, "reply_to_platform_post_id", None):
        return reply_pacing.reply_instant(at, post.id, text)
    return pacing.Instant(at, post.id, text)


# --------------------------------------------------------------------------- #
# schedule
# --------------------------------------------------------------------------- #
def _check_schedule(db, caller, user, item, connection_id, batch, seen, *, solo) -> dict:
    """One delivery checked as ``schedule_draft`` checks it, the batch's
    earlier items counted in its pace. Raises the refusal, or returns what
    the commit needs — or ``done``, an answer with nothing to queue.

    ``solo`` is ``schedule_draft``'s own several-account call: a reply draft
    may be scheduled there, and an account already queued answers
    ``already_scheduled`` as a one-account call does.
    """
    from app.services.publish import far_bound, live_schedule_for, mcp_time, schedule_for_idempotency_key

    at = item["scheduled_at"]
    post, target = post_and_target(db, caller, user, item["post_id"], connection_id)
    key = item.get("idempotency_key")
    if key is not None and schedule_for_idempotency_key(db, user.id, key) is not None:
        return {"done": schedule_ops.schedule_one(db, caller, user, post, target, at, idempotency_key=key)}
    slot = at == schedule_ops.NEXT_SLOT
    if not slot:
        at = mcp_time(at, far=far_bound(caller))
    if not solo and getattr(post, "reply_to_platform_post_id", None):
        raise McpFailure(_REPLY_SOLO, code="reply_one_at_a_time", message_id="reply_solo")
    if (post.id, target.id) in seen:
        raise McpFailure("This post is already in this batch for that account.", code="invalid_argument")
    again = bool(item.get("allow_republish"))
    publish_guards.require_schedulable(db, post, target, allow_republish=again)
    queued = live_schedule_for(db, post.id, target.id)
    if queued is not None:
        if solo:
            return {"done": schedule_ops.schedule_body(queued, created=False)}
        raise McpFailure(
            "This post already has a delivery queued for that account.",
            code="already_scheduled", scheduled_post_id=str(queued.id),
            hint="bulk_deliveries action reschedule moves it to another time.",
            hint_id="reschedule_existing",
        )
    if slot:
        # The account's next free slot after the batch's earlier items: N posts
        # land in N consecutive slots (``services/publish/queue.py``).
        at = schedule_ops.resolve_slot(db, target, taken=batch[target.id])
    pf = schedule_ops.checked_preflight(db, user, post, target, at)
    texts = pace_ops.pf_texts(pf)
    pace_ops.pace_for(
        caller, db, target, at, post=post, texts=texts,
        exclude_post_id=post.id, extra=batch[target.id],
    )
    batch[target.id].append(_instant(post, at, pacing.normalize_text(texts)))
    seen.add((post.id, target.id))
    # A slot item queues as `next_slot`, not the instant found here: the slot
    # is decided again under the account's pace lock (`schedule_one`), where a
    # concurrent call's delivery and this batch's earlier ones are committed.
    # A given time queues as asked: `schedule_one` settles a late one again and says so.
    return {"post_id": post.id, "connection_id": target.id, "at": item["scheduled_at"],
            "pf": pf, "key": key, "allow_republish": again}


def _commit(db, line: dict, fn, stopped):
    """Run one item's write into ``line``; returns the batch's stop error
    (a spent per-user bucket), or ``stopped`` unchanged."""
    if stopped is not None:
        line.update(ok=False, error=stopped)
        return stopped
    try:
        line.update(fn())
    except _refusals() as exc:
        db.rollback()
        error = error_body(exc)
        line.update(ok=False, error=error)
        # A pace refusal is a RateLimited with its own code: that item only.
        if isinstance(exc, RateLimited) and exc.code == RateLimited.code:
            return error
        return None
    line["ok"] = True
    return None


def _refuse_slots_off(lines: list) -> None:
    """A next-slot item on a slots-off account refuses the whole call, naming
    every such account, before anything is queued (no partial
    queue) — unlike any other item refusal, which is that item's alone."""
    from app.services.publish.queue import SLOTS_OFF

    errors = [line["error"] for line in lines if (line.get("error") or {}).get("code") == SLOTS_OFF]
    if not errors:
        return
    raise McpFailure(
        schedule_ops.SLOTS_OFF_MESSAGE, code=SLOTS_OFF,
        accounts=list(dict.fromkeys(a for e in errors for a in e.get("accounts") or [])),
        connection_ids=list(dict.fromkeys(c for e in errors for c in e.get("connection_ids") or [])),
        hint="Ask the user for a time, or publish now. Nothing was queued.",
    )


def _schedule(db, caller, user, items: list, connection_id, *, solo: bool = False) -> list:
    batch: dict = defaultdict(list)
    seen: set = set()
    lines, pending = [], []
    for index, item in enumerate(items):
        line: dict = {"index": index} if solo else {"index": index, "target_id": str(item["post_id"])}
        if "label" in item:
            line.update(connection_id=str(item["connection_id"]), label=item["label"])
        lines.append(line)
        try:
            checked = _check_schedule(
                db, caller, user, item, item.get("connection_id") or connection_id,
                batch, seen, solo=solo,
            )
        except _refusals() as exc:
            db.rollback()
            line.update(ok=False, error=error_body(exc))
            continue
        if "done" in checked:
            line.update(checked["done"], ok=True)
            continue
        pending.append((line, checked))
    _refuse_slots_off(lines)
    require_batch_credits(db, user, [c["pf"].cost for _, c in pending])
    stopped = None
    for line, checked in pending:
        def queue(checked=checked):
            post, target = post_and_target(db, caller, user, checked["post_id"], checked["connection_id"])
            return schedule_ops.schedule_one(
                db, caller, user, post, target, checked["at"],
                idempotency_key=checked["key"], pf=checked["pf"], allow_republish=checked["allow_republish"],
            )

        stopped = _commit(db, line, queue, stopped)
    for line in lines:
        line.pop("note", None)
    return [_queued_or_refused(line) for line in lines]


#: Not "a new key" for the whole call: in `create_draft` that saves every post again.
_NOT_QUEUED = (
    "This idempotency_key's delivery is no longer queued (its status) and nothing "
    "is queued now; the post is saved. To send it, schedule this post_id with a new key."
)
#: A delivery that went out: never "send it again" (money review: a
#: schedule takes no republish guard, so a second key would post and charge twice).
_PUBLISHED = (
    "This idempotency_key's delivery is already published; nothing new is queued. "
    "Do not schedule it again."
)


def _queued_or_refused(line: dict) -> dict:
    """A retry whose key's delivery is no longer queued (cancelled, kept when
    its client's grant was replaced) queues nothing: its line is a refusal
    with what to do, so an answer and its card count only what is queued
    (was an ok line, counted as scheduled)."""
    from app.services.publish import ACTIVE_DELIVERY_STATUSES

    if not line.get("ok") or line.get("status") in ACTIVE_DELIVERY_STATUSES:
        return line
    kept = {k: line[k] for k in ("index", "target_id", "post_id", "connection_id", "label",
                                 "scheduled_post_id", "status") if k in line}
    message = _PUBLISHED if line.get("status") == "published" else _NOT_QUEUED
    return {**kept, "ok": False, "error": {"code": "conflict", "message": message}}


def schedule_items(db, caller, user, items: list) -> list:
    """Queue deliveries each naming its account and ``label`` (``create_draft``'s
    schedule, ``drafts_batch_ops``): checked and queued as one
    schedule batch, one line per delivery with its ``post_id``."""
    lines = _schedule(db, caller, user, items, None)
    for line, item in zip(lines, items):
        line.pop("index", None)
        line.pop("target_id", None)
        line.setdefault("post_id", str(item["post_id"]))
    return lines


def schedule_draft_accounts(db, caller, user, post, scheduled_at, idempotency_key, *, allow_republish=False):
    """``schedule_draft`` on a draft with several live accounts and no
    ``connection_id``: every account in the one call, answered as
    ``deliveries`` (one entry per account). None when one account is live."""
    targets = draft_accounts.current_targets(db, post)
    if len(targets) < 2:
        return None
    from app.mcp.default_account import label

    items = [{
        "post_id": post.id, "scheduled_at": scheduled_at, "connection_id": target.id,
        "label": label(target),
        "idempotency_key": schedule_ops.account_key(idempotency_key, target.id),
        "allow_republish": allow_republish,
    } for target in targets]
    lines = _schedule(db, caller, user, items, None, solo=True)
    draft_accounts.note(targets)
    for line in lines:
        line.pop("index", None)
    body = {"post_id": str(post.id), "deliveries": lines,
            "all_ok": all(line.get("ok") for line in lines)}
    if any(line.get("ok") for line in lines):
        body["note"] = scheduled_note(lines)
    credits = created_credits(lines)
    if credits:
        body["credits"] = credits
    return credit_outlook.add(db, user, body, check=credit_outlook.queued_any(lines))


def created_credits(lines: list) -> float:
    """What this call queued, priced — read by the activity log. Only
    deliveries it CREATED: a replay or an existing row cost nothing."""
    prices = [line.get("credits") for line in lines if line.get("ok")]
    return _credits(round(sum(p for p in prices if isinstance(p, (int, float))), 2))


# --------------------------------------------------------------------------- #
# reschedule · cancel
# --------------------------------------------------------------------------- #
def _check_cancel(db, caller, user, item, seen, account) -> dict:
    from app.models.scheduled_post import ScheduledPost
    from app.services.publish import ACTIVE_DELIVERY_STATUSES

    missing = McpFailure(delivery_ops._CANCEL_NOT_FOUND, code="not_found", message_id="delivery_not_found")
    # ``social_connection`` is ``selectin`` on the model for the web calendar;
    # the connection comes from ``batch_connection`` instead.
    sp = db.query(ScheduledPost).options(
        lazyload(ScheduledPost.social_connection)
    ).filter(
        ScheduledPost.id == item["scheduled_post_id"], ScheduledPost.user_id == user.id
    ).first()
    if sp is None or sp.id in seen:
        raise missing
    connection = reschedule_ops.batch_connection(db, caller, sp, account, missing)
    if sp.status not in (*ACTIVE_DELIVERY_STATUSES, "failed", "cancelled", "skipped"):
        raise McpFailure(f"This delivery is {sp.status}, so there is nothing to cancel.", code="conflict")
    reschedule_ops.claim_batch_account(account, connection)
    seen.add(sp.id)
    return {"scheduled_post_id": sp.id, "return_to_draft": item["return_to_draft"]}


def _cancel_one(caller, user_id, entry: dict) -> dict:
    # Before the write, as `cancel_scheduled`: a spent bucket leaves the post scheduled.
    take(user_id, RateClass.DELETE)
    return delivery_ops.run_cancel(caller, entry)


def _reschedule(db, caller, user, items: list) -> list:
    """Check every item, then move those that pass as one set."""
    lines = [
        {"index": index, "target_id": str(item["scheduled_post_id"])}
        for index, item in enumerate(items)
    ]
    checked = reschedule_ops.check_batch(db, caller, user, items)
    db.rollback()
    entries = [entry for entry in checked if isinstance(entry, dict)]
    moved = iter(reschedule_ops.apply_batch(db, caller, user, entries))
    for line, outcome in zip(lines, checked):
        if isinstance(outcome, dict):
            outcome = next(moved)
        if isinstance(outcome, dict):
            line.update(outcome, ok=True)
        else:
            line.update(ok=False, error=error_body(outcome))
    return lines


def _cancel(db, caller, user, items: list) -> list:
    """Check every item (one account), then cancel those that pass."""
    seen: set = set()
    account: dict = {}
    lines, pending = [], []
    for index, item in enumerate(items):
        line = {"index": index, "target_id": str(item["scheduled_post_id"])}
        lines.append(line)
        try:
            entry = _check_cancel(db, caller, user, item, seen, account)
        except _refusals() as exc:
            db.rollback()
            line.update(ok=False, error=error_body(exc))
            continue
        pending.append((line, entry))
    # Read before the rollback, which expires the row: read after it, the user would hold a
    # transaction of this session open around each cancel's own.
    user_id = user.id
    db.rollback()
    stopped = None
    for line, entry in pending:
        def write(entry=entry):
            return _cancel_one(caller, user_id, entry)

        stopped = _commit(db, line, write, stopped)
    return lines


def run(caller, params: dict) -> dict:
    action, items = params["action"], params["items"]
    db = _session()
    try:
        user = require_publisher(db, caller)
        if action == "schedule":
            if params["connection_id"] is None:
                items = draft_accounts.expand_deliveries(db, user, items, MAX_ITEMS)
            lines = _schedule(db, caller, user, items, params["connection_id"])
        elif action == "reschedule":
            lines = _reschedule(db, caller, user, items)
        else:
            lines = _cancel(db, caller, user, items)
        applied = sum(1 for line in lines if line.get("ok"))
        body = {"action": action, "results": lines, "applied": applied,
                "refused": len(lines) - applied}
        if action == "schedule" and applied:
            body["note"] = scheduled_note(lines)
            credits = created_credits(lines)
            if credits:
                body["credits"] = credits
            credit_outlook.add(db, user, body, check=credit_outlook.queued_any(lines))
        elif action == "reschedule" and applied:
            plan_end.add(db, user, body)
        return localize(body, user)
    finally:
        db.close()


__all__ = [
    "ACTIONS", "created_credits", "require_batch_credits", "run",
    "schedule_draft_accounts", "schedule_items",
]
