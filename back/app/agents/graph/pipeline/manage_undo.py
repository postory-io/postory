"""The manage branch's undo (``restore_last``): the last change, or a named post's previous version.

What to take back is ``tools/post_undo``'s; this runs it — an edited post gets its earlier
text back as a staged edit, a removed post comes back — and words the result by the posts'
places on the board. An added post is not archived here: every archive is an offer,
so it is handed back (``to_archive``) for the archive offer, archived
(a queued one cancelled in the calendar too) only by its click.

The deliveries the last change queued (its ``scheduled`` half, ``schedule_undo``) are cancelled first, each
still queued, the post a draft again: one undo of "shorten post 1 and schedule it tomorrow" takes back both;
a second undo queues them again.

A change to a post's accounts, versions or settings (the last change's ``setup`` half, AGENT
D4) comes back after its text, in that order: the text through History, put on the board at
once (``edit_first.apply_staged_edits``) so the setup write carries both onto the saved draft;
then the setup fields whole, all or nothing; then each account it had cancelled is queued
again, at its old time or its next slot (``setup_restore``). The reply says what the restore itself
changed, per account (added, taken off, its own or the shared text, settings put back), from the
restore's own record, and what it could not queue again. In an AI app's chat an undo that would
queue a post again is refused with the reason (``schedule_ops.drafts_only``): its turns never place a post.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.agents.tools.post_core_manage import restore_last_archived_core
from app.agents.tools.post_undo import stage_revert, undo_targets

logger = logging.getLogger(__name__)


def _places(ids: list[str], board: list[str]) -> list[int]:
    return sorted(board.index(i) + 1 for i in ids if i in board)


def _posts(places: list[int]) -> str:
    if len(places) == 1:
        return f"post {places[0]}"
    return "posts " + ", ".join(str(n) for n in places[:-1]) + f" and {places[-1]}"


async def run_undo(state: Any, post_id: Optional[str] = None) -> dict[str, Any]:
    """The manage op's result: ``success`` with ``line`` (what was taken back, '' when only the
    offer is left) and ``to_archive`` (the added board posts to offer), or ``code``
    ``nothing_to_restore``."""
    targets = undo_targets(state, post_id)
    if not any(targets.values()):
        if post_id:
            return {"success": False, "error": "That post has no earlier version in this chat."}
        return {"success": False, "code": "nothing_to_restore",
                "error": "There's nothing to undo in this chat."}
    from app.agents.graph.pipeline.schedule_ops import drafts_only

    setup = targets.get("setup") or []
    if drafts_only(state) and any(e.get("cancelled") for e in setup):
        board = [str(p.get("id")) for p in state.get("posts") or []]
        which = _posts(_places([str(e.get("post_id")) for e in setup if e.get("cancelled")], board))
        return {"success": False, "ask": True, "code": "drafts_only",
                "error": (f"An AI app started this chat, so I can't undo that here: it would queue {which} again, "
                          "and this chat only saves drafts. Undo it from the calendar or the post's card.")}
    board_ids = {str(p.get("id")) for p in state.get("posts") or []}
    to_archive = [str(t) for t in targets["archive"] if str(t) in board_ids]
    lines: list[str] = []
    notes: list[str] = []
    restored_ids: list[str] = []
    baselines: dict = {}
    if setup:
        # Checked on the board as found, before any History text (and that copy's versions) goes on it: a post
        # whose setup can't come back keeps its text too.
        from app.agents.graph.pipeline.setup_restore import check_sent

        refused, baselines = await check_sent(state, setup)
        if refused:
            gone = {str(o["post_id"]) for o in refused}
            board = [str(p.get("id")) for p in state.get("posts") or []]
            notes += [_refusal_note(state, o, board) for o in refused]
            targets = {**targets, "revert": [(pid, v) for pid, v in targets["revert"] if str(pid) not in gone]}
            setup = [e for e in setup if str(e.get("post_id")) not in gone]
    unqueued: list[dict] = []
    if targets.get("scheduled"):
        # The deliveries the change queued, first: the post a draft again before its text and setup come back.
        from app.agents.graph.pipeline.schedule_undo import cancel_scheduled

        unqueued = await cancel_scheduled(state, targets["scheduled"])
        board = [str(p.get("id")) for p in state.get("posts") or []]
        done = [o["post_id"] for o in unqueued if o["cancelled"]]
        if done:
            places = _places(done, board)
            lines.append(f"{_posts(places)} {'is' if len(places) == 1 else 'are'} no longer scheduled")
        for outcome in unqueued:
            if outcome["kept"]:
                from app.agents.graph.schedule_finalize import _nets

                n = _places([outcome["post_id"]], board)
                nets = _nets(state, [k["connection_id"] for k in outcome["kept"]]) or "that account"
                notes.append(f"I couldn't unschedule {_posts(n) if n else 'that post'} on {nets}: "
                             "it's publishing or already went out.")
    reverted = [pid for pid, version in targets["revert"] if stage_revert(state, pid, version)]
    if reverted:
        board = [str(p.get("id")) for p in state.get("posts") or []]
        places = _places(reverted, board)
        lines.append(f"{_posts(places)} {'is' if len(places) == 1 else 'are'} back to "
                     f"{'its previous version' if len(places) == 1 else 'their previous versions'}")
    if setup:
        setup_lines, setup_notes = await _undo_setup(state, setup, reverted, baselines)
        lines += setup_lines
        notes += setup_notes
    if unqueued:
        from app.agents.graph.pipeline.schedule_undo import record_redo

        record_redo(state, unqueued)  # after the setup restore's own record: a second undo queues them again
    if targets.get("media"):
        # The media a chat step changed (a photo put on, media taken off, an alt): only what it did.
        from app.agents.graph.pipeline.media_undo import restore_media

        done, media_notes = await restore_media(state, targets["media"])
        notes += media_notes
        if done:
            board = [str(p.get("id")) for p in state.get("posts") or []]
            places = _places(done, board)
            lines.append(f"the media on {_posts(places)} {'is' if len(places) == 1 else 'are'} back as before")
    if targets.get("chat"):
        # The chat's accounts from before a change of its account set; its posts came back above.
        if await _restore_chat(state, targets["chat"][0]):
            lines.append("this chat's accounts are back as before")
    if targets["restore"]:
        restored = restore_last_archived_core(state, targets["restore"])
        if restored.get("success"):  # its calendar half: manage's restore_saved after the ops
            restored_ids = [str(i) for i in targets["restore"]]
            board = [str(p.get("id")) for p in state.get("posts") or []]
            lines.append(f"brought back {_posts(_places(targets['restore'], board))}")
    if not lines and to_archive and not notes:
        return {"success": True, "line": "", "to_archive": to_archive, "restored_ids": []}
    if not lines:
        return {"success": False, "error": " ".join(notes) or "I couldn't undo that — the posts changed since."}
    text = "; ".join(lines)
    line = f"Undone: {text}." if not post_id else f"{text[:1].upper()}{text[1:]}."
    logger.info("[GRAPH:manage] undo: %s", line)
    return {"success": True, "line": line, "note": " ".join(notes), "restored_ids": restored_ids,
            "to_archive": to_archive}


async def _restore_chat(state: Any, ids: list) -> bool:
    """The chat's account keys put back to ``ids`` (``account_set.restore_chat``); False when unread."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.account_set import CHAT_KEYS, restore_chat

    user_id = state.get("_user_id")
    if not user_id:
        return False

    def run() -> Optional[dict]:
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == user_id).first()
            if user is None:
                return None
            work = {key: state.get(key) for key in CHAT_KEYS}
            return work if restore_chat(db, user, work, ids) else None
        finally:
            db.close()

    try:
        keys = await run_off_loop(run)
    except Exception:  # noqa: BLE001 — the posts' undo stands
        logger.exception("[GRAPH:manage] undo: the chat's accounts did not come back")
        return False
    if not keys:
        return False
    for key, value in keys.items():
        state[key] = value
    return True


