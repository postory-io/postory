"""The chat post card's Format: one board post fixed and formatted by
the fast formatter, no router, no writer, no other model.

``entry_shortcut`` routes a ``format_post`` click (``FORMAT_POST_INTENT``, the post in
``TURN_POST_IDS_KEY``) here in both graphs (:data:`FORMAT_ROUTE`). The node:

1. finds the post on the board (gone: a fixed line, free) and, for a saved card, reads its
   draft and edit version before the model call (``sessions/format_write.capture``), the
   draft's text pulled onto the board first (``draft_pull.apply_pull``);
2. collects every text of the post — its text or each thread part, and each account's own
   or adapted version (``per_connection_settings[id]``: ``parts_override`` part by part, or
   ``content_override``) — each with its network's cap and counting rule (``post_length``);
   none with words: "Post N has no text to format", free;
3. reserves the post assistant's credit (``assistant_credit.reserve``) and formats every text
   in parallel (``post_format.format_texts``, the user's Fix & Format rules, ``fix-format``):
   a thread keeps its part boundaries, a version takes its formatted text directly (no
   writer re-adapts it), and a text that would pass its cap formatted keeps its original;
4. writes a saved card's draft through the card's write path against the captured version
   (``format_write.write_formatted``): a save since, or the draft deleted, archived or
   published since, keeps what is there — no board change,
   "Post N changed elsewhere, formatting not applied", the credit released; then stages the
   formatted post (``post_core.persist_post_update``), so the runner's merge keeps the old
   text in History and records ``_last_change`` for "undo". A card never saved changes on
   the board alone.

Billing: the turn's ``AgentRequest`` is ``noop`` (``mark_noop``); its one cost is the
reservation — ``success`` when any text changed (the assistant's price, "AI post assistant"
in Credit history), ``free`` when nothing did, ``failed`` on a model error, a Stop or a
refused write. The edit log (``assistant_edit_logs.record_edit``) names the caller
:data:`CHAT_FORMAT_CALLER` and the chat as its ref.

The reply is one fixed English line (the UI is English only), numbered as the board numbers
posts; no model writes it. One timing line per turn (``[GRAPH:format] … press_to_board_ms``)
measures the click to the staged board.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid as uuid_mod
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.shared.constants import TURN_POST_IDS_KEY, TURN_RECORD_KEY
from app.services.loop_safe_locks import finish_off_loop, start_off_loop
from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY

logger = logging.getLogger(__name__)

FORMAT_ROUTE = "FORMAT"
#: The edit log's caller for this button (``assistant_edit_logs``).
CHAT_FORMAT_CALLER = "chat_format"


@dataclass(frozen=True)
class Slot:
    """One text of the post: ``("main", i)`` (its text, or thread part i), ``("parts", account, i)``
    (that account's version, part i) or ``("content", account)`` (its one-text version)."""

    where: tuple
    text: str
    platform: Optional[str] = None
    limit: Optional[int] = None


# ── Texts ────────────────────────────────────────────────────────────────────


def _main_parts(post: dict) -> Optional[list[str]]:
    parts = post.get("parts")
    if isinstance(parts, list) and len(parts) > 1:
        return [str(p or "") for p in parts]
    return None


def _main_cap(state: Any, post: dict) -> tuple[Optional[int], Optional[str]]:
    """(cap, counting platform) of the post's own text: a thread part's, else its hard caps'."""
    from app.agents.tools.post_limits import content_platform_for_turn, counting_platform, platform_caps
    from app.agents.tools.thread_limits import thread_counting_platform, thread_part_cap

    if _main_parts(post) is not None:
        return thread_part_cap(state, post.get("id"))[0], thread_counting_platform(state, post.get("id"))
    platform = content_platform_for_turn(state, post)
    caps = platform_caps(state, platform, post)
    return (caps[0][0] if caps else None), counting_platform(platform)


def _version_cap(platform: Optional[str], context: Any) -> Optional[int]:
    from app.agents.shared.networks import provider_of

    limit = (context or {}).get("text_limit") if isinstance(context, dict) else None
    provider = provider_of(platform)
    return int(limit) if limit else (provider.text.limit if provider is not None else None)


def collect_texts(state: Any, post: dict, accounts: list) -> list[Slot]:
    """Every text of ``post`` (module docstring, step 2); ``accounts``: ``post_accounts.post_accounts``."""
    from app.agents.shared.networks import canonical_platform

    limit, platform = _main_cap(state, post)
    parts = _main_parts(post)
    slots = ([Slot(("main", i), text, platform, limit) for i, text in enumerate(parts)] if parts is not None
             else [Slot(("main", 0), str(post.get("post") or ""), platform, limit)])
    settings = post.get("per_connection_settings") or {}
    for account_id, account_platform, context in accounts:
        entry = settings.get(str(account_id))
        if not isinstance(entry, dict):
            continue
        network = canonical_platform(account_platform)
        cap = _version_cap(network, context)
        own_parts = entry.get(PARTS_OVERRIDE_KEY)
        if isinstance(own_parts, list) and own_parts:
            slots += [Slot(("parts", str(account_id), i), str(text or ""), network, cap)
                      for i, text in enumerate(own_parts)]
        elif isinstance(entry.get(CONTENT_OVERRIDE_KEY), str):
            slots.append(Slot(("content", str(account_id)), entry[CONTENT_OVERRIDE_KEY], network, cap))
    return slots


def formatted_update(post: dict, slots: list[Slot], new_texts: list[Optional[str]]) -> Optional[dict]:
    """``{"content", "parts"?, "per_connection_settings"?}`` with each changed text in its slot,
    else None (nothing changed)."""
    if not any(t is not None for t in new_texts):
        return None
    parts = _main_parts(post)
    content = str(post.get("post") or "")
    settings = deepcopy(post.get("per_connection_settings") or {})
    versions = False
    for slot, text in zip(slots, new_texts):
        if text is None:
            continue
        kind = slot.where[0]
        if kind == "main" and parts is not None:
            parts[slot.where[1]] = text
        elif kind == "main":
            content = text
        elif kind == "parts":
            settings[slot.where[1]][PARTS_OVERRIDE_KEY][slot.where[2]] = text
            versions = True
        else:
            settings[slot.where[1]][CONTENT_OVERRIDE_KEY] = text
            versions = True
    update: dict[str, Any] = {"content": parts[0] if parts is not None else content}
    if parts is not None:
        update["parts"] = parts
    if versions:
        update["per_connection_settings"] = settings
    return update


# ── Reply lines (fixed English, from codes, never from words) ────


def reply_line(code: str, n: Optional[int], kept: int = 0) -> str:
    post = f"Post {n}" if n else "This post"
    kept_line = (" One of its texts stays as it was: formatted, it would pass its network's limit." if kept == 1
                 else f" {kept} of its texts stay as they were: formatted, they would pass their network's limit."
                 if kept else "")
    if code == "formatted":
        return f"Formatted post {n}.{kept_line}" if n else f"Formatted the post.{kept_line}"
    if code == "unchanged":
        if kept:
            return f"{post} stays as it was: formatted, it would pass its network's limit."
        return f"{post} already reads well."
    if code == "empty":
        return f"{post} has no text to format."
    if code == "changed_elsewhere":
        return f"{post} changed elsewhere, formatting not applied."
    if code == "publishing":
        return f"{post} is being published right now, formatting not applied."
    if code == "refused":
        return f"{post} couldn't take the formatting, so it stays as it was."
    if code == "gone":
        return "That post isn't in this chat anymore."
    return f"Formatting failed, so {post[0].lower() + post[1:]} stays as it was. Try again."


# ── DB steps (worker threads) ────────────────────────────────────────────────


def _user(db, user_id: str):
    from app.models.user import User

    return db.get(User, uuid_mod.UUID(str(user_id)))


def _prepare(user_id: str, post: dict, chosen: Optional[list[str]] = None):
    """``(capture, format)``: the saved draft before the model call and what it is formatted by
    (``post_format.user_format``); None when the user is gone."""
    from app.database import SessionLocal
    from app.services.post_format import user_format
    from app.services.sessions.format_write import capture

    db = SessionLocal()
    try:
        user = _user(db, user_id)
        if user is None:
            return None
        return capture(db, user, post), user_format(db, user, chosen)
    finally:
        db.close()


def _accounts(snapshot: dict, post: dict) -> list:
    from app.agents.graph.pipeline.post_accounts import post_accounts

    return post_accounts(snapshot, post)


class _Settlement:
    """Who settles a click's reservation: the first side to claim it — the loop (a free or
    failed answer, an unsaved card once staged), the saved card's write thread, or a Stop's
    cleanup; the others leave it, so the claimer settles on every exit (synchronously on the
    loop, so a cancel cannot skip it). ``assistant_credit.finish`` (first terminal status
    wins) backs it across processes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.owner: Optional[str] = None

    def claim(self, who: str) -> bool:
        with self._lock:
            if self.owner is None:
                self.owner = who
            return self.owner == who


def _settle(reservation, user_id: str, status: str, error: Optional[str] = None) -> None:
    from app.services import assistant_credit

    if reservation is None:  # inside an agent turn: the turn bills (format_turn)
        return

    assistant_credit.settle_sync(reservation, uuid_mod.UUID(str(user_id)), status, error)


def _settle_soon(reservation, user_id: str, status: str, error: Optional[str] = None):
    """func:`_settle` handed to a thread now, with no await a Stop could land on (the
    turn loop is shared); its future for :func:`finish_off_loop`. None inside an agent turn."""
    if reservation is None:
        return None
    return start_off_loop(_settle, reservation, user_id, status, error)


def _release_and_log(reservation, user_id: str, release: bool, session_id: Optional[str], outcome: str,
                     slots: list[Slot], new_texts: list[Optional[str]], reply: Optional[str]) -> None:
    """A Stop's cleanup: the credit released (when this side claimed it), then the log row."""
    if release:
        _settle(reservation, user_id, "failed", "stopped")
    _log(reservation, user_id, session_id, outcome, slots, new_texts, reply)


#: A saved draft's format write still running, by the reservation it charges: the turn's
#: bill (``format_turn``) waits for them before it settles, so a Stop's release never lands
#: before a write that then commits.
_WRITES_LOCK = threading.Lock()
#: A draft write refused because the reservation it charges is no longer pending.
CHARGE_RELEASED = "charge_released"
_WRITES: dict[str, list[threading.Event]] = {}


def _write_started(reservation) -> Optional[threading.Event]:
    if reservation is None:
        return None
    done = threading.Event()
    with _WRITES_LOCK:
        _WRITES.setdefault(str(reservation), []).append(done)
    return done


def wait_writes(reservation, timeout: float = 60.0) -> bool:
    """Block until every format write charging ``reservation`` has ended (a worker thread).
    False when one still runs past ``timeout``: the caller leaves the reservation pending,
    for that write to charge on its commit (or to age out free if it never commits)."""
    with _WRITES_LOCK:
        pending = _WRITES.pop(str(reservation), [])
    deadline = time.monotonic() + timeout
    for done in pending:
        if not done.wait(max(0.0, deadline - time.monotonic())):
            logger.error("[GRAPH:format] a draft write for %s still runs past %.0f s: its reservation "
                         "stays pending", reservation, timeout)
            return False
    return True


def _write(user_id: str, snapshot: dict, before: dict, after: dict, captured, reservation,
           settlement: _Settlement, *, charges=None, done: Optional[threading.Event] = None):
    """A saved card's draft written and the credit settled in one thread hop, so a Stop
    landing between them never releases the credit of a text already written nor charges
    one never written: the thread claims the settlement before it writes (None: a Stop
    claimed it first, nothing written) and settles by what the write did. The credit it
    pays for — the click's ``reservation``, or inside an agent turn the turn's (``charges``)
    — is marked ``success`` in the draft write's own transaction, so a process killed after
    that commit has charged it, and one killed before has written nothing."""
    from app.database import SessionLocal
    from app.services import assistant_credit
    from app.services.sessions import card_change
    from app.services.sessions.format_write import write_formatted

    try:
        if not settlement.claim("write"):
            return None
        charged = reservation if reservation is not None else charges
        db = SessionLocal()
        try:
            result = write_formatted(db, _user(db, user_id), snapshot, before, after, captured, commit=False)
            if (result.ok and charged is not None
                    and not assistant_credit.stage_status(db, uuid_mod.UUID(str(charged)), "success")):
                # Its credit was released meanwhile (a Stop's settle): no draft written free.
                db.rollback()
                logger.warning("[GRAPH:format] draft write rolled back: reservation %s already released", charged)
                result = card_change.CardChangeResult(CHARGE_RELEASED)
            if result.ok:
                db.commit()
        except BaseException:
            # Raised before the commit (a lock timeout, a deadlock): nothing written. The claim is
            # this thread's, so the release is too, or the credit stays pending to its TTL.
            db.rollback()
            _settle(reservation, user_id, "failed", "format write raised")
            raise
        finally:
            db.close()
        _settle(reservation, user_id, "success" if result.ok else "failed",
                None if result.ok else f"format write refused: {result.code}")
        return result
    finally:
        if done is not None:
            done.set()


def _log(reservation, user_id: str, session_id: Optional[str], outcome: str, slots: list[Slot],
         new_texts: list[Optional[str]], reply: Optional[str]) -> None:
    """The edit log's one row (``assistant_edit_logs.record_edit``, which never raises)."""
    from app.services.assistant_edit_logs import record_edit
    from app.services.assistant_parts import LOG_PART_JOIN
    from app.services.post_format import QUICK_INSTRUCTIONS

    changed = any(t is not None for t in new_texts)
    record_edit(
        request_id=reservation, user_id=uuid_mod.UUID(str(user_id)), caller=CHAT_FORMAT_CALLER,
        ref_id=session_id, outcome=outcome, instruction=QUICK_INSTRUCTIONS["fix-format"], selected_text=None,
        post_before=LOG_PART_JOIN.join(s.text for s in slots), reply=reply,
        post_after=LOG_PART_JOIN.join(t if t is not None else s.text for s, t in zip(slots, new_texts))
        if changed else None,
    )


async def _format_all(slots: list[Slot], rules: str, user_id: str) -> tuple[list, bool]:
    """``(each text's FormattedText, any schema miss)``: each text formatted on its own, in
    parallel (``post_format.format_texts``); the first failure cancels the rest and is raised."""
    from app.services.post_format import format_texts

    tasks = [asyncio.ensure_future(format_texts([s.text], rules, action="fix-format", char_limit=s.limit,
                                                platform=s.platform, user_id=user_id)) for s in slots]
    try:
        results = await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    return [r.texts[0] for r in results], any(r.schema_miss for r in results)


# ── The node ─────────────────────────────────────────────────────────────────


def _board_post(state: Any, post_id: Optional[str]) -> Optional[dict]:
    if not post_id:
        return None
    return next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == str(post_id)),
                None)


