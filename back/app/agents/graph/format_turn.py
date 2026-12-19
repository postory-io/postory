"""Format inside an agent turn: the agent's format actions run the fast
formatter (``post_format``), never a writer, and a turn that only formatted costs the post
assistant's price.

Two ways in, one formatter and one write each:

- **a board post** — agent v2's ``edit`` with ``mode="format"`` (``edit_adapters.run_format``):
  each target through :func:`app.agents.graph.format_post.format_board_post`, the chat card's
  Format with its credit left to the turn (the saved draft read before the model call and
  written against its ``edit_version``; every text, thread part and account version formatted
  in place; ``_last_change`` for undo by the runner's merge).
- **the user's pasted text** — a create with ``sub_mode == "FORMAT"`` (agent v2's ``create``
  ``source="format"`` and the old graph's planner alike): ``post_runs.run_one_post`` calls
  :func:`format_new_post` instead of the writer, so the new post takes the create path's
  board slot, numbering, destination account and per-network versions (by code: the user's
  own words, ``own_text``). :func:`format_text_post` runs that whole create for one text
  (the ``/fix-format`` skill's fast path).

Billing (:func:`open_bill` / :func:`close_bill`): a turn whose every change is a format books
ONE ``assistant_requests`` reservation (``assistant_credit``), settled ``success`` when any text
changed, ``free`` when none did, ``failed`` on a model error or a Stop; its ``AgentRequest`` is
``noop``. v2 decides per batch (``executor``: a mix with any other action bills as a normal
turn and books none, :data:`BATCH_KEY` keeps ``dispatch`` from booking one); the old graph's
FORMAT create books its own (``dispatch``). One edit-log row per reservation, caller
``chat_format``.

A format that runs by the user's own Fix & Format skill names it on the turn's reply
(``turn_skills.record_format``), whoever asked for it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid as uuid_mod
from typing import Any, Optional

from app.agents.graph.format_post import CHAT_FORMAT_CALLER

logger = logging.getLogger(__name__)

#: The open reservation of this turn's formats: ``{"turn", "id", "changed", "failed", "before", "after"}``.
BILL_KEY = "_format_bill"
#: Set while agent v2's executor runs a batch: the batch bills (``executor``), ``dispatch`` books nothing.
BATCH_KEY = "_format_billed_by_batch"
#: ``{"source", "text"}``: the source already formatted by the caller's own fast call (the skill's fast
#: path, ``skill_format``), so :func:`format_new_post` makes no second one.
PREFORMATTED_KEY = "_format_preformatted"
#: Said when there is no user to book the reservation for.
NOT_RUN_LINE = "Formatting didn't run. Try again."
#: A create with nothing to format (its source text empty).
NO_TEXT_REASON = "there was no text to format."
MODEL_FAILED_REASON = "the AI model failed to respond."


def is_format(action: Any) -> bool:
    """A v2 action that only formats: ``edit`` mode format, or ``create`` source format with no picture
    to draw (a drawn image is its own paid work)."""
    kind = getattr(action, "kind", "")
    if kind == "edit":
        return getattr(action, "mode", "") == "format"
    return kind == "create" and getattr(action, "source", "") == "format" and getattr(action, "image", None) is None


# ── Billing ──────────────────────────────────────────────────────────────────


def _bill(state: Any, turn: Optional[str] = None) -> Optional[dict]:
    bill = state.get(BILL_KEY)
    if not isinstance(bill, dict) or not bill.get("id"):
        return None
    return bill if turn is None or bill.get("turn") == turn else None


def bill_open(state: Any) -> bool:
    return _bill(state) is not None


async def open_bill(state: Any, turn: str) -> Optional[str]:
    """This turn's one reservation, booked (or kept, on a resumed run of the same turn): None; else the
    user's line refusing it (short of credits, or the user gone). A Stop while it books leaves nothing
    held (``assistant_credit.reserve_cancel_safe``)."""
    from app.services import assistant_credit, turn_credits
    from app.services.plan_limits import LimitExceeded

    if _bill(state, turn) is not None:
        return None
    try:
        user_id = uuid_mod.UUID(str(state.get("_user_id") or ""))
        reservation = await assistant_credit.reserve_cancel_safe(user_id)
    except LimitExceeded as exc:
        state[BILL_KEY] = None
        return turn_credits.limit_line(exc)
    except (LookupError, ValueError):  # ValueError: no user id on the state
        state[BILL_KEY] = None
        return NOT_RUN_LINE
    state[BILL_KEY] = {"turn": turn, "id": str(reservation), "changed": 0, "failed": 0, "before": [], "after": []}
    return None


def note(state: Any, before: list[str], after: list[Optional[str]], *, failed: bool = False) -> None:
    """One format's texts (``after[i]`` None: unchanged) on the open bill; nothing when none is open
    (a mixed v2 batch bills as a normal turn)."""
    bill = _bill(state)
    if bill is None:
        return
    changed = any(t is not None for t in after)
    state[BILL_KEY] = {
        **bill, "changed": bill["changed"] + int(changed), "failed": bill["failed"] + int(failed),
        "before": [*bill["before"], *before],
        "after": [*bill["after"], *(t if t is not None else b for b, t in zip(before, after))],
    }


def _status(bill: dict, stopped: bool) -> tuple[str, str]:
    """(reservation status, edit-log outcome)."""
    from app.services.assistant_credit import FREE_STATUS

    if bill["changed"]:
        return "success", "changed"
    if stopped:
        return "failed", "stopped"
    if bill["failed"]:
        return "failed", "model_error"
    return FREE_STATUS, "unchanged"


def _settle_and_log(bill: dict, user_id: str, session_id: Optional[str], stopped: bool) -> None:
    from app.agents.graph.format_post import wait_writes
    from app.services import assistant_credit
    from app.services.assistant_edit_logs import record_edit
    from app.services.assistant_parts import LOG_PART_JOIN
    from app.services.post_format import QUICK_INSTRUCTIONS

    # A draft write a Stop cut the turn off from may still be committing, its success in its
    # own transaction (format_post._write): settled after it, the first terminal status wins.
    # One still running past the wait keeps the reservation pending: that write charges it on
    # its commit, or it ages out free — never released under a write that then lands.
    status, outcome = _status(bill, stopped)
    reservation = uuid_mod.UUID(bill["id"])
    if wait_writes(bill["id"]):
        held = assistant_credit.settle_sync(reservation, uuid_mod.UUID(str(user_id)), status,
                                            "stopped" if stopped and status == "failed" else None)
    else:
        held = None
    if held == "success" and status != "success":
        outcome = "changed"  # a draft the Stop cut off was written, and charged with it
    record_edit(
        request_id=reservation, user_id=uuid_mod.UUID(str(user_id)), caller=CHAT_FORMAT_CALLER,
        ref_id=session_id, outcome=outcome, instruction=QUICK_INSTRUCTIONS["fix-format"], selected_text=None,
        post_before=LOG_PART_JOIN.join(bill["before"]), reply=None,
        post_after=LOG_PART_JOIN.join(bill["after"]) if bill["changed"] else None,
    )
    logger.info("[GRAPH:format] turn bill %s: %s (changed=%d failed=%d)", bill["id"], status, bill["changed"],
                bill["failed"])


async def close_bill(state: Any, *, stopped: bool = False) -> None:
    """Settle the open reservation (module docstring) and write its edit-log row; the turn bills no chat
    credit. Nothing when none is open."""
    from app.agents.graph.pipeline.usage_state import mark_noop

    bill = _bill(state)
    if bill is None:
        return
    state[BILL_KEY] = None
    mark_noop(state)
    await asyncio.to_thread(_settle_and_log, bill, str(state.get("_user_id") or ""), state.get("_session_id"),
                            stopped)


def close_bill_now(state: Any) -> None:
    """:func:`close_bill` under a Stop: no await on purpose (an awaited thread hop may never run) —
    the settle and its log row are handed to a thread at once, off the shared turn loop."""
    from app.services.loop_safe_locks import run_soon_off_loop

    bill = _bill(state)
    if bill is None:
        return
    state[BILL_KEY] = None
    run_soon_off_loop(_settle_and_log, bill, str(state.get("_user_id") or ""), state.get("_session_id"), True)


async def format_named_posts(state: Any, ids: list, turn: str) -> Optional[tuple[str, bool]]:
    """A FORMAT create that names board posts (the router's regenerate ids; agent v2 refuses ``replaces``
    on a format): those posts formatted in place, as agent v2's edit mode format does
    (``edit_adapters.run_format``: each saved draft written against the version read before the model
    call, "changed elsewhere" on a save meanwhile), never replaced. ``(its reply lines, ran)`` — ran False:
    refused for credits — else None (no named post on the board: the create goes on). Bills as :func:`format_new_post`'s turn does: its own
    reservation unless agent v2's batch or an edit that came first bills."""
    from app.agents.graph.agent_v2.edit_adapters import run_format
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY

    board = {str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, dict)}
    named = [str(i) for i in dict.fromkeys(ids or []) if str(i) in board]
    if not named:
        return None
    bills = not state.get(BATCH_KEY) and not state.get(EDIT_DONE_KEY)
    refused = await open_bill(state, turn) if bills else None
    if refused:
        return refused, False
    try:
        result = await run_format(state, named, localized=False)  # create_finalize says it
    except BaseException:
        if bills:
            close_bill_now(state)
        raise
    if bills:
        await close_bill(state)
    return result.text, True


