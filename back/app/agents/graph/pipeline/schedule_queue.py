"""Where a Studio queue lands ("queue post 2", the card's Queue button).

Split out of ``schedule_ops.py`` (500-line rule): the one rule that picks a queued
post's time (:func:`queue_time`), the schedule call that uses it (:func:`schedule_post`),
and the first day a queue may start on (:func:`queue_start`).

"Put these 3 posts into my free slots, starting no earlier than December 14" queued
them for Nov 20-22 and the reply never said the date was dropped: the op
took no date. Now ``range.from_date`` is that first day, honored by every time the
queue picks, and the reply names it (``params.from``) — or says why it could not.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional, Sequence


def first_day(state: Any, raw: Optional[str], quote: Optional[str],
              asked_ok: bool = False, chat_ok: bool = False) -> tuple[bool, Optional[datetime]]:
    """A "no earlier than" day the planner read (``raw``, a local ``YYYY-MM-DD``):
    ``(True, None)`` when none is named; ``(True, start)``, that day's local midnight
    in UTC; ``(False, None)`` when one is named but not usable — not a date, or its
    words (``quote``) not the user's (this turn's; ``chat_ok``: or an earlier message
    of the chat) — so the turn asks instead of dropping it.

    A day before today is read as its next one: "from February 10" on Nov 18 came
    back as last February and placed the posts from today while the
    reply said "from Feb 10". The reply names the year of a day not this year."""
    from datetime import date

    from app.agents.graph.pipeline.schedule_ops import chat_zone
    from app.agents.shared.turn_quotes import quoted_this_turn, time_words_this_turn

    if not raw:
        return True, None
    try:
        day = date.fromisoformat(str(raw)[:10])
    except ValueError:
        return False, None
    # Its words exact, or in any inflected form ("…" for "…"), as a time's are.
    if not (quoted_this_turn(state, quote, asked_ok=asked_ok, chat_ok=chat_ok)
            or time_words_this_turn(state, quote, asked_ok=asked_ok, chat_ok=chat_ok)):
        return False, None
    zone = chat_zone(state)
    today = datetime.now(zone).date()
    while day < today:
        try:
            day = day.replace(year=day.year + 1)
        except ValueError:  # Feb 29
            day = day.replace(year=day.year + 1, day=28)
    return True, datetime.combine(day, time(0), tzinfo=zone).astimezone(timezone.utc)


def queue_start(state: Any, op) -> tuple[bool, Optional[datetime]]:
    """A queue's first day (``op.range.from_date``, its words in ``at_quote``)::
    func:`first_day`, its words the user's in this chat."""
    return first_day(state, op.range.from_date, op.at_quote, asked_ok=True, chat_ok=True)


def queue_end(state: Any, op, after: Optional[datetime]) -> Optional[datetime]:
    """The end of a queue's window — the local midnight after ``op.range.to_date`` — when a
    first day was kept (``after``) and the last day is on or after it ("into next week's free
    slots" stays in that week); else None (no bound but the 30 days)."""
    from datetime import date, timedelta

    from app.agents.graph.pipeline.schedule_ops import chat_zone

    if after is None or not op.range.to_date:
        return None
    try:
        last = date.fromisoformat(str(op.range.to_date)[:10])
    except ValueError:
        return None
    zone = chat_zone(state)
    end = datetime.combine(last + timedelta(days=1), time(0), tzinfo=zone).astimezone(timezone.utc)
    return end if end > after else None


def _placed_slot(post, now: datetime) -> Optional[datetime]:
    """The time a placed draft was given (``Post.event_date``, the Plan tab's slot),
    when it is still ahead of the queue's lead; None for an undated draft
    (``event_date`` is its creation time) or one whose time has passed."""
    from app.services.publish import posting_slots

    at = getattr(post, "event_date", None)
    if post.status != "draft" or at is None or at == post.created_at:
        return None
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return at if at >= posting_slots.earliest_start(now) else None


def _pace_free(db, connections, at: datetime) -> bool:
    """Whether every account's pace lets a post in AT ``at`` (the queue's own test)."""
    from app.services.publish import pacing, posting_slots

    gap, cap = pacing.min_gap(), pacing.daily_cap()
    for connection in connections:
        load = posting_slots.Loader(db, connection.id, at - pacing.DAY)
        if posting_slots.slot_at(load, at, gap, cap) != at:
            return False
    return True