def _snapshot(state: Any) -> dict:
    return state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict


def _press_ms(state: Any) -> Optional[int]:
    """Milliseconds since the click reached the server (the turn record's start), else None."""
    record = state.get(TURN_RECORD_KEY)
    started = record.get("started_at") if isinstance(record, dict) else None
    return int((time.time() - float(started)) * 1000) if isinstance(started, (int, float)) else None


def _stage(state: Any, post: dict, update: dict, saved: bool) -> None:
    """The formatted post staged for the runner's merge (History copy, ``_last_change``): its text
    and parts by ``persist_post_update``, its versions and saved mark beside them."""
    from app.agents.tools.in_progress import add_in_progress_update
    from app.agents.tools.post_core import persist_post_update

    staged = persist_post_update(state, post["id"], update["content"], update.get("parts"))
    extra = {k: update[k] for k in ("per_connection_settings",) if k in update}
    if saved:
        # The draft holds this revision now: a later Save has nothing to write back (edit_drafts).
        extra["saved_revision"] = staged["updated_at"]
    if extra:
        staged = {**staged, **extra}
        state[f"_pending_update:{post['id']}"] = staged
        if state.get("_session_id"):
            add_in_progress_update(state["_session_id"], staged)


def _turn_bill(state: Any) -> Optional[str]:
    """The agent turn's open format reservation (``format_turn.BILL_KEY``), else None."""
    from app.agents.graph.format_turn import BILL_KEY

    bill = state.get(BILL_KEY)
    return str(bill["id"]) if isinstance(bill, dict) and bill.get("id") else None