#: Why a post's setup could not come back (``card_change`` codes and ``setup_restore``'s own).
_REFUSED = {
    "publishing": "it's publishing right now — ask me again in a minute",
    "account_sent": "it already went out on {nets}, which can't be taken back here",
    "version_sent": "its text already went out on {nets}",
    "drafts_only": ("an AI app started this chat, so I can't cancel its queued delivery on {nets} here — "
                    "cancel it from the calendar first"),
    "cancel_failed": "it's already going out on {nets}",
    "account_not_found": "an account it went to isn't connected anymore",
    "multipart_unsupported": "it's a thread now, and an account it went to doesn't take threads",
}


def _refusal_note(state: Any, outcome: dict, board: list[str]) -> str:
    """The note for a post whose setup could not come back (:data:`_REFUSED`)."""
    from app.agents.graph.schedule_finalize import _nets

    n = _places([outcome["post_id"]], board)
    reason = _REFUSED.get(outcome.get("code"), "it changed since").format(
        nets=_nets(state, outcome.get("connection_ids") or []) or "that account")
    return f"I couldn't put {_posts(n) if n else 'that post'}'s accounts and settings back: {reason}."


async def _undo_setup(state: Any, entries: list[dict], reverted: list[str],
                      baselines: Optional[dict] = None) -> tuple[list[str], list[str]]:
    """The setup half (module docstring): ``(lines, notes)`` — what came back, and what did not (each
    account not queued again, each post refused)."""
    from app.agents.graph.pipeline.edit_first import apply_staged_edits
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.graph.pipeline.setup_restore import restore_setup
    from app.agents.graph.schedule_finalize import _nets, _when

    if any(str(e.get("post_id")) in reverted for e in entries):
        apply_staged_edits(state)  # the text first, on the board: the setup write carries it to the draft
    from app.agents.graph.pipeline.setup_undo import setup_before

    found = {str(p.get("id")): setup_before(p) for p in state.get("posts") or [] if isinstance(p, dict)}
    # A post whose entry only re-queues (an undo of an unschedule, ``schedule_undo.record_redo``): no setup line.
    moved = {str(e.get("post_id")) for e in entries if found.get(str(e.get("post_id"))) != (e.get("before") or {})}
    outcomes = await restore_setup(state, entries, baselines)
    board = [str(p.get("id")) for p in state.get("posts") or []]

    def who(cid: Any) -> str:
        return _label(state, cid) or _nets(state, [cid]) or "that account"

    lines: list[str] = []
    notes: list[str] = []
    done = [o["post_id"] for o in outcomes if o.get("code") == "ok" and str(o["post_id"]) in moved]
    said = _setup_lines(state, done, board, who)
    if said:
        lines += said
    elif done:
        places = _places(done, board)
        lines.append(f"{_posts(places)}'s accounts, text versions and settings are back as they were"
                     if len(places) == 1 else
                     f"the accounts, text versions and settings of {_posts(places)} are back as they were")
    for outcome in outcomes:
        n = _places([outcome["post_id"]], board)
        post = _posts(n) if n else "that post"
        for row in outcome.get("requeued") or []:
            when = _when(state, row.get("at"), False)
            lines.append(f"{post} is queued again on {who(row.get('connection_id'))} for {when}"
                         + (" (its old time had passed, so its next free slot)" if row.get("slot") else ""))
        missed = outcome.get("not_requeued") or []
        if missed:
            notes.append(f"I couldn't queue {post} on {', '.join(who(c) for c in missed)} again — "
                         "queue it from its card.")
        if outcome.get("code") != "ok":
            notes.append(_refusal_note(state, outcome, board))
    return lines, notes