# ── A new post from the user's text ──────────────────────────────────────────


def _format(user_id: str, chosen: list[str]) -> Any:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.post_format import POST_FORMAT_INSTRUCTIONS, UserFormat, user_format

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id))) if user_id else None
        return user_format(db, user, chosen) if user is not None else UserFormat(POST_FORMAT_INSTRUCTIONS)
    finally:
        db.close()


#: Where an asked thread breaks, coarsest first, each with the joiner that puts its pieces back together.
_PART_BREAKS = ((re.compile(r"\n\s*\n"), "\n\n"), (re.compile(r"\n"), "\n"), (re.compile(r"(?<=[.!?…])\s+"), " "))


def _grouped(units: list[str], count: int, joiner: str) -> list[str]:
    """``units`` in order as ``count`` parts of about equal length (fewer units: one part each)."""
    if len(units) <= count:
        return units
    total = sum(len(u) for u in units)
    groups: list[list[str]] = [[]]
    done = 0
    for i, unit in enumerate(units):
        due = done >= total * len(groups) / count or len(units) - i <= count - len(groups)
        if groups[-1] and due and len(groups) < count:
            groups.append([])
        groups[-1].append(unit)
        done += len(unit)
    return [joiner.join(g) for g in groups]


def asked_parts(text: str, count: Optional[int]) -> list[str]:
    """The text of an asked thread as its parts: ``count`` parts (``thread_parts``) at its paragraphs, else
    its lines, else its sentences — the coarsest that gives enough; no count: one part a paragraph (else a
    line). Every word kept, in order."""
    units, joiner = [text.strip()], "\n\n"
    for pattern, joiner in _PART_BREAKS:
        units = [u.strip() for u in pattern.split(text) if u.strip()]
        if len(units) >= (count or 2):
            break
        if count is None and joiner == "\n":  # no count: never down to sentences
            break
    return _grouped(units, count, joiner) if count else units