async def _run(state: Any, post: dict, user_id: str, timing: dict, *, charge: bool = True) -> tuple[str, int]:
    """The format of ``post`` (module docstring, steps 1-4): ``(reply code, texts kept for their limit)``.
    ``charge`` False: no reservation, settle or edit log of its own — the agent turn's
    (:func:`format_board_post`); its texts before and after are left in ``timing``.
    Refused for credits, the user's line is left there too (``refused``)."""
    from app.agents.shared.turn_skills import called_ids, record_format
    from app.services.assistant_credit import FREE_STATUS, reserve_cancel_safe
    from app.services.plan_limits import LimitExceeded
    from app.services.sessions import card_change
    from app.services.sessions.draft_pull import apply_pull
    from app.services.sessions.format_write import DRAFT_GONE
    from app.services.sessions.post_updates import merge_post_update
    from app.services.turn_credits import CREDIT_LIMIT, limit_line

    mark = time.monotonic()

    def lap(name: str) -> None:
        nonlocal mark
        now_ = time.monotonic()
        timing[name] = int((now_ - mark) * 1000)
        mark = now_

    # A click is a call; an agent turn's format calls the skill only when the user did.
    prepared = await asyncio.to_thread(_prepare, user_id, post, None if charge else called_ids(state))
    lap("prep_ms")
    if prepared is None:
        return "failed", 0
    captured, fmt = prepared
    if captured.card is not None:
        # The draft as saved now is what is formatted (draft_pull): a Calendar edit since the
        # turn's start is never formatted over.
        apply_pull(state, {post["id"]: captured.card})
        post = _board_post(state, post["id"]) or post
    snapshot = _snapshot(state)
    slots = collect_texts(state, post, await asyncio.to_thread(_accounts, snapshot, post))
    lap("accounts_ms")
    timing["texts"] = len(slots)
    if not any(s.text.strip() for s in slots):
        return "empty", 0
    try:
        # Cancel-safe: a Stop while the reserve waits on its lock leaves no pending credit.
        reservation = await reserve_cancel_safe(uuid_mod.UUID(user_id)) if charge else None
        lap("reserve_ms")
    except LimitExceeded as exc:
        timing["refused"] = limit_line(exc)
        return CREDIT_LIMIT, 0
    if not charge:  # an agent turn's: its reply names the skill it formats by (a click's shows none)
        record_format(state, fmt.skill)

    settlement = _Settlement()
    handed: list = []  # the settles (and a Stop's log row) handed to a thread at their claim
    outcome, reply_code, kept, new_texts = "error", "failed", 0, [None] * len(slots)
    try:
        try:
            results, schema_miss = await _format_all(slots, fmt.rules, user_id)
        except asyncio.CancelledError:
            outcome = "stopped"
            raise
        except Exception:
            logger.exception("[GRAPH:format] the formatter failed on post %s", post["id"])
            outcome = "model_error"
            if settlement.claim("loop"):
                # Handed to a thread at once, no await here: a claim's settle must survive a cancel
                # (an awaited hop may never run), and the turn loop is shared.
                handed.append(_settle_soon(reservation, user_id, "failed", "format model error"))
            return "failed", 0
        lap("model_ms")
        new_texts = [r.new_text.strip() if r.new_text is not None and r.new_text.strip() else None
                     for r in results]
        new_texts = [t if t is not None and t != s.text.strip() else None for t, s in zip(new_texts, slots)]
        kept = sum(1 for r in results if r.over_limit)
        update = formatted_update(post, slots, new_texts)
        if update is None:
            outcome = "schema_miss" if schema_miss else "unchanged"
            if settlement.claim("loop"):
                handed.append(_settle_soon(reservation, user_id, FREE_STATUS))  # as above
            reply_code = "unchanged"
            return reply_code, kept
        now = datetime.now(timezone.utc).isoformat()
        after = merge_post_update(post, {**update, "updated_at": now}, now)
        saved = captured.draft_id is not None
        charges = None if charge else _turn_bill(state)
        result = (await asyncio.to_thread(_write, user_id, snapshot, post, after, captured, reservation, settlement,
                                          charges=charges, done=_write_started(charges))
                  if saved else card_change.CardChangeResult(card_change.OK, post=after))
        lap("write_ms")
        if result is None:  # a Stop's cleanup claimed the credit first: nothing written
            return "failed", 0
        if not result.ok:
            logger.info("[GRAPH:format] post %s not written: %s", post["id"], result.code)
            outcome = "conflict" if result.code in (card_change.CARD_CHANGED, DRAFT_GONE) else "refused"
            new_texts = [None] * len(slots)
            # A draft deleted, archived or published since the capture is a change made elsewhere
            # too: the same line, and the same failed code for format_board_post's callers.
            reply_code = {card_change.CARD_CHANGED: "changed_elsewhere", DRAFT_GONE: "changed_elsewhere",
                          card_change.PUBLISHING: "publishing"}.get(result.code, "refused")
            return reply_code, 0
        _stage(state, post, update, saved=saved)
        if saved:  # the turn's own write: a later edit of the draft in it checks this
            from app.agents.graph.pipeline.edit_drafts import note_draft_version

            note_draft_version(state, captured.draft_id, result.edit_version)
        if not saved and settlement.claim("loop"):
            # An unsaved card is the board alone: charged once staged, with no await between,
            # so a Stop never charges a card it left unchanged. No await here, on purpose (as below).
            handed.append(_settle_soon(reservation, user_id, "success"))
        outcome = "schema_miss" if schema_miss else "changed"
        reply_code = "formatted"
        return reply_code, kept
    except asyncio.CancelledError:
        outcome = "stopped"  # a Stop at any await: the model call, a settle or the write
        raise
    finally:
        stopped = outcome == "stopped"
        # A Stop (or anything unexpected) before the write: nothing reached the post and the credit
        # is released.
        release = settlement.claim("stop")
        reply = reply_line(reply_code, timing.get("n"), kept) if not stopped else None
        timing.update(before=[s.text for s in slots], after=list(new_texts), outcome=outcome)
        if stopped and reservation is not None:
            # The release and the log row in one thread hop handed off at once: under a cancel an
            # awaited hop may never run; this one runs whatever happens here.
            handed.append(start_off_loop(_release_and_log, reservation, user_id, release,
                                         state.get("_session_id"), outcome, slots, new_texts, reply))
            await finish_off_loop(*handed)
        else:
            if release:
                handed.append(_settle_soon(reservation, user_id, "failed", "unsettled"))
            await finish_off_loop(*handed)  # the settle ran from its claim on, whatever this wait meets
            if reservation is not None:
                await asyncio.to_thread(_log, reservation, user_id, state.get("_session_id"), outcome, slots,
                                        new_texts, reply)