def _window_fill(db, connections, now: datetime, after: datetime, limit: datetime,
                 bound: dict) -> Optional[datetime]:
    """The next slot inside a named window once its one-a-day spread is used, or None: the
    window is full.

    "Put my 9 drafts into next week's free slots" queued 7 at 9:00 and told 2 there was no
    free slot, though the user's 14:00 slots that week were free. The
    window's remaining slots — the user's saved ones, else the defaults the queue walks — are
    filled a second post a day first, then a third (``slot_spread.MAX_PER_DAY``), soonest
    first, each 2 h from any post of these accounts (the spread rule, as for the first pass).
    Never past the window (``limit``, its last second), never more a day than its slots: the
    old pace-only fallback put 3 on its Monday (no window end, the old 13:00/18:00 defaults)."""
    from app.services.publish.slot_spread import MAX_PER_DAY, spread

    for per_day in range(2, MAX_PER_DAY + 1):
        for at in spread(db, connections, 1, per_day=per_day, now=now, after=after, **bound):
            if at <= limit:
                return at
    return None


def _live_rows(db, user, ids: Sequence[str]) -> dict:
    """``{id: SocialConnection}``: the user's accounts among ``ids``, a channel paused past the plan's channels
    left out — to the chat it does not exist."""
    from app.models.social_connection import SocialConnection
    from app.services.plan_limits import paused_connection_ids

    if not ids:
        return {}
    paused = paused_connection_ids(db, user.id)
    return {
        str(c.id): c for c in db.query(SocialConnection).filter(
            SocialConnection.user_id == user.id, SocialConnection.id.in_(ids),
        ).all() if c.id not in paused
    }


def queue_time(db, user, post, accounts: Sequence, after: Optional[datetime] = None,
               before: Optional[datetime] = None) -> tuple[Any, str]:
    """``(at, how)`` for a Studio queue of ``post`` to ``accounts``, no time before
    ``after`` when given (:func:`queue_start`; ``at`` None: no slot from then) nor from
    ``before`` on (:func:`queue_end`, only with ``after``).

    "Queue post 2" took each account's next free slot by the pace alone, which
    ignores dated drafts: post 2 landed at Mon 20:00 on post 1's placed draft while
    its own draft sat at Tue 20:00, two posts at one time on the Plan tab. A Studio
    plan is one post a day (``slot_spread``), so a queue keeps it:

    * ``"placed"`` — the post's own placed time, while ahead and pace-free;
    * ``"spread"`` — else the next slot ``slot_spread.spread`` leaves free (a day
      with no other post of these accounts, 2 h from any);
    * ``"slot"`` — else ``NEXT_SLOT``, each account's next free slot by the pace
      (with ``after``: the first slot from then every account's pace lets in);
      inside a named window (``before``) the window's remaining slots instead,
      a second post a day before a third (:func:`_window_fill`), and a full
      window is ``at`` None — never a time past it.

    With ``after`` inside the 30 days scheduling holds, every pick stays inside them.
    """
    from app.services.publish.queue import NEXT_SLOT, SlotQueue
    from app.services.publish import MCP_HORIZON
    from app.services.publish.slot_spread import spread

    now = datetime.now(timezone.utc)
    ids = [str(cid) for cid in accounts if cid]
    rows = _live_rows(db, user, ids)
    connections = [rows[cid] for cid in ids if cid in rows]
    if not connections:
        return NEXT_SLOT, "slot"  # no account of the user's: schedule() refuses it
    placed = _placed_slot(post, now)
    if (placed is not None and (after is None or placed >= after) and (before is None or placed < before)
            and _pace_free(db, connections, placed)):
        return placed, "placed"
    if after is None:
        found = spread(db, connections, 1, now=now)
        return (found[0], "spread") if found else (NEXT_SLOT, "slot")
    # Scheduling holds 30 days from now (``MCP_HORIZON``), as ``studio_placement.place``
    # does: a first day inside them looks for slots only up to them. "From Dec 14" on
    # Nov 18 with Dec 14-18 full took Dec 19 and got the generic "more than 30 days
    # ahead"; it now picks inside them, or is ``no_slot_from``. A first day past them is the
    # user's own date: its first slot is scheduled there (``schedule`` has no far bound).
    limit = now + MCP_HORIZON
    window = before is not None and before <= limit
    if window:
        limit = before - timedelta(seconds=1)  # the window's last day, never its next midnight
    inside = after <= limit
    bound = {"horizon_days": (limit - max(now, after)).days + 1} if inside else {}
    found = [at for at in spread(db, connections, 1, now=now, after=after, **bound) if not inside or at <= limit]
    if found:
        return found[0], "spread"
    if window:
        return _window_fill(db, connections, now, after, limit, bound), "slot"
    queue = SlotQueue(db, connections[0], after=after, now=now, **bound)
    while (at := queue.take_next()) is not None:
        if inside and at > limit:
            break
        if _pace_free(db, connections, at):
            return at, "slot"
    return None, "slot"