def fitted_parts(norm: Any, text: str) -> tuple[Optional[list[str]], bool]:
    """``(thread parts or None, split by code)``: the formatted text as one post, or as a thread — the one
    asked (:func:`asked_parts`: its part count, else its paragraphs), or one its length needs when it runs
    past a hard cap on a network that threads — each part over the per-part cap split where it breaks
    (``part_split.split_to_fit``). Never a word dropped: a post that cannot be split stays whole."""
    from app.agents.graph.pipeline.versions import account_threads
    from app.agents.tools.post_limits import counting_platform
    from app.services.post_length import post_length
    from app.services.sessions.part_split import split_to_fit

    cap = norm.char_limit
    platform = counting_platform(norm.content_platform)
    over = bool(cap) and post_length(platform, text) > cap
    if norm.is_thread:
        parts = asked_parts(text, norm.thread_parts)
    elif over and not norm.char_limit_is_default and account_threads(platform, {}):
        parts = [text]
    else:
        return None, False
    split = False
    if cap:
        fitted = split_to_fit(parts, cap, platform)
        if fitted:
            split, parts = len(fitted) > len(parts), fitted
    return (parts, split) if len(parts) >= 2 else (None, False)


async def format_new_post(ctx: Any, slug: str, norm: Any, index: int) -> dict[str, Any]:
    """``run_one_post``'s FORMAT post: the user's text (``norm.plan.source_text``) fixed and formatted by
    ``post_format`` and staged as a new post (``persist_new_post``), never a writer. Its result is a
    writer's (``success``, ``post_id``) marked ``own_text``, so its versions are made by code."""
    from app.agents.graph.pipeline.lean_length import over_delivery
    from app.agents.graph.pipeline.thread_fit import fit_note
    from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE
    from app.agents.shared.turn_skills import called_ids, record_format
    from app.agents.tools.post_core import persist_new_post
    from app.services.post_format import format_texts

    state = ctx.state
    source = str(norm.plan.source_text or "").strip()
    if not source:
        return {"success": False, "reason": NO_TEXT_REASON}
    user_id = str(state.get("_user_id") or "")
    pre = state.get(PREFORMATTED_KEY)
    if isinstance(pre, dict) and pre.get("source") == source and isinstance(pre.get("text"), str):
        new_text = pre["text"].strip()
    else:
        fmt = await asyncio.to_thread(_format, user_id, called_ids(state))
        record_format(state, fmt.skill)
        try:
            result = await format_texts([source], fmt.rules, action="fix-format", user_id=user_id or None)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[GRAPH:format] the formatter failed on a new post")
            note(state, [source], [None], failed=True)
            return {"success": False, "reason": MODEL_FAILED_REASON}
        new_text = (result.texts[0].new_text or "").strip()
    changed = bool(new_text) and new_text != source
    text = new_text if changed else source
    parts, split = fitted_parts(norm, text)
    if norm.char_limit is None and over_delivery(norm, parts or [text]):  # a paid X post over X's 25,000
        note(state, [source], [None], failed=True)
        return {"success": False, "reason": CHAR_LIMIT_FAILURE}
    note(state, [source], [text if changed else None])
    post = persist_new_post(
        state, parts[0] if parts else text, parts, slug,
        requested_char_limit=norm.plan.user_char_limit, planned_ordinal=index,
        content_platform=norm.content_platform, slot=norm.replace_slot,
    )
    logger.info("[GRAPH:format] new post %s formatted: changed=%s parts=%s", post["id"], changed,
                len(parts) if parts else 1)
    out: dict[str, Any] = {"success": True, "post_id": post["id"], "own_text": True}
    if parts and (split or norm.thread_parts is not None):
        out["fit_note"] = fit_note(norm.thread_parts, len(parts), norm.char_limit or 0, split, True)
    return out