async def format_board_post(state: Any, post: dict, user_id: str, timing: dict) -> tuple[str, int]:
    """One board post formatted inside an agent turn (``format_turn``): the click's format, its credit
    the turn's. ``timing``: ``n`` (its board number) in; ``before`` / ``after`` (each text, None:
    unchanged) and ``outcome`` out once the formatter ran. Returns ``(reply code, texts kept)``."""
    return await _run(state, post, user_id, timing, charge=False)


async def format_post_node(ctx: Context, node_input: Any):
    """The Format click: the one board post formatted (module docstring)."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board
    from app.agents.graph.reply_language import localize_reply

    state = ctx.state
    mark_noop(state)  # the turn bills no chat credit: its one cost is the reservation (_run)
    user_id = str(state.get("_user_id") or "")
    ids = [str(i) for i in state.get(TURN_POST_IDS_KEY) or [] if i]
    post = _board_post(state, ids[0] if ids else None)
    timing: dict[str, Any] = {"post": ids[0] if ids else None, "press_to_node_ms": _press_ms(state)}
    if post is None or not user_id:
        code, kept = "gone", 0
    else:
        timing["n"] = board_number(merged_board(state), post["id"])
        code, kept = await _run(state, post, user_id, timing)
    # The click's time by stage: press_to_node (queue, worker boot, turn setup, entry: the session's
    # [TURN_TIMING] row splits it), then the node's own steps to the board.
    logger.info("[GRAPH:format] session=%s post=%s n=%s outcome=%s texts=%s kept=%d press_to_node_ms=%s prep_ms=%s "
                "accounts_ms=%s reserve_ms=%s model_ms=%s write_ms=%s press_to_board_ms=%s",
                state.get("_session_id"), timing.get("post"), timing.get("n"), code, timing.get("texts"), kept,
                timing.get("press_to_node_ms"),
                timing.get("prep_ms"), timing.get("accounts_ms"), timing.get("reserve_ms"), timing.get("model_ms"),
                timing.get("write_ms"), _press_ms(state))
    # The click's own words are none: the chat's language, as every agent turn's lines.
    yield Event(message=await localize_reply(state, timing.get("refused") or reply_line(code, timing.get("n"), kept)))


__all__ = [
    "CHAT_FORMAT_CALLER", "FORMAT_ROUTE", "Slot", "collect_texts", "format_board_post", "format_post_node",
    "formatted_update",
    "reply_line",
]
