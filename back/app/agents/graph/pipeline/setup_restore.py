"""The undo's setup half (Undo): a post's accounts, versions and settings put back whole.

``manage_undo`` runs it after the text came back through History. Each entry of the last change's
``setup`` half (``post_undo``: ``{post_id, before, cancelled}``) is restored through the card's own
write path, all or nothing (``services/sessions/card_change``):

1. build the card as it is now (its saved draft pulled, as the card PUT does), then put the
   before-state's setup fields on it whole (``setup_undo.SETUP_FIELDS`` and the optional ones it
   holds; an optional one it lacks is taken off) — the target marks, every account's own text
   version and its network settings live in ``per_connection_settings``;
2. dry-validate the whole change with the save's own validators;
3. cancel a queued delivery of an account the restore takes off again (an undo of an undo that
   re-ticked it) — refused in an AI app's chat (``drafts_only``);
4. write the shadow and the saved draft (a setting the restore drops is cleared there);
5. queue each account the change had cancelled again in its own mode — an automatic delivery through
   the ``schedule`` action, a reminder as a reminder — for that account, at its old time — or its next slot when that time has passed (never the archive
   restore, which refuses a post still scheduled on another account: R7). An account already queued
   again (by hand since) is left as it is;
6. put each new delivery on the receipts that named the one the change cancelled (that row is gone or
   ``cancelled``, so those read "Cancelled" and their Cancel missed it: :func:`rebind_receipts`).

The undo is a change itself: each restore records its own before-state and cancels
(``setup_undo.record_setup_undo``), so the next "undo" redoes it.
"""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

#: A cancelled delivery's old time this close or past is queued at the next slot instead.
REQUEUE_MARGIN = timedelta(minutes=5)
#: Placement a re-queue result leaves on its board card (``schedule_board``).
_PLACED = {"scheduled": "scheduled", "queued": "queued"}


def restore_fields(post: dict, before: Mapping[str, Any]) -> None:
    """Put ``before``'s setup fields on ``post`` whole (module docstring, step 1)."""
    from app.agents.graph.pipeline.setup_undo import OPTIONAL_SETUP_FIELDS, SETUP_FIELDS

    for key in SETUP_FIELDS:
        if before.get(key) is None:
            post.pop(key, None)
        else:
            post[key] = deepcopy(before[key])
    for key in OPTIONAL_SETUP_FIELDS:
        if key in before:
            post[key] = deepcopy(before[key])
        else:
            post.pop(key, None)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _rearm_reminder(db, user, draft, cid: str, when: Optional[datetime], session_post_id: str) -> list[dict]:
    """A cancelled reminder queued again as a reminder, through the Calendar's own create
    (``scheduled_posts_write._create_scheduled_posts``, mode ``reminder``): at ``when``, else the
    account's next slot. A refusal (HTTP) is ``[]``, the session rolled back."""
    from uuid import UUID

    from fastapi import HTTPException

    from app.schemas.scheduled_post import CreateScheduledPostsRequest, ScheduleEntry
    from app.services.scheduled_posts_write import _create_scheduled_posts

    entry = ScheduleEntry(social_connection_id=UUID(cid), scheduled_at=when) if when is not None else \
        ScheduleEntry(social_connection_id=UUID(cid), when="next_slot")
    try:
        created = _create_scheduled_posts(
            CreateScheduledPostsRequest(post_id=draft.id, entries=[entry], mode="reminder", source="chat"), user, db)
    except HTTPException as exc:
        db.rollback()
        logger.warning("[GRAPH:manage] reminder re-arm of post %s on %s refused: %s", draft.id, cid, exc.detail)
        return []
    rows = [r for r in created.scheduled_posts if str(r.social_connection_id) == cid]
    if not rows:
        return []
    return [{"ok": True, "op": "schedule", "code": "scheduled", "post_id": str(draft.id),
             "session_post_id": session_post_id, "connection_ids": [cid], "at": _iso(rows[0].scheduled_at),
             "scheduled_post_ids": [str(rows[0].id)], "params": {"mode": "reminder"}}]


