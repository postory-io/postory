"""A stopped turn's calendar actions, put back.

A schedule or placement commits on a worker thread a Stop never stops: what it did is
mirrored to Redis as it lands (``in_progress.add_in_progress_action``). The rescue
(``agent_run_rescue``) waits for that thread, then applies the mirror as the turn's own
finalize would have — each board post its draft (``saved_draft_id``: a resend reuses it,
never a second draft), the posts an op added, the receipt cards — and closes the turn
with what was really done: 'Stopped — but post 1 was already scheduled for …'.

:func:`undo_delta` then records what the stopped turn changed as the chat's last change,
as the runner's merge does for a finished one, so "undo" takes back that turn's work.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

_HEAD = {"cancelled": "Stopped", "timeout": "This took too long and was stopped",
         "failed": "Something went wrong and I stopped early"}
_UNDO = ("scheduled", "queued", "retried")


def rescue_actions(session_id: str, state: dict, delta: dict[str, Any], reason: str) -> Optional[str]:
    """Apply the stopped turn's mirrored actions into ``delta``; the closing line, or None
    when it committed nothing. Blocking (it waits for the action's thread): run off the loop."""
    from app.agents.graph.pipeline.schedule_board import settle_board
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, take_board_posts
    from app.agents.graph.pipeline.schedule_targets import number_results
    from app.agents.graph.pipeline.schedule_undo import TURN_SCHEDULED_KEY, record_scheduled
    from app.agents.graph.schedule_finalize import build_cards, log_cards
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.agents.tools.in_progress import get_in_progress_actions, wait_until_idle
    from app.agents.tools.post_undo import OPENED_TO_CHANGE
    from app.services.post_restore_order import insert_restored_post

    wait_until_idle(session_id)
    entries = [e for e in get_in_progress_actions(session_id) if isinstance(e, dict)]
    results = [r for e in entries for r in e.get("results") or [] if isinstance(r, dict)]
    if not results:
        return None
    marks: dict[str, dict] = {}
    accounts: dict[str, str] = {}
    for entry in entries:
        marks.update(entry.get("marks") or {})
        accounts.update(entry.get("accounts") or {})
    keys = ("posts", "archived_posts", ACTION_CARDS_LOG_KEY)
    view = {**state, **{k: delta[k] for k in keys if k in delta}}
    view[SCHEDULE_ACCOUNTS_KEY] = {**(view.get(SCHEDULE_ACCOUNTS_KEY) or {}), **accounts}
    posts = list(view.get("posts") or [])
    have = {str(p.get("id")) for p in posts}
    opened = {str(r.get("session_post_id")) for r in results if r.get("code") == "opened"}
    for post in take_board_posts(results):
        if str(post.get("id")) not in have:
            if str(post.get("id")) in opened:
                post[OPENED_TO_CHANGE] = True  # the user's own calendar post: undo never archives it
            insert_restored_post(posts, post)  # a restored card at its kept place, any other last
    view["posts"] = [{**p, **marks.get(str(p.get("id")), {})} for p in posts]
    number_results(view, results)
    settle_board(view, results)
    # A card the turn already logged (its finalize ran before it died) is not logged twice.
    logged = {_card_key(c) for e in view.get(ACTION_CARDS_LOG_KEY) or [] for c in e.get("cards") or []}
    cards = [c for c in build_cards(view, results)
             if _card_key(c) not in logged]
    log_cards(view, cards)
    for result in results:  # a Stop between the commit and the state's own record leaves only the mirror
        record_scheduled(view, result)
    for key in (*keys, TURN_SCHEDULED_KEY):
        if view.get(key) is not state.get(key):
            delta[key] = view[key]
    return stopped_line(view, results, reason)


def _made_since(entry: dict, started_at: Any) -> bool:
    """A History entry written at or after ``started_at`` (the turn's record; a naive stamp is UTC)."""
    try:
        at = datetime.fromisoformat(str(entry.get("archived_at")))
        return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp() >= float(started_at)
    except (TypeError, ValueError):
        return False


def undo_delta(state: dict, delta: dict[str, Any], created: list[dict], updates: list[dict],
               archived_ids: set[str]) -> dict[str, Any]:
    """The state delta that records what the stopped turn changed (``post_undo.change_delta``), from the
    board ``delta`` leaves, its media and schedule records folded in and cleared as the runner does.

    ``state`` is the board as stored, which may already hold part of the turn: a post it archived, a thread
    it edited. ``created``, ``updates`` and ``archived_ids`` (the turn's progress mirror) name those, so the
    comparison starts from the board without them. No record for a turn that changed nothing, or that had
    merged and wrote its own: the older one stays."""
    from app.agents.graph.agent_v2.executor import stopped_setup
    from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY
    from app.agents.graph.pipeline.schedule_undo import TURN_SCHEDULED_KEY
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.tools.post_undo import change_delta
    from app.services.turn_recovery import TURN_OUTCOME_KEY

    media = state.get(TURN_MEDIA_UNDO_KEY) or []
    scheduled = delta.get(TURN_SCHEDULED_KEY) or state.get(TURN_SCHEDULED_KEY) or []
    folded: dict[str, Any] = {key: None for key, rows in
                              ((TURN_MEDIA_UNDO_KEY, media), (TURN_SCHEDULED_KEY, scheduled)) if rows}
    turn, outcome = (value if isinstance(value, dict) else {}
                     for value in (state.get(TURN_RECORD_KEY), state.get(TURN_OUTCOME_KEY)))
    if turn.get("task_id") and outcome.get("task_id") == turn["task_id"]:
        return folded
    made = {str((p or {}).get("id")) for p in created}
    gone = {str(i) for i in archived_ids} - made
    edited = {str(u["post_id"]) for u in updates if (u or {}).get("post_id")}
    kept: list[dict] = []
    taken_off: list[dict] = []
    for entry in state.get("archived_posts") or []:
        if str(entry.get("id")) in gone:
            taken_off.append(entry)
        elif not (str(entry.get("original_post_id")) in edited and _made_since(entry, turn.get("started_at"))):
            kept.append(entry)
    start = {**state, "posts": [*(state.get("posts") or []), *taken_off], "archived_posts": kept,
             TURN_MEDIA_UNDO_KEY: None, TURN_SCHEDULED_KEY: None}
    return {**folded, **change_delta(
        start, delta.get("posts", state.get("posts")) or [],
        delta.get("archived_posts", state.get("archived_posts")) or [],
        setup=stopped_setup(state), media=media, scheduled=scheduled)}


def _card_key(card: dict) -> tuple:
    return (card.get("kind"), card.get("action"), card.get("post_id"), tuple(card.get("scheduled_post_ids") or ()))


def _per_post(results: list[dict]) -> list[dict]:
    """One result per post, outcome and time: a move or schedule commits one result per
    delivery (X, then Bluesky), said once naming both ("post 1 was already
    moved …; post 1 was already moved …")."""
    from app.agents.graph.schedule_finalize import _merge_cancels

    merged: dict[tuple, dict] = {}
    for r in _merge_cancels([r for r in results if r.get("ok")]):
        key = (r.get("code"), r.get("board_n") or r.get("post_id") or id(r), r.get("at"))
        first = merged.setdefault(key, {**r, "connection_ids": []})
        first["connection_ids"] += [c for c in r.get("connection_ids") or [] if c not in first["connection_ids"]]
    return list(merged.values())


def stopped_line(state: Any, results: list[dict], reason: str) -> Optional[str]:
    """'Stopped — but post 1 was already moved to Tue Nov 24, 10:00 on X, Bluesky. Posts 2 and 3
    weren't moved.' — from the committed results' codes and the ops the Stop cut off
    (``schedule_ops.run_plan``'s ``stopped`` result), never words."""
    from app.agents.graph.schedule_finalize import _nets, _posts_named, _when
    from app.agents.graph.schedule_refusals import not_done_line

    clauses, undo, done_ns = [], [], set()
    for r in _per_post(results):
        n, code = r.get("board_n"), r.get("code")
        nets = _nets(state, r.get("connection_ids") or [])
        on, when = (f" on {nets}" if nets else ""), _when(state, r.get("at"), False)
        done = {
            "scheduled": f"was already scheduled for {when}{on}", "queued": f"was already queued for {when}{on}",
            "retried": f"was already set to go out again {when}{on}", "moved": f"was already moved to {when}{on}",
            "cancelled": f"was already cancelled{on}", "archived": "was already moved to the archive",
            "draft_saved": "was already saved to drafts", "deleted": "was already deleted",
            "duplicated": "was already copied", "opened": "is on the board now",
        }.get(code)
        if done:
            clauses.append(f"{f'post {n}' if n else 'a post'} {done}")
            done_ns.add(n)
            if code in _UNDO and n:
                undo.append(n)
    if not clauses:
        return None
    line = f"{_HEAD.get(reason, _HEAD['failed'])} — but {'; '.join(dict.fromkeys(clauses))}."
    if undo:
        line += f' Say "cancel {_posts_named(undo, False)}" to undo {"it" if len(undo) == 1 else "them"}.'
    stopped = next((r.get("params") or {} for r in results if r.get("code") == "stopped"), {})
    if not_done := not_done_line(stopped, done_ns):
        line += f" {not_done}"
    return line


__all__ = ["rescue_actions", "stopped_line", "undo_delta"]