async def format_text_post(ctx: Any, text: str, formatted: Optional[str] = None):
    """The user's ``text`` put on the board as a new formatted post, the whole create path (accounts,
    numbering, versions, the reply) with no model but the formatter: agent v2's create ``source="format"``
    (``adapters.run_create``). ``formatted``: ``text`` already formatted by the caller's own call, so no
    model runs here. An async generator of its chips and, last, its ``ActionResult``. The caller bills
    (:func:`open_bill` before, :func:`close_bill` after)."""
    from app.agents.graph.agent_v2.actions import CreateAction
    from app.agents.graph.agent_v2.adapters import run_create

    action = CreateAction(kind="create", brief="", source="format", my_text=text)
    if formatted is not None:
        ctx.state[PREFORMATTED_KEY] = {"source": text.strip(), "text": formatted}
    try:
        async for item in run_create(ctx, action, {}):
            yield item
    finally:
        if formatted is not None:
            ctx.state[PREFORMATTED_KEY] = None


__all__ = [
    "BATCH_KEY", "BILL_KEY", "NOT_RUN_LINE", "PREFORMATTED_KEY", "bill_open", "close_bill", "close_bill_now",
    "fitted_parts", "format_named_posts", "format_new_post", "format_text_post", "is_format", "note", "open_bill",
]
