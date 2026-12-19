"""Every archive the Postory Agent makes is an offer.

A typed "delete these" — one post or many, on the board (MANAGE) or anywhere in the
user's calendar (SCHEDULE), "remove all" too — archives nothing: the reply lists the
posts and its card carries "Archive N posts" and Cancel (``ARCHIVE_OFFER_KEY``, served
as the session's ``archive_offer``, ``sessions/detail.py``). Only the click archives:
``intent="archive_posts"`` with the offer's id, checked against the previous reply's
offer (moved aside at the turn start, ``PREV_ARCHIVE_OFFER_KEY``) and never one the
user cancelled (``dismissed``, the dismiss route). It archives exactly the offered posts
that can still go — a board post by the board's own path (its queued publishes cancelled,
``manage_archive.cancel_deliveries``, then ``archive_posts_core``), a calendar post by
``studio_archive.archive_with_shadow`` — and names one publishing right now, which stays.

An entry is ``{session_post_id | post_id, preview, connection_ids, status, at}``: a board
post by its board id, a calendar post by its post id. Deleting forever is never the
agent's: that is the user's own act in their Archive.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Literal

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.shared.constants import ARCHIVE_OFFER_KEY, PREV_ARCHIVE_OFFER_KEY, TURN_OFFER_ID_KEY

logger = logging.getLogger(__name__)

#: How much of a post an offer names.
PREVIEW_CHARS = 100
#: The board placements that mean the post is queued in the calendar.
_QUEUED = ("scheduled", "queued", "publishing")


def _preview(text: Any, *, cut: bool = False) -> str:
    """One line of ``text``: when longer than :data:`PREVIEW_CHARS` (or ``cut`` already — a calendar
    line's own hard cut), cut at a word boundary with "…", never mid-word."""
    line = " ".join(str(text or "").split())
    if len(line) <= PREVIEW_CHARS and not cut:
        return line
    line = line[:PREVIEW_CHARS]
    space = line.rfind(" ")
    if space > PREVIEW_CHARS // 2:
        line = line[:space]
    return line.rstrip(" ,;:.-–—…") + "…"


def board_entry(state: Any, post: dict) -> dict:
    """A board post as an offer entry: its text, accounts and where its draft stands."""
    from app.agents.graph.pipeline.post_accounts import post_accounts

    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    draft_id = str(post.get("saved_draft_id") or "") or None
    placement = post.get("placement") if isinstance(post.get("placement"), dict) else {}
    if not placement and draft_id:
        # A card the chat opened carries no placement: its line in the last calendar list says where it stands.
        item = next((i for i in state.get(SCHEDULE_LIST_KEY) or [] if isinstance(i, dict)
                     and str(i.get("post_id")) == draft_id and i.get("kind") == "scheduled"), None)
        if item:
            placement = {"state": "scheduled", "at": item.get("at"), "connection_ids": item.get("connection_ids") or []}
    queued = placement.get("state") in _QUEUED
    ids = [str(i) for i in placement.get("connection_ids") or [] if i] or [
        str(a[0]) for a in post_accounts(state, post, contexts=False)]
    return {
        "session_post_id": str(post.get("id")),
        "post_id": draft_id,
        "preview": _preview((post.get("parts") or [None])[0] or post.get("post")),
        "connection_ids": ids,
        "status": "scheduled" if queued else "draft",
        "at": placement.get("at") if queued else None,
    }


def calendar_entry(item: dict) -> dict:
    """A calendar or found post (``studio_plan.calendar_items`` / ``post_finder``) as an offer entry."""
    from app.services import studio_plan

    status = item.get("status") if item.get("status") == "failed" else item.get("kind") or "draft"
    return {
        "session_post_id": None,
        "post_id": str(item.get("post_id")),
        # The calendar line's text is cut hard at studio_plan.PREVIEW_CHARS: one that long was cut.
        "preview": _preview(item.get("preview"), cut=len(str(item.get("preview") or "")) >= studio_plan.PREVIEW_CHARS),
        "connection_ids": [str(i) for i in item.get("connection_ids") or [item.get("connection_id")] if i],
        "status": status,
        "at": item.get("at"),
    }


def make_offer(state: Any, entries: Iterable[dict], kind: Literal["create", "manage"]) -> int:
    """Put ``entries`` on this reply as one archive offer (each post once); returns how many it names."""
    seen: set = set()
    posts = []
    for entry in entries:
        key = entry.get("session_post_id") or entry.get("post_id")
        if key and key not in seen:
            seen.add(key)
            posts.append(entry)
    if not posts:
        return 0
    state[ARCHIVE_OFFER_KEY] = {"offer_id": uuid.uuid4().hex, "kind": kind, "posts": posts}
    return len(posts)


def offered_posts(state: Any) -> list[dict]:
    """This reply's offer's posts (none: [])."""
    offer = state.get(ARCHIVE_OFFER_KEY)
    return [p for p in (offer.get("posts") if isinstance(offer, dict) else None) or [] if isinstance(p, dict)]


def offer_text(state: Any, posts: list[dict], uk: bool = False) -> str:
    """The reply's offer: the posts, each by its start, accounts and time, then the button. Its fixed words in
    the reply's language (``uk``: Ukrainian, as the reply's other fixed lines; the posts' own words and the
    button's label as the card shows it stay as they are)."""
    from app.agents.graph.schedule_finalize import _nets, _when

    n = len(posts)
    lines = []
    for p in posts:
        where = _nets(state, p.get("connection_ids") or [])
        when = _when(state, p.get("at"), uk)
        tail = ", ".join(x for x in (where, when) if x)
        none = "(без тексту)" if uk else "(no text)"
        lines.append(f"- {p.get('preview') or none}{f' ({tail})' if tail else ''}")
    button = "Archive post" if n == 1 else f"Archive {n} posts"  # the card's button (en.json archive_offer.confirm)
    if uk:
        head = "Цей пост перейде у ваш Архів:" if n == 1 else f"Ці пости ({n}) перейдуть у ваш Архів:"
        return (f"{head}\n" + "\n".join(lines)
                + f"\n\nЩе нічого не архівовано — натисніть {button} нижче, щоб підтвердити, або Cancel.")
    head = "This post will go to your Archive:" if n == 1 else f"These {n} posts will go to your Archive:"
    return f"{head}\n" + "\n".join(lines) + f"\n\nNothing is archived yet — press {button} below to confirm, or Cancel."


def forever_line(uk: bool = False) -> str:
    """The answer to "delete it forever": never the agent's — where the user does it."""
    from app.utils.posts_list_url import posts_list_path

    link = posts_list_path(status="archived")
    if uk:
        return f"Видалити пости назавжди можете лише ви — вручну у [вашому Архіві]({link})."
    return f"Only you can delete posts permanently — by hand in [your Archive]({link})."


def _archive_calendar(user_id: str, post_ids: list[str], shadows: dict | None = None) -> tuple[list[dict], list[dict]]:
    """``studio_archive.archive_with_shadow`` on each post (worker thread; ``shadows``: a board card's
    shadow by its saved draft's id): its results, and each archived post as a board
    card for the chat's archive (``archived_posts``) — the History the panel opens on, where its Restore
    brings the draft back (``studio_archive.restore_card``)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services import studio_actions
    from app.services.studio_actions import _owned_post
    from app.services.studio_archive import archive_with_shadow

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return [], []
        results, cards = [], []
        for pid in post_ids:
            result = archive_with_shadow(db, user, pid, (shadows or {}).get(str(pid))).as_dict()
            post = _owned_post(db, user, pid) if result.get("ok") and result.get("code") == "archived" else None
            if post is not None:
                card = studio_actions.board_post(post)
                # What this archive cancelled rides on the card, as a board archive's does (manage_archive.
                # cancel_deliveries): a MANAGE restore of it re-arms them and makes the draft a draft again.
                card["cancelled_delivery_ids"] = [q.get("scheduled_post_id") for q in
                                                  (result.get("params") or {}).get("cancelled") or []
                                                  if q.get("scheduled_post_id")]
                card["cancelled_delivery_post_ids"] = (result.get("params") or {}).get("cancelled_post_ids") or [str(post.id)]
                result["session_post_id"] = card["id"]
                cards.append(card)
            results.append(result)
        return results, cards
    finally:
        db.close()


def _result(entry: dict, code: str, ok: bool, **more: Any) -> dict:
    params = {"preview": entry.get("preview") or "", **more.pop("params", {})}
    return {"op": "delete", "ok": ok, "code": code, "post_id": entry.get("post_id"),
            "session_post_id": entry.get("session_post_id"), "connection_ids": entry.get("connection_ids") or [],
            "at": None, "params": params, **more}


async def _archive_board(state: Any, entries: list[dict]) -> list[dict]:
    """The board's own archive of each offered board post still on the board (one batch, one time, so
    "restore" brings them all back)."""
    from app.agents.graph.pipeline.manage_archive import cancel_deliveries
    from app.agents.tools.post_core import archive_posts_core

    active = {str(p.get("id")) for p in state.get("posts") or []}
    results, archivable = [], []
    for entry in entries:
        pid = entry["session_post_id"]
        if pid not in active:
            results.append(_result(entry, "post_archived", False))
            continue
        cancelled = await cancel_deliveries(state, pid)
        if cancelled is not None and not cancelled.get("success"):
            results.append(_result(entry, cancelled.get("code") or "failed", False))
            continue
        archivable.append(entry)
        gone = ((cancelled or {}).get("params") or {}).get("cancelled") or []
        # Its draft went to the archive only when a publish was queued (``cancel_deliveries``); else the card alone.
        results.append(_result(entry, "archived", True, params={"cancelled": gone},
                               **({} if cancelled else {"post_id": None})))
    if archivable:
        done = archive_posts_core(state, [e["session_post_id"] for e in archivable])
        if not done.get("success"):
            for r in results:
                if r["ok"]:
                    r.update(ok=False, code="failed")
    return results


async def archive_confirmed_node(ctx: Context, node_input: Any):
    """The offer's click: archive exactly what the previous reply offered and can still go
    (module docstring). No model runs; the reply is SCHEDULE's, from the results."""
    from app.agents.graph.pipeline.schedule_board import settle_board
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY
    from app.agents.graph.pipeline.schedule_targets import remember_acted_posts

    state = ctx.state
    prev = state.get(PREV_ARCHIVE_OFFER_KEY)
    offer_id = state.get(TURN_OFFER_ID_KEY)
    valid = isinstance(prev, dict) and offer_id and prev.get("offer_id") == offer_id and not prev.get("dismissed")
    if not valid:
        logger.info("[GRAPH:archive] click on a spent or cancelled offer: nothing archived")
        state[TURN_ACTIONS_KEY] = [{"op": "delete", "ok": False, "code": "archive_offer_spent", "params": {}}]
        return Event(output={})
    posts = [p for p in prev.get("posts") or [] if isinstance(p, dict)]
    user_id = state.get("_user_id")
    if user_id:
        from app.agents.graph.pipeline.schedule import chat_account_names

        await chat_account_names(state)
    board = [p for p in posts if p.get("session_post_id")]
    calendar = [p for p in posts if not p.get("session_post_id") and p.get("post_id")]
    results = await _archive_board(state, board)
    if calendar and user_id:
        shadows = {str(p["saved_draft_id"]): str(p["db_post_id"]) for p in state.get("posts") or []
                   if isinstance(p, dict) and p.get("saved_draft_id") and p.get("db_post_id")}
        done, cards = await asyncio.to_thread(_archive_calendar, str(user_id), [p["post_id"] for p in calendar],
                                              shadows)
        by_id = {p["post_id"]: p for p in calendar}
        for r in done:
            entry = by_id.get(str(r.get("post_id"))) or {}
            r["params"] = {**(r.get("params") or {}), "preview": entry.get("preview") or ""}
            r["connection_ids"] = r.get("connection_ids") or entry.get("connection_ids") or []
            results.append(r)
        settle_board(state, done)  # a board card whose draft went: off the board too
        held = {str(p.get("saved_draft_id")) for p in state.get("archived_posts") or [] if isinstance(p, dict)}
        if fresh := [c for c in cards if str(c["saved_draft_id"]) not in held]:
            now = datetime.now(timezone.utc).isoformat()
            state["archived_posts"] = [*(state.get("archived_posts") or []), *({**c, "archived_at": now} for c in fresh)]
    archived = sum(1 for r in results if r.get("ok") and r.get("code") == "archived")
    if archived:
        state["_turn_archived_count"] = archived
    logger.info("[GRAPH:archive] offer %s: %d of %d archived", offer_id, archived, len(posts))
    state[TURN_ACTIONS_KEY] = results
    remember_acted_posts(state, results)
    return Event(output={})


__all__ = ["archive_confirmed_node", "board_entry", "calendar_entry", "forever_line", "make_offer", "offer_text",
           "offered_posts"]
