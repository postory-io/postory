"""Undo: take back the last change the chat made to the board, on the same posts.

One mechanism for "undo", "undo that", "go back to the previous version" and
"bring them back" (manage ``restore_last``). After every turn that changed the
board, ``agent_runner`` writes what it changed under :data:`LAST_CHANGE_KEY`
(:func:`turn_change`, diffed from the board the turn started with):

- ``added`` — posts that were not on the board before (a new post, a translation
  copy, a restored post): undo moves them to the archive;
- ``edited`` — posts whose text changed, each with the history entry holding its
  text from before (``version_id``): undo puts that text back on the same post,
  staged as an edit (``_pending_update``), so the merge keeps the replaced text in
  history and a saved draft follows (``edit_drafts``);
- ``removed`` — posts the turn archived, a calendar post its archive offer archived too:
  undo puts them back;
- ``setup`` — posts whose accounts, own text versions or network settings the turn changed
  (the turn's ``setup_undo`` record, which writes no History copy),
  each ``{post_id, before, cancelled}``: undo puts those fields back whole through the card's
  write path and queues each cancelled account again (``pipeline/setup_restore``). A post the
  turn also edited takes its before-state from the board the turn started with, so the text
  and the versions an edit re-adapted go back together;
- ``media`` — posts whose media the turn's chat media steps changed (a photo put on, a library file,
  media taken off, alt text: ``pipeline/media_undo``), each ``{post_id, card, before, after}``: undo
  takes off what it added and puts back what it took off (``media_undo.restore_media``).
- ``scheduled`` — posts the turn queued (a schedule op, a new post's placement: ``pipeline/schedule_undo``),
  each ``{post_id, scheduled_post_ids}``: undo cancels each delivery still queued, the post a draft again,
  first, so "shorten post 1 and schedule it tomorrow" comes back whole;
- ``chat`` — the chat's "Write for" before the turn changed it (the agent's ``accounts`` action,
  ``sessions/account_set``): ``{"ids": [main, ...]}``; undo puts it back. A record from before may
  also hold ``setup`` entries a change of the chat's accounts moved (marked ``chat``): they come back with it.

The card's own buttons change the board outside a turn — its trash (archive), History's
Restore, a hand edit: those endpoints record their change the same way (:func:`change_delta`),
so "undo" after them takes back that change, never the turn before it.

Undo is a change itself, so the next turn's record is its inverse: a second
"undo" redoes. A named post takes back the last change's part on that post (its
setup, its edit, its arrival); one the last change did not touch ("previous version
of post 2") goes back to its newest history entry. A chat with no record (from before it existed) takes back
the newest archive batch, its edit snapshots in place, never as a new post.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

LAST_CHANGE_KEY = "_last_change"
#: A calendar post a chat v2 action opened onto the board to change it (``agent_v2.refs.open_calendar_post``):
#: a post the user had before the turn, so its edit is undone in place, never offered to the archive (qa D1).
OPENED_TO_CHANGE = "opened_to_change"


def turn_change(start_posts: Iterable[Mapping], start_archived: Iterable[Mapping],
                posts: Iterable[Mapping], archived: Iterable[Mapping]) -> Optional[dict]:
    """What a turn changed on the board, or None when it changed nothing."""
    before = {str(p.get("id")) for p in start_posts if p.get("id")}
    before_archived = {str(p.get("id")) for p in start_archived if p.get("id")}
    live = [str(p.get("id")) for p in posts if p.get("id")]
    added = [i for i in live if i not in before]
    edited: list[dict] = []
    removed: list[str] = []
    seen: set[str] = set()
    for entry in archived:
        entry_id = str(entry.get("id") or "")
        if not entry_id or entry_id in before_archived or entry.get("pulled_from_draft"):
            # A card's unsaved version its draft's own edit replaced (draft_pull.PULLED_KEY): not the chat's change.
            continue
        original = str(entry.get("original_post_id") or "")
        if original:
            # The first snapshot a turn took of a post is its text from before the turn.
            if original in before and original in live and original not in seen:
                seen.add(original)
                edited.append({"post_id": original, "version_id": entry_id})
        elif entry_id in before or "cancelled_delivery_ids" in entry:
            # A calendar post the turn archived (its archive offer's click) joins the archive as a
            # card that was never on the board; it carries what that archive cancelled. Undo
            # restores it, never an older change.
            removed.append(entry_id)
    if not (added or edited or removed):
        return None
    return {"added": added, "edited": edited, "removed": removed}


def _setup_half(start_posts: Iterable[Mapping], edited: Iterable[Mapping], live: Iterable[str],
                setup: Iterable[Mapping]) -> list[dict]:
    """The turn's setup record as the undo reads it: one entry per live board post; a post the turn
    also edited gets its setup fields from the board the turn started with (an edit re-adapts the
    accounts' versions before the setup op records its before-state)."""
    from app.agents.graph.pipeline.setup_undo import setup_before

    start = {str(p.get("id")): p for p in start_posts if isinstance(p, Mapping) and p.get("id")}
    edited_ids = {str(e.get("post_id")) for e in edited}
    alive = set(live)
    out: list[dict] = []
    for entry in setup:
        if not isinstance(entry, Mapping) or str(entry.get("post_id")) not in alive:
            continue
        post_id = str(entry["post_id"])
        before = dict(entry.get("before") or {})
        if post_id in edited_ids and post_id in start:
            before = setup_before(start[post_id])
        out.append({"post_id": post_id, "before": before,
                    "cancelled": [dict(c) for c in entry.get("cancelled") or [] if isinstance(c, Mapping)],
                    **({"chat": True} if entry.get("chat") else {})})
    return out


def change_delta(start_state: Mapping, posts: Iterable[Mapping], archived: Iterable[Mapping],
                 setup: Optional[Iterable[Mapping]] = None, media: Optional[Iterable[Mapping]] = None,
                 chat: Optional[Iterable[str]] = None, scheduled: Optional[Iterable[Mapping]] = None) -> dict:
    """The state delta recording what a write changed on ``start_state``'s board: ``{}`` when it
    changed nothing, so the last change's record stays. ``setup``: the turn's setup undo record
    (``setup_undo.TURN_SETUP_UNDO_KEY``; the runner passes it), folded in as the ``setup`` half;
    ``media``: its media undo record (``media_undo.TURN_MEDIA_UNDO_KEY``), the ``media`` half;
    ``chat``: the chat's accounts as the write leaves them — the ``chat`` half holds those it started
    with when they differ. ``scheduled``: its schedule undo record (``schedule_undo.TURN_SCHEDULED_KEY``), the
    ``scheduled`` half."""
    from app.agents.graph.pipeline.media_undo import turn_half
    from app.services.sessions.accounts import chat_account_ids
    posts = list(posts)
    start_posts = start_state.get("posts") or []
    known = {str(p.get("id")) for p in start_posts if isinstance(p, Mapping)}
    opened = [p for p in posts if p.get(OPENED_TO_CHANGE) and str(p.get("id")) not in known]
    change = turn_change([*start_posts, *opened], start_state.get("archived_posts") or [], posts, archived)
    half = _setup_half(start_posts, (change or {}).get("edited") or [],
                       [str(p.get("id")) for p in posts if p.get("id")], setup or [])
    if change and half:
        # A calendar post a setup op opened to change it: its undo is the setup's, the card stays —
        # never the archive offer of a post the turn made.
        from app.agents.graph.pipeline.schedule_setup_ops import OPENED_FOR_SETUP

        changed = {e["post_id"] for e in half}
        opened = {str(p.get("id")) for p in posts if p.get(OPENED_FOR_SETUP) and str(p.get("id")) in changed}
        change = {**change, "added": [i for i in change.get("added") or [] if i not in opened]}
    if half:
        change = {"added": [], "edited": [], "removed": [], **(change or {}), "setup": half}
    media_half = turn_half(start_state, media, [str(p.get("id")) for p in posts if p.get("id")])
    if media_half:
        change = {"added": [], "edited": [], "removed": [], **(change or {}), "media": media_half}
    from app.agents.graph.pipeline import schedule_undo

    queued = schedule_undo.turn_half(start_state, scheduled, [str(p.get("id")) for p in posts if p.get("id")])
    if queued:
        change = {"added": [], "edited": [], "removed": [], **(change or {}), "scheduled": queued}
    before = chat_account_ids(start_state)
    if chat is not None and list(chat) != before and before:
        change = {"added": [], "edited": [], "removed": [], **(change or {}), "chat": {"ids": before}}
    return {LAST_CHANGE_KEY: change} if change else {}


def _live_ids(state: Any) -> list[str]:
    return [str(p.get("id")) for p in state.get("posts") or [] if p.get("id")]


def _newest_version(archived: list[dict], post_id: str) -> Optional[dict]:
    versions = [a for a in archived if str(a.get("original_post_id") or "") == post_id]
    return versions[-1] if versions else None


def undo_targets(state: Any, post_id: Optional[str] = None) -> dict[str, list]:
    """``{"archive": [post ids], "revert": [(post id, history entry)], "restore": [archived ids]}``,
    and ``"setup"`` / ``"media"`` / ``"scheduled"``: the last change's entries of live posts, when it has some; ``"chat"``:
    ``[the chat's accounts before it]`` when it changed them (a whole undo only).

    Every list empty: nothing to take back.
    """
    archived = [a for a in state.get("archived_posts") or [] if isinstance(a, dict)]
    by_id = {str(a.get("id")): a for a in archived if a.get("id")}
    live = _live_ids(state)
    targets: dict[str, list] = {"archive": [], "revert": [], "restore": []}
    record = state.get(LAST_CHANGE_KEY)
    if post_id:
        pid = str(post_id)
        if pid not in live:
            return targets
        # A named post takes back the last change's own part on it — its accounts and settings, its text
        # from before — never an older History text over them ("undo" on a post after
        # "only X and Threads" left YouTube off, rolled its title back and dropped thread part 2).
        if isinstance(record, dict):
            targets["archive"] = [i for i in record.get("added") or [] if i == pid]
            for item in record.get("edited") or []:
                version = by_id.get(str(item.get("version_id")))
                if version is not None and str(item.get("post_id")) == pid:
                    targets["revert"].append((pid, version))
            setup = [dict(e) for e in record.get("setup") or [] if isinstance(e, dict) and str(e.get("post_id")) == pid]
            if setup:
                targets["setup"] = setup
            media = [dict(e) for e in record.get("media") or [] if isinstance(e, dict) and str(e.get("post_id")) == pid]
            if media:
                targets["media"] = media
            queued = [dict(e) for e in record.get("scheduled") or [] if isinstance(e, dict) and str(e.get("post_id")) == pid]
            if queued:
                targets["scheduled"] = queued
            if any(targets.values()):
                return targets
        # The last change did not touch it: its previous text ("the previous version of post 2").
        version = _newest_version(archived, pid)
        if version is not None:
            targets["revert"].append((pid, version))
        return targets
    if isinstance(record, dict):
        targets["archive"] = [i for i in record.get("added") or [] if i in live]
        for item in record.get("edited") or []:
            version = by_id.get(str(item.get("version_id")))
            if version is not None and str(item.get("post_id")) in live:
                targets["revert"].append((str(item["post_id"]), version))
        targets["restore"] = [i for i in record.get("removed") or [] if i in by_id]
        setup = [dict(e) for e in record.get("setup") or [] if isinstance(e, dict) and str(e.get("post_id")) in live]
        if setup:
            targets["setup"] = setup
        media = [dict(e) for e in record.get("media") or [] if isinstance(e, dict) and str(e.get("post_id")) in live]
        if media:
            targets["media"] = media
        queued = [dict(e) for e in record.get("scheduled") or [] if isinstance(e, dict) and str(e.get("post_id")) in live]
        if queued:
            targets["scheduled"] = queued
        chat = record.get("chat")
        if isinstance(chat, dict) and chat.get("ids"):
            targets["chat"] = [list(chat["ids"])]
        return targets
    stamps = [a.get("archived_at") for a in archived if a.get("archived_at")]
    if not stamps:
        return targets
    newest = max(stamps)
    for entry in [a for a in archived if a.get("archived_at") == newest]:
        original = str(entry.get("original_post_id") or "")
        if original and original in live:
            targets["revert"].append((original, entry))
        else:
            targets["restore"].append(str(entry.get("id")))
    return targets


def stage_revert(state: Any, post_id: str, version: Mapping) -> bool:
    """Put ``version``'s text back on the live post, staged like any edit."""
    from app.services.sessions.post_updates import thread_parts

    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    if post is None:
        return False
    update: dict[str, Any] = {
        "post_id": post_id,
        "content": version.get("post") or "",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    parts = version.get("parts")
    if parts or post.get("parts"):
        update["parts"] = thread_parts(parts)
    update["part_delays"] = version.get("part_delays") or [None] * len(parts or [version.get("post")])
    for key in ("per_connection_settings", "model"):
        if version.get(key) is not None:
            update[key] = version[key]
    if "requested_char_limit" in version:
        # The length the post was asked for then, none too: an undone "at most 5 words" read as
        # 5 characters left the limit on, and the next edit cut the post to "Walk." again.
        update["requested_char_limit"] = version["requested_char_limit"]
    state[f"_pending_update:{post_id}"] = update
    state["_has_pending_update"] = True
    logger.info("[TOOL:undo] revert post=%s to version=%s", post_id, version.get("id"))
    return True


__all__ = ["LAST_CHANGE_KEY", "OPENED_TO_CHANGE", "change_delta", "stage_revert", "turn_change", "undo_targets"]