def requeue(db, user, board_post: Mapping[str, Any], cancelled: list[dict]) -> dict:
    """Queue each cancelled account of ``board_post``'s saved draft again (module docstring, step 5):
    ``{"requeued": [{"connection_id", "at", "slot", "scheduled_post_id", "was", "was_at"}], "not_requeued":
    [ids], "results": [schedule results]}``; ``slot``: its old time had passed, so its next slot;
    ``scheduled_post_id`` the new delivery, ``was`` the cancelled one it takes the place of and ``was_at``
    that one's time (:func:`rebind_receipts`), on a delivery this re-queue made — never on one queued again
    by hand."""
    from app.agents.graph.pipeline.schedule_ops import _live_deliveries
    from app.agents.graph.pipeline.schedule_queue import schedule_post
    from app.services.publish.queue import NEXT_SLOT
    from app.services.sessions.posts import card_draft

    out: dict[str, list] = {"requeued": [], "not_requeued": [], "results": []}
    if not cancelled:
        return out
    draft = card_draft(db, user, dict(board_post))
    if draft is None:
        out["not_requeued"] = [str(c.get("connection_id")) for c in cancelled]
        return out
    live = {str(r.social_connection_id): r.scheduled_at for r in _live_deliveries(db, user, draft.id)}
    now = datetime.now(timezone.utc)
    for row in cancelled:
        cid, at = str(row.get("connection_id")), row.get("scheduled_at")
        if cid in live:  # queued again since (by hand): left as it is
            out["requeued"].append({"connection_id": cid, "at": _iso(live[cid]), "slot": False})
            continue
        try:
            when = datetime.fromisoformat(at) if at else None
        except (TypeError, ValueError):
            when = None
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        slot = when is None or when <= now + REQUEUE_MARGIN
        try:
            if row.get("mode") == "reminder":  # never through the auto-only Studio schedule
                results = _rearm_reminder(db, user, draft, cid, None if slot else when, str(board_post.get("id")))
            else:
                results = schedule_post(db, user, draft, [cid], NEXT_SLOT if slot else when,
                                        session_post_id=str(board_post.get("id")))
        except Exception:  # noqa: BLE001 — one account's re-queue never loses the reply
            db.rollback()
            logger.exception("[GRAPH:manage] undo re-queue of post %s on %s failed", board_post.get("id"), cid)
            results = []
        ok = next((r for r in results if r.get("ok")), None)
        if ok is None:
            logger.warning("[GRAPH:manage] undo re-queue of post %s on %s refused: %s", board_post.get("id"), cid,
                           [(r.get("code"), r.get("issues")) for r in results])
            out["not_requeued"].append(cid)
            continue
        new = next((str(i) for i in ok.get("scheduled_post_ids") or [] if i), None)
        was = row.get("scheduled_post_id")
        out["requeued"].append({"connection_id": cid, "at": ok.get("at"), "slot": slot,
                                **({"scheduled_post_id": new, "was": str(was), "was_at": at} if new and was else {})})
        out["results"].append(ok)
    return out