def card_queue_time(db, user, session_post: dict, accounts: Sequence) -> list[tuple[str, datetime]]:
    """``[(account id, at)]``: the time the board card's Queue button would take on each
    account now, by :func:`queue_time` itself — never a second copy of
    its rule: its post is the card's saved draft (the user's own), an unsaved card a post
    with no placed time (the queue saves it undated first). Its ``NEXT_SLOT`` is each
    account's own slot, found as the schedule finds it (``mcp.schedule_ops.resolve_slot``,
    ``bulk_delivery_ops``); an account with none (or not the user's) is left out — the
    queue refuses it. A read only: a slots-off account is the button's own (no Queue)."""
    from types import SimpleNamespace

    from app.mcp.errors import McpFailure
    from app.mcp.schedule_ops import resolve_slot
    from app.services.studio_actions import _owned_post

    saved_id = session_post.get("saved_draft_id")
    post = _owned_post(db, user, saved_id) if saved_id else None
    if post is None:
        post = SimpleNamespace(status="draft", event_date=None, created_at=None)
    at, _how = queue_time(db, user, post, accounts)
    ids = list(dict.fromkeys(str(cid) for cid in accounts if cid))
    rows = _live_rows(db, user, ids)
    mine = [rows[cid] for cid in ids if cid in rows]
    if isinstance(at, datetime):
        return [(str(c.id), at) for c in mine]
    out = []
    for connection in mine:
        try:
            out.append((str(connection.id), resolve_slot(db, connection)))
        except (McpFailure, ValueError):  # no slot in the 30 days, or slots off: the queue refuses it
            continue
    return out


def slots_off_result(db, user, post, accounts: Sequence, session_post_id: Optional[str] = None) -> Optional[dict]:
    """A queue on accounts whose posting slots are off is refused whole:
    op ``schedule_next_slot``, code ``slots_off``, the slots-off accounts in
    ``connection_ids`` and their handles in ``params.accounts``; None when every one is on."""
    from app.services import studio_actions
    from app.services.publish.queue import SLOTS_OFF, handles, slots_off_ids

    ids = [str(cid) for cid in accounts if cid]
    if not ids:
        return None
    rows = list(_live_rows(db, user, ids).values())
    off_ids = slots_off_ids(db, [c.id for c in rows])
    off = [c for c in rows if c.id in off_ids]
    if not off:
        return None
    return studio_actions.ActionResult(
        op="schedule_next_slot", ok=False, code=SLOTS_OFF, post_id=str(post.id),
        session_post_id=session_post_id, connection_ids=[str(c.id) for c in off],
        params={"accounts": handles(off)},
    ).as_dict()


def schedule_post(db, user, post, accounts: Sequence, at, session_post_id: Optional[str] = None,
                  after: Optional[datetime] = None, before: Optional[datetime] = None) -> list[dict]:
    """``studio_actions.schedule`` of ``post`` at ``at``, its results as dicts; a queue
    (``NEXT_SLOT``) at :func:`queue_time`'s time, still answered as a queue — op
    ``schedule_next_slot``, code ``queued`` — with ``params.slot`` saying which time,
    and ``params.from`` the first day it was held to (``after``); no slot from that
    day is ``no_slot_from``, never a time before it."""
    from app.services import studio_actions
    from app.services.publish.queue import NEXT_SLOT

    how = None
    since = {"from": after.isoformat()} if after is not None else {}
    if after is not None and before is not None:
        since["to"] = before.isoformat()
    if at == NEXT_SLOT:
        refused = slots_off_result(db, user, post, accounts, session_post_id)
        if refused is not None:
            return [refused]
        at, how = queue_time(db, user, post, accounts, after=after, before=before)
        if at is None:
            return [studio_actions.ActionResult(
                op="schedule_next_slot", ok=False, code="no_slot_from", post_id=str(post.id),
                session_post_id=session_post_id, connection_ids=[str(c) for c in accounts], params=since,
            ).as_dict()]
    out = []
    for result in studio_actions.schedule(db, user, post, accounts, at, session_post_id=session_post_id):
        payload = result.as_dict()
        if how is not None and payload.get("op") == "schedule":
            payload["op"] = "schedule_next_slot"
            if payload.get("code") == "scheduled":
                payload["code"] = "queued"
                payload["params"] = {**(payload.get("params") or {}), "slot": how, **since}
            elif since:
                payload["params"] = {**(payload.get("params") or {}), **since}
        out.append(payload)
    return out


__all__ = ["card_queue_time", "first_day", "queue_end", "queue_start", "queue_time", "schedule_post", "slots_off_result"]