def _setup_lines(state: Any, done: list[str], board: list[str], who) -> list[str]:
    """What the restore did to each post in ``done``, from its own record (the before-state it wrote,
    ``setup_undo.TURN_SETUP_UNDO_KEY``) against the board it left — the receipt's rows
    (``setup_receipt.post_changes``), never the direction of the change it took back: a typed "undo" after
    a receipt's Undo takes Threads off again, and a line that said only "back as it was" let the reply
    say "with Threads included again". [] when no post's rows show a change."""
    from app.agents.graph.pipeline.setup_receipt import post_changes
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY

    posts = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
    records = {str(e.get("post_id")): e for e in state.get(TURN_SETUP_UNDO_KEY) or [] if isinstance(e, dict)}
    lines: list[str] = []
    for post_id in done:
        post, record = posts.get(str(post_id)), records.get(str(post_id))
        rows = post_changes(state, post, record) if post is not None and record is not None else []
        said: list[str] = []
        for row in rows:
            name = who(row["connection_id"])
            if row["change"] == "added":
                said.append(f"{name} added")
            elif row["change"] == "removed":
                said.append(f"{name} taken off")
            elif row["change"] == "own_text":
                said.append(f"{name} on its own text")
            elif row["change"] == "shared_text":
                said.append(f"{name} on the shared text")
            else:
                said.append(f"{name}'s {', '.join(k.replace('_', ' ') for k in row.get('keys') or [])} put back")
        if said:
            n = _places([str(post_id)], board)
            lines.append(f"{_posts(n) if n else 'that post'} is back as it was: {'; '.join(said)}")
    return lines


__all__ = ["run_undo"]