def _parsed(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _rebound(card: dict, was: str, row: Mapping[str, Any]) -> dict:
    """``card`` naming ``row``'s new delivery in the cancelled ``was``'s place. The receipt's own times stay
    as they were: a delivery moved since (the Calendar, another action) is that action's, re-queued at its
    moved time it still reads moved, and this receipt's Cancel never takes it (``sessions/board_view``).
    Only when the cancelled delivery still stood at the time the receipt gave that account and the re-queue
    landed elsewhere (that time had passed: its next slot) is that account's own time the new one
    (``current_times``), so it reads standing and the Cancel takes it back."""
    from app.services.sessions.board_view import _MOVED_SECONDS

    out = {**card, "scheduled_post_ids": [row["scheduled_post_id"] if i == was else i
                                          for i in card.get("scheduled_post_ids") or []]}
    cid, at, was_at = str(row.get("connection_id")), _parsed(row.get("at")), _parsed(row.get("was_at"))
    times = [dict(t) for t in card.get("current_times") or [] if isinstance(t, Mapping)]
    given = next((_parsed(t.get("at")) for t in times if str(t.get("connection_id")) == cid), None) \
        or _parsed(card.get("at"))
    if at is None or given is None or was_at is None:
        return out
    if abs((was_at - given).total_seconds()) > _MOVED_SECONDS:  # moved since: not this receipt's to cancel
        return out
    if abs((at - given).total_seconds()) <= _MOVED_SECONDS:  # back at its own time
        return out
    if not times:  # the receipt gave every account its one time
        times = [{"connection_id": c, "at": card.get("at")} for c in card.get("connection_ids") or [] if c != cid]
    times = [t for t in times if str(t.get("connection_id")) != cid] + [{"connection_id": cid, "at": at.isoformat()}]
    return {**out, "current_times": times}


def rebind_receipts(state: Any, requeued: list[dict]) -> None:
    """Each re-queued delivery (:func:`requeue`'s ``requeued`` with ``was``) put on the receipts that named
    the delivery the setup change cancelled, in its place: the cancelled row is gone or
    ``cancelled`` and the re-queue makes a new one, so the old receipt read "Cancelled" while the post
    stayed queued, and its Cancel missed it. Only a receipt that held that very delivery: one made by a later, different action
    keeps its own (``sessions/board_view``). Writes the session's card log only when a card changed."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.sessions.board_view import _FOLLOWED

    pairs = {str(r["was"]): r for r in requeued or [] if r.get("was") and r.get("scheduled_post_id")}
    if not pairs:
        return
    log, changed = [], False
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        if not isinstance(entry, Mapping):
            log.append(entry)
            continue
        cards = []
        for card in entry.get("cards") or []:
            if isinstance(card, Mapping) and card.get("kind") == "receipt" and card.get("action") in _FOLLOWED:
                for was in [i for i in card.get("scheduled_post_ids") or [] if str(i) in pairs]:
                    card, changed = _rebound(dict(card), was, pairs[str(was)]), True
            cards.append(card)
        log.append({**entry, "cards": cards})
    if changed:
        state[ACTION_CARDS_LOG_KEY] = log
        logger.info("[GRAPH:manage] undo re-queue rebound on receipts: %s",
                    [(was, r["scheduled_post_id"]) for was, r in pairs.items()])


def _entry_of(post: Mapping[str, Any], cid: str) -> dict:
    """An account's version and settings on ``post``, its ``target`` mark aside (a main that changes moves
    the marks, never the account's text or settings)."""
    from app.services.post_variants import TARGET_KEY

    entry = (post.get("per_connection_settings") or {}).get(cid)
    return {k: v for k, v in entry.items() if k != TARGET_KEY} if isinstance(entry, Mapping) else {}


def _sent_changed(db, user, state: Mapping[str, Any], change, before: Optional[Mapping[str, Any]] = None) -> Optional[dict]:
    """The restore's whole difference (``change.before`` → ``change.post``) checked against the accounts the
    post went out or is going out to since: the undo builds from an empty request, so the card's
    sent-version guard (``card_edit._refuse_sent_versions``) never saw the fields it puts back. Such an account
    taken off or ticked again is ``account_sent``; its own version or settings changed — the settings the card
    keeps on the post too, while it stays the main — ``version_sent``; with the accounts, before anything is cancelled or
    written. None when no sent account changes. ``before``: the post as the undo found it, before a mixed undo
    put its History text (and that copy's versions) on the board (:func:`check_sent`); else
    ``change.before``."""
    from app.agents.graph.pipeline.setup_undo import OPTIONAL_SETUP_FIELDS
    from app.services.sessions.card_change import _accounts_of
    from app.services.sessions.card_edit import card_sent_accounts
    from app.services.sessions.posts import card_draft
    from app.services.studio_drafts import card_connection_id

    draft = card_draft(db, user, change.post) if change.draft_id else None
    sent = [a for a, how in card_sent_accounts(db, user, change.post, draft).items()
            if how in ("published", "publishing")]
    if not sent:
        return None
    base = change.before if before is None else before
    was, now = _accounts_of(state, base), _accounts_of(state, change.post)
    moved = [a for a in sent if (a in was) != (a in now)]
    if moved:
        return {"code": "account_sent", "connection_ids": moved}
    main = card_connection_id(state, base)
    main = str(main) if main and main == card_connection_id(state, change.post) else None  # its main both sides
    main_keys = [k for k in OPTIONAL_SETUP_FIELDS if k != "own_versions"]
    changed = [a for a in sent if _entry_of(base, a) != _entry_of(change.post, a)
               or (a == main and any(base.get(k) != change.post.get(k) for k in main_keys))]
    return {"code": "version_sent", "connection_ids": changed} if changed else None


def _restored(db, user, state: Mapping[str, Any], entry: Mapping[str, Any]):
    """Step 1 of the module docstring: the card change with ``entry``'s before-state on it, or a refusal."""
    from app.schemas.session import UpdateSessionPostRequest
    from app.services.sessions.card_change import CardChangeResult, _accounts_of, build_card_change

    change = build_card_change(db, user, state, str(entry.get("post_id")), UpdateSessionPostRequest())
    if isinstance(change, CardChangeResult):
        return change
    restore_fields(change.post, entry.get("before") or {})
    change.accounts = _accounts_of(state, change.post)
    change.dropped = [a for a in _accounts_of(state, change.before) if a not in change.accounts]
    return change


def _check_all(user_id: str, state: dict, entries: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """:func:`check_sent` on one worker thread and one DB session, nothing written."""
    import uuid

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.card_change import CardChangeResult

    refused: list[dict] = []
    baselines: dict[str, dict] = {}
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return refused, baselines
        for entry in entries:
            post_id = str(entry.get("post_id"))
            try:
                change = _restored(db, user, state, entry)
                if isinstance(change, CardChangeResult):
                    continue  # the restore itself answers it
                baselines[post_id] = deepcopy(change.before)
                sent = _sent_changed(db, user, state, change)
            except Exception:  # noqa: BLE001 — the restore re-checks and answers it
                db.rollback()
                logger.exception("[GRAPH:manage] undo check of post %s failed", post_id)
                continue
            if sent is not None:
                refused.append({"post_id": post_id, **sent})
    finally:
        db.rollback()
        db.close()
    return refused, baselines


async def check_sent(state: Any, entries: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """The setup undo checked against the accounts each post went out or is going out to since, on the board
    as the undo finds it — before a mixed undo puts its History text (and that copy's versions) on it
    (``manage_undo``): ``(refusals, baselines)``, a refusal ``{"post_id", "code",
    "connection_ids"}`` (:func:`_sent_changed`), ``baselines`` each checked post as found, for
    :func:`restore_setup` to check against again at its write. Nothing written."""
    user_id = state.get("_user_id")
    if not entries or not user_id:
        return [], {}
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    return await asyncio.to_thread(_check_all, str(user_id), snapshot, entries)


def _restore_one(db, user, state: dict, entry: Mapping[str, Any], mcp: bool,
                 baseline: Optional[Mapping[str, Any]] = None) -> dict:
    """One post's restore (module docstring, steps 1-5): ``{"post_id", "code", ...}`` — ``ok`` with
    ``post``, ``history``, ``before``, ``cancelled`` (this restore's own cancels) and the re-queue."""
    from app.services import studio_actions
    from app.services.sessions.card_change import CardChangeResult, validate_card_change, write_card_change

    post_id = str(entry.get("post_id"))
    change = _restored(db, user, state, entry)
    if isinstance(change, CardChangeResult):
        return {"post_id": post_id, "code": change.code}
    sent = _sent_changed(db, user, state, change, before=baseline)
    if sent is not None:
        return {"post_id": post_id, **sent}
    verdict = validate_card_change(db, user, state, change)
    if not verdict.ok:
        return {"post_id": post_id, "code": verdict.code, "fields": verdict.fields,
                "connection_ids": list(verdict.fields.get("connection_ids") or [])}
    if change.queued_dropped and mcp:
        return {"post_id": post_id, "code": "drafts_only",
                "connection_ids": [q.connection_id for q in change.queued_dropped]}
    cancelled: list[dict] = []
    for row in change.queued_dropped:
        # A delivery the scheduler claimed since (b) is left untouched (no cancel request stamped).
        done = studio_actions.cancel_delivery(db, user, row.scheduled_post_id, refuse_publishing=True)
        if not (done.ok and done.code == "cancelled"):
            back = requeue(db, user, change.post, cancelled)
            # Claimed by the scheduler: going out now; any other code (gone, no longer queued, a refusal):
            # the post changed since.
            code = "cancel_failed" if done.code == "publishing" else "card_changed"
            return {"post_id": post_id, "code": code, "connection_ids": [row.connection_id], **back}
        cancelled.append({"connection_id": row.connection_id, "scheduled_at": done.at or _iso(row.scheduled_at),
                          "mode": (done.params or {}).get("mode") or row.mode,
                          "scheduled_post_id": str(row.scheduled_post_id)})
    result = write_card_change(db, user, state, change)
    if not result.ok:
        back = requeue(db, user, change.post, cancelled)
        return {"post_id": post_id, "code": result.code, "fields": result.fields, **back}
    wanted = [c for c in entry.get("cancelled") or [] if str(c.get("connection_id")) in change.accounts]
    return {"post_id": post_id, "code": "ok", "post": result.post, "history": change.history,
            "before": change.before, "cancelled": cancelled, "draft_id": change.draft_id,
            "edit_version": result.edit_version, **requeue(db, user, result.post, wanted)}


def _restore_all(user_id: str, state: dict, entries: list[dict], mcp: bool,
                 baselines: Optional[Mapping[str, dict]] = None) -> list[dict]:
    """Every entry on one worker thread and one DB session, in order (each sees the board the one
    before left)."""
    import uuid

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.card_change import board_with

    db = SessionLocal()
    outcomes: list[dict] = []
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return [{"post_id": str(e.get("post_id")), "code": "save_failed"} for e in entries]
        for entry in entries:
            try:
                outcome = _restore_one(db, user, state, entry, mcp, (baselines or {}).get(str(entry.get("post_id"))))
            except Exception:  # noqa: BLE001 — one post's restore never loses the others
                db.rollback()
                logger.exception("[GRAPH:manage] undo of post %s's setup failed", entry.get("post_id"))
                outcome = {"post_id": str(entry.get("post_id")), "code": "save_failed"}
            if outcome.get("code") == "ok":
                state = {**state, "posts": board_with(state, outcome["post"])}
            outcomes.append(outcome)
    finally:
        db.close()
    return outcomes


def _placement(post: dict, results: list[dict]) -> dict:
    """The card's placement with the re-queued accounts on it (the session's GET refreshes it from the
    calendar anyway: ``sessions/board_view``)."""
    from app.agents.graph.pipeline.schedule_board import PLACEMENT_KEY

    placed = post.get(PLACEMENT_KEY) if isinstance(post.get(PLACEMENT_KEY), dict) else None
    for r in results:
        ids = [str(i) for i in r.get("connection_ids") or [] if i]
        if placed and placed.get("state") in ("scheduled", "queued"):
            placed = {**placed, "connection_ids": list(dict.fromkeys([*(placed.get("connection_ids") or []), *ids]))}
        else:
            placed = {"state": _PLACED.get(r.get("code"), "scheduled"), "at": r.get("at"), "connection_ids": ids,
                      "post_id": r.get("post_id") or (placed or {}).get("post_id")}
    return {**post, PLACEMENT_KEY: placed} if placed else post


async def restore_setup(state: Any, entries: list[dict], baselines: Optional[Mapping[str, dict]] = None) -> list[dict]:
    """Restore each entry (module docstring) and put what it wrote on the board: the outcomes, each
    ``{"post_id", "code", "requeued", "not_requeued", "connection_ids"}`` (``code`` ``ok`` or a
    ``card_change`` refusal, ``drafts_only``, ``cancel_failed``, ``card_changed``). ``baselines``: :func:`check_sent`'s, the
    sent-account check's before-side for a post a mixed undo already put its History text on."""
    from app.agents.graph.pipeline.edit_drafts import note_draft_version
    from app.agents.graph.pipeline.schedule_ops import drafts_only
    from app.agents.graph.pipeline.schedule_undo import record_scheduled
    from app.agents.graph.pipeline.setup_undo import record_setup_undo, start_turn
    from app.services.sessions.card_change import board_with

    user_id = state.get("_user_id")
    if not entries:
        return []
    if not user_id:
        return [{"post_id": str(e.get("post_id")), "code": "save_failed"} for e in entries]
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    outcomes = await asyncio.to_thread(_restore_all, str(user_id), snapshot, entries, drafts_only(state), baselines)
    start_turn(state)  # this turn's record is the undo's own: the next "undo" redoes it
    chat_moved = {str(e.get("post_id")) for e in entries if e.get("chat")}  # a set change's posts: no receipt card
    for outcome in outcomes:
        rebind_receipts(state, outcome.get("requeued") or [])  # a refused restore's own re-queue too
        # What the undo queued again, the next undo takes back (``schedule_undo``).
        record_scheduled(state, {"ok": True, "code": "scheduled", "session_post_id": outcome["post_id"],
                                 "scheduled_post_ids": [r["scheduled_post_id"] for r in outcome.get("requeued") or []
                                                        if r.get("scheduled_post_id")]})
        if outcome.get("code") != "ok":
            continue
        post = _placement(outcome.pop("post"), outcome.pop("results", []))
        state["posts"] = board_with(state, post)
        # The undo's own write: the text it puts back after (manage's write_saved_drafts) checks this.
        note_draft_version(state, outcome.pop("draft_id", None), outcome.pop("edit_version", None))
        if outcome.get("history"):
            state["archived_posts"] = [*(state.get("archived_posts") or []), *outcome["history"]]
        record_setup_undo(state, outcome["post_id"], outcome.pop("before"), outcome.get("cancelled") or [],
                          chat=outcome["post_id"] in chat_moved)
    logger.info("[GRAPH:manage] undo setup: %s",
                [(o.get("post_id"), o.get("code"), o.get("requeued"), o.get("not_requeued")) for o in outcomes])
    return outcomes


__all__ = ["REQUEUE_MARGIN", "check_sent", "rebind_receipts", "requeue", "restore_fields", "restore_setup"]
