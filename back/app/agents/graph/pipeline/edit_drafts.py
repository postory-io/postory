"""A chat edit of a saved card reaches its saved draft in the same turn.

A board card the user saved (``saved_draft_id``) is that draft from then on: a card
edit writes it live (``sessions/posts._mirror_saved_draft``). An EDIT or THREAD_EDIT
turn changes the board post in session state only — its staged update
(``_pending_update:<id>``, merged after the run by ``agent_runner``) or the thread
core's direct write — so /drafts, Edit & Schedule, the scheduled post and the
publisher kept the old text and versions until the next Save or Queue.

After the edit branch and D7's per-network re-adapt (``edit_versions``) ran, each
board post whose saved draft is behind it (``saved_revision`` != ``updated_at``, the
board as the merge will leave it) is written onto that draft through the Save's own
path (``studio_drafts.update_session_draft``: text, parts, account, the accounts it
goes to and each one's own version) and marked saved at that revision — on its
staged update (``merge_post_update`` copies ``saved_revision``) or on the board post.

A refusal — 409 while a delivery is publishing, 400 for a thread or a limit the
draft's accounts cannot take — leaves the draft as it was and the card ahead of it
(a later Save tries again), and the turn's reply says so: never a silent split.
A draft gone since (deleted, archived, published) is left alone, as a card edit does.

A ``generate_post`` request's turn writes the drafts it and its ``reply_to`` chain made, alone
(``post_generation_receipts.chain_posts``): another card behind its draft is the user's own edit and
waits for their turn.

A create turn's replacement that took over its target's draft (``_pending_post:<id>``
carrying ``saved_draft_id``, ``regeneration.carry_entries``) is written the
same way, from ``create_place`` before its placement; one whose draft is gone loses
the marks, so the placement saves it as the new post it is. That write is guarded by the
draft's edit version read before the writers ran (``regeneration.capture_draft_versions``):
a draft saved meanwhile in the Calendar, an AI app or the API keeps that save — 409
``post_changed``, the ``changed`` outcome: the card takes the draft as it is now and the new
text goes to its Post history, as ``draft_pull`` settles a card and draft that both moved,
and the reply says so. Left behind its draft, the next turn's
write would have put the new text over the save unasked.

Every other write here — an edit's, a thread edit's, an undo's, a fix's — is guarded the same
way by the draft's version as the turn's start read it (``posts_workflow.entry_shortcut``:
the read that pulls a draft edited elsewhere onto its card), :data:`TURN_DRAFT_VERSIONS_KEY`.
The edit model runs seconds after that read: a save made meanwhile in the Calendar composer
or over the API is kept — the card takes it, the edit goes to its Post history and the reply
offers to apply the edit again. The turn's own writes move the version on
(:func:`note_draft_version`: this module's writes and the card changes',
``card_change.CardChangeResult.edit_version``), so a turn that writes a draft twice is never
refused by its own first write.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from app.services import generation_scope
from app.services.sessions.post_updates import merge_post_update
from app.services.studio_placement import PLACED_AT_KEY

logger = logging.getLogger(__name__)

_PENDING_UPDATE = "_pending_update:"
_PENDING_POST = "_pending_post:"

#: The reply's line for a draft mid-publish (409).
PUBLISHING_NOTE = (
    "This post is being published right now, so its saved copy in your drafts and calendar "
    "keeps the earlier text — the edit is only here in the chat."
)
#: The reply's line for a replacement whose draft was saved elsewhere while the writer ran (409 ``post_changed``).
CHANGED_NOTE = (
    "Your saved post was changed while I was writing, so it keeps that version — "
    "the new text is in Post history."
)
#: :data:`CHANGED_NOTE` when the save touched nothing the card shows (its first comment): the card stays ahead.
CHANGED_KEPT_NOTE = (
    "Your saved post was changed while I was writing, so it keeps that version — "
    "the new text is only here in the chat."
)
#: An edit's (or undo's) write refused because the draft was saved elsewhere since the turn read it:
#: the card took that save and the edit went to Post history. ``{post}`` is "Post N" or "This post".
EDIT_CHANGED_NOTE = (
    "{post} was saved elsewhere while I was working on it, so it keeps that save and my edit is in "
    "Post history. Say “apply it again” to make the edit on the saved version."
)
#: :data:`EDIT_CHANGED_NOTE` when the save touched nothing the card shows (its first comment): the card keeps
#: the edit, its saved copy the save.
EDIT_CHANGED_KEPT_NOTE = (
    "{post} was saved elsewhere while I was working on it, so its saved copy keeps that save — my edit "
    "is only here in the chat until you save the post."
)
#: ``{saved draft id: posts.guards.edit_version}`` — each saved draft as this turn last read or wrote it
#: (module docstring). Reset by ``routing.domain_entry_node``, read by ``posts_workflow.entry_shortcut``.
TURN_DRAFT_VERSIONS_KEY = "_turn_draft_edit_versions"
#: The reply's line for any other refusal; ``{reason}`` is the save's own message.
REFUSED_NOTE = (
    "Your saved post couldn't take this edit, so it keeps the earlier text — the edit is "
    "only here in the chat. {reason}"
)


def _board_after_turn(state: Any) -> list[tuple[dict, Optional[str]]]:
    """``(post as the run's merge will leave it, its staged-update key or None)``."""
    now = datetime.now(timezone.utc).isoformat()
    board = []
    for post in state.get("posts") or []:
        if not isinstance(post, dict) or not post.get("id"):
            continue
        key = f"{_PENDING_UPDATE}{post['id']}"
        update = state.get(key)
        if isinstance(update, dict) and "content" in update:
            board.append((merge_post_update(post, update, update.get("updated_at") or now), key))
        else:
            board.append((post, None))
    every = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    for key in [k for k in every if str(k).startswith(_PENDING_POST)]:
        post = state.get(key)
        if isinstance(post, dict) and post.get("id") and post.get("saved_draft_id"):
            board.append((post, key))
    return board


def _behind(post: dict) -> bool:
    return bool(post.get("saved_draft_id")) and post.get("saved_revision") != post.get("updated_at")


def _write(user_id: str, state: dict, posts: list[dict],
           live: Optional[dict] = None,
           expected: Optional[dict[str, str]] = None,
           changed: Optional[dict] = None,
           written: Optional[dict] = None) -> dict[str, tuple[str, Optional[str]]]:
    """``{board post id: (outcome, reason)}`` on one worker thread — ``saved``,
    ``gone``, ``changed`` (the draft no longer has the edit version ``expected`` names for
    the post), ``publishing`` or ``refused`` (its message). ``live`` gets each saved
    draft's live deliveries, ``[(scheduled_at, account id)]``; ``changed`` each changed
    draft as it is now (``draft_pull.draft_card``); ``written`` each saved draft's new
    edit version, ``{draft id: version}``."""
    import uuid

    from fastapi import HTTPException

    from app.services.coded_http_error import POST_CHANGED, POST_NOT_IN_GENERATION, POST_STATUS_CHANGED
    from app.services.post_generations import BUDGET_EXCEEDED

    from app.agents.graph.pipeline.thread_part_media import merges_of, origin_of
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.studio_actions import saved_draft
    from app.services.studio_drafts import update_session_draft

    outcomes: dict[str, tuple[str, Optional[str]]] = {}
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return outcomes
        for post in posts:
            draft, _gone = saved_draft(db, user, post)
            if draft is None:
                outcomes[post["id"]] = ("gone", None)
                continue
            try:
                # A thread edit that removed, added or moved parts: each part's media go with it.
                update_session_draft(db, user, state, post, draft, origin=origin_of(state, post["id"]),
                                     merges=merges_of(state, post["id"]),
                                     expect_edit_version=(expected or {}).get(post["id"]))
            except HTTPException as exc:
                db.rollback()
                reason = exc.detail if isinstance(exc.detail, str) else None
                if getattr(exc, "code", None) == POST_CHANGED:
                    outcomes[post["id"]] = ("changed", None)
                    if changed is not None:
                        from app.services.sessions.draft_pull import draft_card

                        db.refresh(draft)
                        changed[post["id"]] = draft_card(draft)
                elif getattr(exc, "code", None) in (POST_STATUS_CHANGED, POST_NOT_IN_GENERATION, BUDGET_EXCEEDED):
                    outcomes[post["id"]] = ("refused", reason)  # a generation's run (its own words)
                else:
                    outcomes[post["id"]] = ("publishing" if exc.status_code == 409 else "refused", reason)
                continue
            except Exception:
                logger.exception("[GRAPH:edit] saved draft %s not updated", draft.id)
                db.rollback()
                outcomes[post["id"]] = ("refused", None)
                continue
            outcomes[post["id"]] = ("saved", None)
            from app.services.publish_credits import queued_prices

            costs = queued_prices(db, user, draft)
            priced = [cost for cost in costs if cost["x_root_link_surcharge"] > 0]
            if priced:
                cost = priced[0]
                outcomes[post["id"]] = ("saved", f"Publishing this link on X costs {cost['credits_per_delivery']:g} "
                    f"credits per account ({cost['base_credits']:g} + {cost['x_root_link_surcharge']:g}). "
                    "Put the link in the first comment to avoid the extra credits.")
            if written is not None:
                written[str(draft.id)] = _version_now(db, draft)
            if live is not None:
                from app.agents.graph.pipeline.schedule_ops import _live_deliveries

                live[post["id"]] = [(row.scheduled_at, str(row.social_connection_id))
                                    for row in _live_deliveries(db, user, draft.id) if row.scheduled_at]
    finally:
        db.close()
    return outcomes


def _version_now(db, draft) -> Optional[str]:
    """The draft's edit version as this write left it; None when it cannot be read (its next write in the
    turn then checks nothing)."""
    from app.services.posts.guards import edit_version

    try:
        db.refresh(draft)
        return edit_version(draft)
    except Exception:  # noqa: BLE001 — the write stands
        logger.exception("[GRAPH:edit] edit version of draft %s not read", draft.id)
        db.rollback()
        return None


async def write_saved_drafts(state: Any, in_drafts: Optional[list] = None) -> list[str]:
    """Write each saved card this turn's edit moved ahead onto its draft (module
    docstring); the notes the reply owes for the ones refused. ``in_drafts`` gets the new
    posts (``_pending_post``) written onto a draft that is neither dated nor scheduled: a
    redo's replacement that took its target's draft is in drafts as the placement's own
    saves are, and the reply counts it with them."""
    user_id = state.get("_user_id")
    if not user_id:
        return []
    behind = [(post, key) for post, key in _board_after_turn(state) if _behind(post)]
    if behind and generation_scope.current() is not None:
        mine = await asyncio.to_thread(_generation_drafts)
        behind = [(post, key) for post, key in behind if str(post["saved_draft_id"]) in mine]
    if not behind:
        return []
    from app.agents.graph.pipeline.regeneration import ENTRY_VERSION_KEY

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    live: dict[str, list] = {}
    changed: dict[str, dict] = {}
    written: dict[str, str] = {}
    expected = _expected(state, behind)
    outcomes = await asyncio.to_thread(_write, str(user_id), snapshot, [post for post, _key in behind], live,
                                       expected=expected, changed=changed, written=written)
    for draft_id, version in written.items():
        note_draft_version(state, draft_id, version)  # the turn's next write of it is its own

    notes: list[str] = []
    direct: dict[str, str] = {}
    for post, key in behind:
        outcome, reason = outcomes.get(post["id"], ("gone", None))
        if key is not None and key.startswith(_PENDING_POST) and ENTRY_VERSION_KEY in (state.get(key) or {}):
            # Read once: the replacement's later writes go by the turn's versions (a Save, an edit).
            state[key] = {k: v for k, v in state.get(key).items() if k != ENTRY_VERSION_KEY}
        if outcome == "saved":
            if reason:
                notes.append(reason)
            if key is not None and key.startswith(_PENDING_POST) and live.get(post["id"]):
                notes.append(_stays_scheduled_line(state, post["id"], live[post["id"]]))
            elif key is not None and key.startswith(_PENDING_POST) and in_drafts is not None \
                    and not post.get(PLACED_AT_KEY):
                in_drafts.append(post["id"])
            if key is not None:
                state[key] = {**state.get(key), "saved_revision": post.get("updated_at")}
            else:
                direct[post["id"]] = post.get("updated_at")
        elif outcome == "gone" and key is not None and key.startswith(_PENDING_POST):
            from app.agents.graph.pipeline.regeneration import ENTRY_KEYS

            state[key] = {k: v for k, v in state.get(key).items() if k not in ENTRY_KEYS}
        elif outcome == "changed" and key is not None and key.startswith(_PENDING_POST):
            # The draft keeps the user's newer save: the card takes it now, the new text to its History.
            notes.append(CHANGED_NOTE if _take_draft(state, key, changed.get(post["id"])) else CHANGED_KEPT_NOTE)
        elif outcome == "changed":
            # An edit's write: the same, the edit to History, and the reply offers it again.
            took = _take_draft_over_edit(state, post, key, changed.get(post["id"]))
            if took:  # the post was not updated: its headline is this note alone
                from app.agents.graph.pipeline.last_created import TURN_LOST_KEY

                state[TURN_LOST_KEY] = [*(state.get(TURN_LOST_KEY) or []), str(post["id"])]
            notes.append((EDIT_CHANGED_NOTE if took else EDIT_CHANGED_KEPT_NOTE).format(post=_post_name(state, post)))
        elif outcome == "publishing":
            notes.append(PUBLISHING_NOTE)
        elif outcome == "refused":
            notes.append(REFUSED_NOTE.format(reason=reason or "").strip())
    if direct:
        state["posts"] = [
            {**p, "saved_revision": direct[p["id"]]} if isinstance(p, dict) and p.get("id") in direct else p
            for p in state.get("posts") or []
        ]
    logger.info("[GRAPH:edit] saved drafts: %s", {pid: o for pid, (o, _r) in outcomes.items()})
    return list(dict.fromkeys(notes))


def _generation_drafts() -> set[str]:
    """The posts the running generation may change."""
    from app.database import SessionLocal
    from app.services import post_generation_receipts

    db = SessionLocal()
    try:
        return {str(i) for i in post_generation_receipts.chain_posts(db, generation_scope.current())}
    finally:
        db.close()


def _expected(state: Any, behind: list[tuple[dict, Optional[str]]]) -> dict[str, str]:
    """``{board post id: edit version}`` each write is guarded by: a replacement's, its draft as read before
    the writers (``regeneration.ENTRY_VERSION_KEY``); any other, its draft as this turn read or last
    wrote it (:data:`TURN_DRAFT_VERSIONS_KEY`). None known (an old session's replacement, a failed
    read): that write checks nothing, as before."""
    from app.agents.graph.pipeline.regeneration import ENTRY_VERSION_KEY

    versions = state.get(TURN_DRAFT_VERSIONS_KEY) or {}
    expected: dict[str, str] = {}
    for post, key in behind:
        version = post.get(ENTRY_VERSION_KEY) if key is not None and key.startswith(_PENDING_POST) else None
        version = version or versions.get(str(post.get("saved_draft_id")))
        if version:
            expected[post["id"]] = version
    return expected


def note_draft_version(state: Any, draft_id: Any, version: Optional[str]) -> None:
    """The turn wrote ``draft_id``, which now has ``version``: its next write in this turn is checked
    against that, never refused by the turn's own write (module docstring). No version (it could not be
    read): that next write checks nothing."""
    if not draft_id:
        return
    versions = {k: v for k, v in (state.get(TURN_DRAFT_VERSIONS_KEY) or {}).items() if k != str(draft_id)}
    if version:
        versions[str(draft_id)] = version
    state[TURN_DRAFT_VERSIONS_KEY] = versions


def _post_name(state: Any, post: dict) -> str:
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board

    n = board_number(merged_board(state), post["id"])
    return f"Post {n}" if n else "This post"


def _take_draft_over_edit(state: Any, merged: dict, key: Optional[str], card: Optional[dict]) -> bool:
    """An edit's write refused because the draft was saved elsewhere since the turn read it: the card takes
    that save now and the edited version goes to its Post history (``draft_pull``'s settling of a card and
    draft that both moved), the staged update dropped so the run's merge puts nothing back.
    ``merged`` is the board post as the edit left it; ``key`` its staged update (None: the thread core
    wrote the board post itself). False when the save changed nothing the card shows: the card keeps the
    edit, ahead of its draft (a later Save writes it)."""
    from app.services.sessions.draft_pull import pull_drafts

    if not card:
        return False
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    posts, history, _pulled = pull_drafts({**snapshot, "posts": [merged]}, {str(merged["id"]): card})
    if not history:
        return False
    if key is not None:
        state[key] = None  # the edit is in History now: the runner's merge finds nothing to apply
    state["posts"] = [posts[0] if isinstance(p, dict) and p.get("id") == merged["id"] else p
                      for p in state.get("posts") or []]
    state["archived_posts"] = [*(state.get("archived_posts") or []), *history]
    return True


def _take_draft(state: Any, key: str, card: Optional[dict]) -> bool:
    """A replacement whose draft was saved elsewhere since the capture (``changed``) takes that draft as
    it is now, its own text archived to its History — ``draft_pull``'s settling of a card and draft that
    both moved, applied in this turn so the reply's "in Post history" holds at once.
    False when the pull settles nothing (the save changed none of the text, accounts or versions the card
    holds): the card stays ahead of its draft, as a refused write leaves it."""
    from app.services.sessions.draft_pull import pull_drafts

    post = state.get(key)
    if not isinstance(post, dict) or not card:
        return False
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    posts, history, _pulled = pull_drafts({**snapshot, "posts": [post]}, {str(post["id"]): card})
    if not history:
        return False
    state[key] = posts[0]
    state["archived_posts"] = [*(state.get("archived_posts") or []), *history]
    return True


def _stays_scheduled_line(state: Any, post_id: str, deliveries: list) -> str:
    """A replacement that took over a scheduled draft (``regeneration.carry_entries``) says it is still
    scheduled, at the entry's own time and accounts ("Replaced 1 earlier post" alone left
    the user unsure). English with the date in the reply language; finalize localizes the rest."""
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board
    from app.agents.graph.schedule_finalize import _nets, _when, reply_uk

    uk, times = reply_uk(state), {}
    for at, account in sorted(deliveries, key=lambda d: d[0]):
        times.setdefault(at.isoformat(), []).append(account)
    when = "; ".join(f"{_when(state, at, uk)}{f' on {nets}' if (nets := _nets(state, ids)) else ''}"
                     for at, ids in times.items())
    n = board_number(merged_board(state), post_id)
    return (f"{f'Post {n}' if n else 'The new post'} stays scheduled for {when} — the new text replaced the old "
            "one there.")


__all__ = [
    "CHANGED_KEPT_NOTE", "CHANGED_NOTE", "EDIT_CHANGED_KEPT_NOTE", "EDIT_CHANGED_NOTE", "PUBLISHING_NOTE",
    "REFUSED_NOTE", "TURN_DRAFT_VERSIONS_KEY", "note_draft_version", "write_saved_drafts",
]
