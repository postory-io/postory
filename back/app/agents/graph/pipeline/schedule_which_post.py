"""A SCHEDULE "which post?" lists every post it could be, and a post named by its kind alone is asked.

Two scheduled posts — board post 1 of this chat and another chat's — and "cancel my scheduled post":

- the planner asked with ``candidates=[1]`` (the board) and ``calendar_candidates=[n]`` (the other one), but the
  reply built its list from two or more calendar lines alone, so it said "Pick one below." over nothing. Now the
  board candidates join the calendar ones as one list, each board post marked with its number (:func:`choices`);
  a cancel, move or retry asked with fewer than two posts lists every scheduled post that fits (:func:`widened`).
- now and then the planner cancelled board post 1 itself. Each op says how the user's words name its post
  (``ScheduleOp.named_by``, the model's read of the text); one whose words name only what the post is
  (``kind``: "my scheduled post") while two or more scheduled posts fit becomes that ask (:func:`guessed`).

A schedule named by its kind alone ("schedule a post") with nothing on the board never takes a draft with no words
and no file: it is asked among the drafts that have some, done on the one, or answered that there is nothing here to
schedule yet (:func:`schedulable`).

From the plan's fields and the turn's numbered list only, never words. Nothing changes until the user
picks; the ask is remembered so the answer completes the request (``schedule.schedule_apply_node``).
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.graph.pipeline.schedule_none_on_day import none_on_day as _none_on_day, searches as _searches
from app.agents.graph.reply_language import quoted

#: Ops on a post already on the calendar, and which of its lines fit a post named by its kind alone.
_FIT_FAILED = {"cancel": False, "move": False, "retry": True}


def _listing(state: Any) -> list[dict]:
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY

    return list(state.get(SCHEDULE_LIST_KEY) or [])


def _fitting(state: Any, action: str, connection_ids: list[str]) -> list[int]:
    """The CALENDAR [n] of each post a cancel / move (scheduled) or retry (failed) named by its kind alone could
    mean, one line per post, on the named accounts when there are any."""
    failed, named = _FIT_FAILED[action], {str(c) for c in connection_ids}
    out, seen = [], set()
    for n, item in enumerate(_listing(state), 1):
        if item.get("kind") != "scheduled" or (item.get("status") == "failed") != failed:
            continue
        if named and not named & {str(c) for c in item.get("connection_ids") or [item.get("connection_id")]}:
            continue
        if item.get("post_id") not in seen:
            seen.add(item.get("post_id"))
            out.append(n)
    return out


def _ask(plan: Any, action: str, numbers: list[int]) -> Any:
    return plan.model_copy(update={"operations": [], "error_code": "needs_post", "error": "", "candidates": [],
                                   "calendar_candidates": numbers, "needs_post_action": action})


def guessed(state: Any, plan: Any) -> Optional[Any]:
    """The plan as "which one?" when its one op is a cancel, move or retry whose words name its post by its kind
    alone (``named_by='kind'``, no ``post_id`` and no day) while two or more such posts fit; else None."""
    if len(plan.operations) != 1:
        return None
    op = plan.operations[0]
    if op.action not in _FIT_FAILED or op.named_by != "kind" or op.post_id or op.ref_date or op.ref_time:
        return None
    fits = _fitting(state, op.action, op.connection_ids)
    return _ask(plan, op.action, fits) if len(fits) > 1 else None


#: A schedule of a post named by its kind alone: which posts it can be.
_SCHEDULE_ACTIONS = ("schedule", "schedule_next_slot")
#: The no-op code a schedule by kind gets when no post here can be scheduled (code's own, never the planner's).
NOTHING_TO_SCHEDULE = "nothing_to_schedule"


def _drafts(state: Any, connection_ids: list[str]) -> list[int]:
    """The CALENDAR [n] of each draft a schedule named by its kind alone could mean: a draft with something to
    post (never ``blank``), not a board post's line, on the named accounts (a draft on no account fits any)."""
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED
    from app.agents.graph.pipeline.schedule_targets import board_refs

    named, refs = {str(c) for c in connection_ids}, board_refs(state)
    out, seen = [], set()
    for n, item in enumerate(_listing(state), 1):
        if item.get("kind") != "draft" or item.get("blank") or item.get("found") or item.get("last_acted") \
                or item.get(CHAT_ARCHIVED) or str(item.get("post_id") or "") in refs:
            continue
        accounts = {str(c) for c in item.get("connection_ids") or [] if c}
        if named and accounts and not named & accounts:
            continue
        if item.get("post_id") not in seen:
            seen.add(item.get("post_id"))
            out.append(n)
    return out


def _from_drafts(state: Any, plan: Any, action: str, connection_ids: list[str]) -> Any:
    """A "which post?" for a schedule that names no post it can be, with nothing on the board, as the drafts that
    can be scheduled: none → :data:`NOTHING_TO_SCHEDULE`; one → a schedule op on it (its time asked if none was
    named); several → "which one?" among them (round 2: the planner asked over no candidates while
    one real draft sat next to an empty one)."""
    fits = _drafts(state, connection_ids)
    if not fits:
        return _nothing_to_schedule(plan)
    return _on(plan, action, fits[0]) if len(fits) == 1 else _ask(plan, action, fits)


def _on(plan: Any, action: str, n: int) -> Any:
    """The plan as one schedule op on CALENDAR [n] — an ask over one post is no question (its time is asked if
    none was named)."""
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    op = ScheduleOp(action=action, list="calendar", position=n, named_by="kind")
    return plan.model_copy(update={"operations": [op], "error_code": "", "error": "", "candidates": [],
                                   "calendar_candidates": []})


def _nothing_to_schedule(plan: Any) -> Any:
    return plan.model_copy(update={"operations": [], "error_code": NOTHING_TO_SCHEDULE, "error": "",
                                   "candidates": [], "calendar_candidates": []})


def schedulable(state: Any, plan: Any) -> Optional[Any]:
    """A schedule of a post named by its kind alone ("schedule a post": ``named_by='kind'``, no day or time), with
    nothing on the board or on a draft with nothing to post, as what can be scheduled here — never the empty draft
    the planner picked: no draft with words or a file → :data:`NOTHING_TO_SCHEDULE`; one → the op on it; several
    → "which one?". A schedule "which post?" drops the empty drafts it lists; with nothing on the board, one over
    no post it can be is asked among the drafts, and one over a single draft is done on it. Else None."""
    from app.agents.graph.pipeline.schedule_ops import resolve_target

    board, listing = list(state.get("posts") or []), _listing(state)
    if not plan.operations:
        if plan.error_code != "needs_post" or getattr(plan, "needs_post_action", "") not in _SCHEDULE_ACTIONS:
            return None
        keep = [n for n in plan.calendar_candidates if 1 <= n <= len(listing) and not listing[n - 1].get("blank")]
        if not plan.candidates and not board:
            if not keep:
                return _from_drafts(state, plan, plan.needs_post_action, [])
            if len(keep) == 1 and listing[keep[0] - 1].get("kind") == "draft":
                return _on(plan, plan.needs_post_action, keep[0])
        if keep == list(plan.calendar_candidates):
            return None
        return plan.model_copy(update={"calendar_candidates": keep})
    if len(plan.operations) != 1:
        return None
    op = plan.operations[0]
    if op.action not in _SCHEDULE_ACTIONS or op.named_by != "kind" or op.ref_date or op.ref_time:
        return None
    target = resolve_target(state, op)
    if target is not None and target[0] == "board":
        return None
    blank = target is not None and bool(target[1].get("blank"))
    if board and not blank:
        return None
    board_ns = list(range(1, len(board) + 1))
    fits = _drafts(state, op.connection_ids)
    if len(board_ns) + len(fits) == 0:
        return _nothing_to_schedule(plan)
    if len(board_ns) + len(fits) == 1:
        where = {"list": "board", "position": 1} if board_ns else {"list": "calendar", "position": fits[0]}
        if target is not None and not blank and target[1] is listing[fits[0] - 1]:
            return None
        return plan.model_copy(update={"operations": [op.model_copy(update={**where, "post_id": ""})],
                                       "error_code": "", "error": ""})
    return plan.model_copy(update={"operations": [], "error_code": "needs_post", "error": "", "candidates": board_ns,
                                   "calendar_candidates": fits, "needs_post_action": op.action})


#: Most posts a calendar edit's "which one?" lists.
EDIT_CHOICES = 8


def edit_pending(state: Any) -> bool:
    """This turn asks to change the text of a calendar post, to be made once the open puts it on the board
    (``edit_first.EDIT_AFTER_KEY``): a structured fact of the turn, never the reply's words."""
    from app.agents.graph.pipeline.edit_first import EDIT_AFTER_KEY

    return isinstance(state.get(EDIT_AFTER_KEY), dict)


def _edit_fits(state: Any, connection_ids: Any = ()) -> list[int]:
    """The CALENDAR [n] of each post a calendar edit can open, one line per post, soonest first: an upcoming
    scheduled post or a draft with something in it (never failed, blank, found, last acted or archived in this
    chat), on the named accounts when there are any."""
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED

    named = {str(c) for c in connection_ids or [] if c}
    out, seen = [], set()
    for n, item in enumerate(_listing(state), 1):
        if item.get("kind") not in ("scheduled", "draft") or item.get("status") == "failed" or item.get("blank") \
                or item.get("found") or item.get("last_acted") or item.get(CHAT_ARCHIVED):
            continue
        if named and not named & {str(c) for c in item.get("connection_ids") or [item.get("connection_id")] if c}:
            continue
        if item.get("post_id") not in seen:
            seen.add(item.get("post_id"))
            out.append(n)
    return out


def _off_board(state: Any, numbers: list[int]) -> list[int]:
    """``numbers`` without the lines that are board posts (``schedule_targets.board_refs``)."""
    from app.agents.graph.pipeline.schedule_targets import board_refs

    refs, listing = board_refs(state), _listing(state)
    return [n for n in numbers if str(listing[n - 1].get("post_id") or "") not in refs]


def _one_day(state: Any, numbers: list[int]) -> str:
    """The local day every one of CALENDAR ``numbers`` is on, else "" (none, or several days)."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone
    from app.agents.graph.pipeline.schedule_targets import local_label

    listing = _listing(state)
    days = {local_label(listing[n - 1]["at"], chat_zone(state), date=True) if listing[n - 1].get("at") else ""
            for n in numbers if 1 <= n <= len(listing)}
    return days.pop() if len(days) == 1 else ""


def _open(plan: Any, n: int) -> Any:
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    op = ScheduleOp(action="open", list="calendar", position=n, named_by="kind")
    return plan.model_copy(update={"operations": [op], "error_code": "", "error": "", "candidates": [],
                                   "calendar_candidates": []})


def _picked(state: Any, op: Any) -> bool:
    """Whether the words that single out ``op``'s post are this message's or the asked request's (the
    request the last reply asked about, the carry): its ``pick_quote`` (words in order), or the hour of its
    ``ref_time`` (a number, never one of the new time's words: ``at_quote``). A pick by an earlier message's words
    ("the 09:00 one" answering the last "which one?", read again for the same request sent anew) is none.
    Provenance only."""
    from app.agents.shared.turn_quotes import hour_said, words_in_order_this_turn

    if op.pick_quote and words_in_order_this_turn(state, op.pick_quote, asked_ok=True):
        return True
    return bool(op.ref_time) and hour_said(state, op.ref_time, asked_ok=True, besides=op.at_quote)


#: How the user's words name a post apart from its day ("post 2", "it", "the coffee one", "both"): a day named
#: beside them asks nothing (``ScheduleOp.named_by``).
_NAMED_APART = ("number", "it", "words", "all")
#: Of those, the ways that name the post with no words of its own ("it", "post 2", "both"): a leftover ref_time
#: never makes such an op stale, and it is never switched to another post.
NAMED_OUTRIGHT = ("number", "it", "all")


def _day_fits(state: Any, op: Any) -> list[int]:
    """The CALENDAR [n] of each post on ``op.ref_date`` (the chat's local day), on the op's accounts when it names
    any, one line per post, soonest first — a cancel's scheduled ones and a retry's failed ones when the day holds
    any (``day_choices``'s whole day otherwise)."""
    from app.agents.graph.pipeline.schedule_targets import of_kind

    named, listing = {str(c) for c in op.connection_ids or [] if c}, _listing(state)
    out, seen = [], set()
    for n, item in enumerate(listing, 1):
        if not _on_day(state, n, op.ref_date) or item.get("post_id") in seen:
            continue
        if named and not named & {str(c) for c in item.get("connection_ids") or [item.get("connection_id")] if c}:
            continue
        seen.add(item.get("post_id"))
        out.append(n)
    return of_kind(op.action, listing, out)


def _upcoming(state: Any, op: Any) -> list[int]:
    """The CALENDAR [n] of each post ``op`` can be with no day named, as ``schedule_targets.unnamed_post`` lists
    them (scheduled posts for a cancel, move or retry; drafts too otherwise; never the last acted)."""
    from app.agents.graph.pipeline.schedule_targets import UNNAMED_CHOICES, _ON_SCHEDULED_OPS

    named = {str(c) for c in op.connection_ids or [] if c}
    kinds = ("scheduled",) if op.action in _ON_SCHEDULED_OPS else ("scheduled", "draft")
    out, seen = [], set()
    for n, item in enumerate(_listing(state), 1):
        if item.get("kind") not in kinds or item.get("status") == "failed" or item.get("last_acted") \
                or item.get("blank") or item.get("post_id") in seen:
            continue
        if named and not named & {str(c) for c in item.get("connection_ids") or [item.get("connection_id")] if c}:
            continue
        seen.add(item.get("post_id"))
        out.append(n)
    return out[:UNNAMED_CHOICES]


def pick_check(state: Any, plan: Any) -> Any:
    """Each op that acts on one post (open, move, retry, cancel, delete, duplicate, publish now — on a board post or a
    calendar one alike) on a post this turn's words single out. An op whose pick words are not this
    message's or the asked request's (:func:`_picked`), or whose post a day alone names (``ref_date``, no pick)
    while that day holds several posts, is no pick:

    - a day named: "which one?" lists every post on it (:func:`_day_fits`; a calendar edit's: :func:`_edit_fits`);
      the one post there is the op's (a calendar edit opens it); none there: "which one?" over the posts the op can
      be (:func:`_upcoming`), never another day's post acted on;
    - no day: a calendar edit's plan is emptied (:func:`edit_asked` asks among the upcoming posts); another op names
      no post and ``schedule_targets.unnamed_post`` asks, or takes the one post it can be.

    Else ``plan``. "Edit my Friday draft: add a question" sent again after "the 09:00 one" re-opened that draft by the
    last message's pick and added a second question; "cancel my Friday post" sent again could cancel by it too. Only
    WHICH post is checked here: the new time of a move may come from earlier words.

    An op named by "it", a number or "all" (:data:`NAMED_OUTRIGHT`) is never made stale by its ``ref_time`` alone and
    never switched to another post: "Actually, move it to Sunday 13:00" carried the 12:00 of the move before and was
    asked; "Cancel it" on a post just cancelled, with its old time, would have cancelled the day's other post.
    With a stale ``pick_quote`` it is asked among the day's posts when several, else left as planned.

    A cancel or retry no words of this turn pick, on a day with none of its kind on its accounts, is that day's
    "none" line (:func:`_none_of_kind`) — even when the day's one post on them, a draft, is what it was planned on
    (live: "That post isn't scheduled." while an X post goes out that day)."""
    from app.agents.graph.pipeline.schedule_targets import _DAY_PICKED_OPS

    for i, op in enumerate(plan.operations):
        if op.action not in _DAY_PICKED_OPS:
            continue
        edit = op.action == "open" and edit_pending(state)
        picked = _picked(state, op)
        outright = op.named_by in NAMED_OUTRIGHT
        stale = bool(op.pick_quote or (op.ref_time and not outright)) and not picked
        day = op.ref_date
        if not stale and (picked or not day or op.named_by in _NAMED_APART):
            continue
        if edit:
            fits = [n for n in _edit_fits(state, op.connection_ids) if _on_day(state, n, day)] if day else []
        else:
            fits = _day_fits(state, op) if day else []
        if (none := _none_of_kind(state, plan, op)) is not None and (not outright or len(fits) > 1):
            # Friday's drafts are no cancel's list (r5); "Cancel my Friday Bluesky post" planned on the Bluesky
            # draft, the day's one post on Bluesky, with only an X post scheduled: said, never "That post isn't
            # scheduled." (r6 live)
            return none
        if (not stale or outright) and len(fits) < 2:
            continue  # "it" / "post 2" with a stale quote: asked among several, never moved onto another post
        if edit:
            if not day:
                return plan.model_copy(update={"operations": [], "error_code": "", "error": "", "candidates": [],
                                               "calendar_candidates": [], "ref_date": "", **_accounts_of(op)})
            if len(fits) == 1:
                return _open(plan, fits[0])
            if not fits:
                return plan.model_copy(update={"operations": [], "error_code": "", "error": "", "candidates": [],
                                               "calendar_candidates": [], "ref_date": day, **_accounts_of(op)})
            asked = _ask(plan, "open", fits[:EDIT_CHOICES])
            return asked.model_copy(update=_accounts_of(op))
        if len(fits) > 1:
            return _ask(plan, op.action, fits[:EDIT_CHOICES])
        if day and not fits:  # nothing on the day named: asked, never another day's post acted on
            return _ask(plan, op.action, _upcoming(state, op))
        where = {"list": "calendar", "position": fits[0]} if fits else {"list": "calendar", "position": None}
        ops = list(plan.operations)
        ops[i] = op.model_copy(update={**where, "post_id": "", "pick_quote": "", "ref_time": "", "ref_date": ""})
        return plan.model_copy(update={"operations": ops, "candidates": [], "calendar_candidates": []})
    return plan


def _none_of_kind(state: Any, plan: Any, op: Any) -> Optional[Any]:
    """A cancel or retry whose day named (``op.ref_date``) holds no post of its kind (scheduled; failed) on its
    accounts: code's "none on that day" (:func:`_none_on_day`), or the plan left to its own search (``plan.find``,
    run by ``schedule_apply_node`` on a plan with no op); None when the day holds one, or lies past the list."""
    from app.agents.graph.pipeline.schedule_targets import DAY_KIND

    day = op.ref_date
    if not day or op.action not in DAY_KIND:
        return None
    kind = _fitting(state, op.action, op.connection_ids)
    if any(_on_day(state, n, day) for n in kind):
        return None
    if (none := _none_on_day(state, plan, op.action, day, kind, op.connection_ids)) is not None:
        return none
    if _searches(plan):
        return plan.model_copy(update={"operations": [], "error_code": "", "error": "", "candidates": [],
                                       "calendar_candidates": []})
    return None


def _accounts_of(op: Any) -> dict:
    """The plan-level accounts of a calendar edit asked in place of ``op``: its own, so :func:`edit_asked` keeps
    the list on them (live: "edit my Friday Bluesky draft" planned as an op on one Bluesky draft, asked
    over both, then re-widened to all four Friday drafts)."""
    return {"connection_ids": list(op.connection_ids or []),
            "accounts_quote": op.network_quote or op.accounts_quote or ""}


def edit_asked(state: Any, plan: Any) -> Any:
    """A calendar edit ("edit my Friday draft: add a question") the planner planned nothing for, as code's
    "which one?" over the posts it can be (:func:`_edit_fits`) — with a day named (``plan.ref_date``) those on that
    local day:

    - no op, no candidate, no question of its own: one such post is opened — never one on another day than the one
      named: with none on it, the "which one?" lists every upcoming post; none leaves ``plan`` (
      an empty plan's model-written reply asked "Which Friday draft?" and the answer had nothing to
      carry);
    - its own "which one?" over some of a day's posts lists every post on that day (``plan.ref_date``, else the day
      all its candidates are on): it listed 2 of 4 Friday drafts, both Bluesky ones missing;
    - its own line in place of an op ("That post is already on the board, so there's no calendar post to open" for
      "a different Friday draft") asks among the posts it can be (:func:`_not_a_dead_end`), never a dead end;
      with no day named code asks among the upcoming ones.

    Else ``plan``."""
    if plan.operations or not edit_pending(state):
        return plan
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_FOUND_KEY

    if (plan.find is not None and not plan.find.empty()) or isinstance(state.get(SCHEDULE_FOUND_KEY), dict):
        return plan  # a search asked or run: its own answer (not found, went out) stands

    accounts = _plan_accounts(state, plan)
    out = _edit_fits(state, accounts)
    day = getattr(plan, "ref_date", "")
    if day and not plan.candidates and not (plan.error_code == "post_not_found" and plan.error) \
            and not any(_on_day(state, n, day) for n in out) \
            and (none := _none_on_day(state, plan, "open", day, out, accounts)) is not None:
        return none  # never "which one?" over none (r5)
    if plan.error_code == "needs_post" and (plan.candidates or plan.calendar_candidates):
        return _whole_day(state, plan, out)
    if plan.error or plan.error_code not in ("", "other"):
        return _not_a_dead_end(state, plan, out, day)
    if plan.candidates or plan.calendar_candidates:
        return plan
    out = ([n for n in out if _on_day(state, n, day)] if day else out)[:EDIT_CHOICES]
    if not out:
        return plan
    if len(out) == 1:
        return _open(plan, out[0])
    return plan.model_copy(update={"operations": [], "error_code": "needs_post", "error": "", "candidates": [],
                                   "calendar_candidates": out, "needs_post_action": "open"})


def _plan_accounts(state: Any, plan: Any) -> list[str]:
    """The accounts a plan with no op names for the post it means (``plan.connection_ids``: "my Friday Bluesky
    draft"; an op's own when code asked in its place, :func:`_accounts_of`) — never when its ``accounts_quote`` is
    words of an earlier message, not this one's or the asked request's: that account never narrows this list. A
    calendar edit's lists are of posts on them (the planner's [2, 4] — the two Bluesky drafts — was
    widened to all four Friday drafts). Provenance only; ids with no quote are trusted as an op's are."""
    from app.agents.shared.turn_quotes import words_in_order_this_turn

    ids = [str(c) for c in getattr(plan, "connection_ids", None) or [] if c]
    quote = getattr(plan, "accounts_quote", "")
    return ids if ids and (not quote or words_in_order_this_turn(state, quote, asked_ok=True)) else []


def _not_a_dead_end(state: Any, plan: Any, out: list[int], day: str) -> Any:
    """A calendar edit the planner answered with its own line and no op on a day named (``plan.ref_date``), as
    "which one?" over that day's posts — those not on the board when two or more are ("a different Friday draft"
    while one is there), else all of them. Never opened: the line may say none fits.

    No day: the posts it can be (:func:`_edit_fits`, soonest first) join its line ("Which Friday?") — the line
    may be a dead end that even claims the change made ("That Friday post is already open on the board, and the edit
    was completed."): the reply is code's "nothing changed yet, which one?" over them
    (``schedule_refusals.edit_not_made_text``). Fewer than two: ``plan`` — the model rewrites its line told nothing
    changed (``schedule_reply.schedule_facts``), else code's line goes out (``schedule_finalize``)."""
    if not day:
        if plan.error_code in ("", "other") and not plan.candidates and not plan.calendar_candidates and len(out) > 1:
            return plan.model_copy(update={"calendar_candidates": out[:EDIT_CHOICES], "needs_post_action": "open"})
        return plan
    if plan.error_code not in ("", "other", "post_not_found"):
        return plan
    fits = [n for n in out if _on_day(state, n, day)]
    off = _off_board(state, fits)
    fits = off if len(off) > 1 else fits
    return _ask(plan, "open", fits[:EDIT_CHOICES]) if len(fits) > 1 else plan


def _whole_day(state: Any, plan: Any, out: list[int]) -> Any:
    """A calendar edit's "which one?" the planner asked over some of a day's posts, over every post on that day
    (``plan.ref_date``, else the one day its calendar candidates are on) — on the accounts it names
    (:func:`_plan_accounts`, already in ``out``); else ``plan``."""
    day = getattr(plan, "ref_date", "") or (_one_day(state, plan.calendar_candidates)
                                            if plan.calendar_candidates and not plan.candidates else "")
    fits = [n for n in out if _on_day(state, n, day)][:EDIT_CHOICES] if day else []
    if len(fits) < 2 or set(fits) <= set(plan.calendar_candidates):
        return plan
    return _ask(plan, plan.needs_post_action or "open", fits)


def _on_day(state: Any, n: int, day: str) -> bool:
    """Whether CALENDAR [n] is on the local ``day`` (``YYYY-MM-DD``) of the chat's zone: its ``at``, never words."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone
    from app.agents.graph.pipeline.schedule_targets import local_label

    at = _listing(state)[n - 1].get("at")
    return bool(at) and local_label(at, chat_zone(state), date=True) == day


def keeps_edit_request(state: Any) -> bool:
    """A no-op reply of a calendar edit leaves its request (the change in it) for the next turn, whatever the reply
    says: a model-written one asks even over a "not found" ("no draft at 16:00 — the nearest are 15:00 and 17:00"),
    and the answer must not come orphaned. Its words never start a new post."""
    return edit_pending(state)


def _post_keys(state: Any, plan: Any) -> list[str]:
    """The distinct posts a "which post?" names: a board post by its saved draft (else its number), a calendar
    line by its post id."""
    from app.agents.graph.pipeline.schedule_targets import board_candidates

    board, listing = list(state.get("posts") or []), _listing(state)
    keys = [_board_key(board, n) for n in board_candidates(state, plan.candidates)]
    keys += [str(listing[n - 1].get("post_id") or "") for n in plan.calendar_candidates if 1 <= n <= len(listing)]
    return list(dict.fromkeys(keys))


def _board_key(board: list, n: int) -> str:
    post = board[n - 1] if isinstance(board[n - 1], dict) else {}
    return str(post.get("saved_draft_id") or f"board:{n}")


def widened(state: Any, plan: Any) -> Any:
    """A cancel, move or retry "which post?" naming fewer than two posts lists every post of that kind when two or
    more fit (the planner's ``candidates=[1]`` with another chat's post scheduled too); else ``plan``. A cancel or
    retry asked with a day named keeps to that day (:func:`_on_day_named`)."""
    from app.agents.graph.pipeline.schedule_targets import DAY_KIND, of_kind

    action = getattr(plan, "needs_post_action", "")
    if plan.operations or plan.error_code != "needs_post" or action not in _FIT_FAILED:
        return plan
    if action in DAY_KIND and getattr(plan, "ref_date", ""):
        return _on_day_named(state, plan, action)
    if action == "move" and getattr(plan, "ref_date", "") and (none := _no_move_on_day(state, plan)) is not None:
        return none
    listing = _listing(state)
    numbers = [n for n in plan.calendar_candidates if 1 <= n <= len(listing)]
    if numbers and (kept := of_kind(action, listing, numbers)) != numbers:  # only the posts it can act on
        plan = plan.model_copy(update={"calendar_candidates": kept})
    if len(_post_keys(state, plan)) > 1:
        return plan
    fits = _fitting(state, action, [])
    return _ask(plan, action, fits) if len(fits) > 1 else plan


def _no_move_on_day(state: Any, plan: Any) -> Optional[Any]:
    """A move's "which one?" with a day named that holds no scheduled post on the accounts it names: code's "No
    Bluesky post is scheduled on Fri Nov 27." (:func:`_none_on_day`) — the planner's own line said "I couldn't find
    a post like that on any of your accounts" with an X post that Friday. None when the day holds
    one: the move's "which one?" stays as it was."""
    accounts = _plan_accounts(state, plan)
    fits = _fitting(state, "move", accounts)
    if any(_on_day(state, n, plan.ref_date) for n in fits):
        return None
    return _none_on_day(state, plan, "move", plan.ref_date, fits, accounts)


def _on_day_named(state: Any, plan: Any, action: str) -> Any:
    """The planner's own cancel or retry "which one?" with a day named (``plan.ref_date``), over that day's posts it
    can act on (scheduled ones for a cancel, failed ones for a retry): several → asked over them all; none → code's
    plain "nothing scheduled on Fri Nov 27" (:func:`_none_on_day`); one → the op on it, the day rule
    :func:`pick_check` and ``day_choices`` apply to an op on that day. Never run on another day's post or on one of
    several: r4 ran the one cancellable post of the planner's list, a Saturday post for "my Friday post", or the
    12:00 one of two Friday posts. On the accounts it names (``plan.connection_ids``), the op too,
    and its "none" line names them (r6)."""
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    accounts = _plan_accounts(state, plan)
    fits = _fitting(state, action, accounts)
    on_day = [n for n in fits if _on_day(state, n, plan.ref_date)]
    if not on_day:
        none = _none_on_day(state, plan, action, plan.ref_date, fits, accounts)
        return plan if none is None else none  # a day the list cannot hold, or a search asked: the plan's own
    if len(on_day) > 1:
        return _ask(plan, action, on_day[:EDIT_CHOICES])
    # The accounts named go on the op: "Cancel my Friday Bluesky post" on a post on X and Bluesky cancelled both
    # (the op ran on every delivery of the post).
    op = ScheduleOp(action=action, list="calendar", position=on_day[0], named_by="kind", connection_ids=accounts,
                    accounts_quote=plan.accounts_quote if accounts else "")
    return plan.model_copy(update={"operations": [op], "error_code": "", "error": "", "candidates": [],
                                   "calendar_candidates": []})


def choices(state: Any, plan: Any) -> tuple[list[int], list[str]]:
    """``(board numbers, calendar choice lines)`` for a "which post?" reply. Board candidates alone keep "post 1 or
    post 3?"; with a calendar candidate naming another post, every candidate is one line of a single list — a board
    post's calendar line, else its text — each board post marked "Post N in this chat", so none is dropped."""
    from app.agents.graph.pipeline.archive_offer import _preview
    from app.agents.graph.pipeline.schedule_targets import board_candidates, board_refs, calendar_choices
    from app.agents.graph.schedule_finalize import reply_uk  # finalize imports schedule_targets

    uk, listing, refs = reply_uk(state), _listing(state), board_refs(state)
    board_posts = list(state.get("posts") or [])
    board = board_candidates(state, plan.candidates)
    calendar = [n for n in dict.fromkeys(plan.calendar_candidates) if 1 <= n <= len(listing)]
    keys = {n: _board_key(board_posts, n) for n in board}
    others = [n for n in calendar if str(listing[n - 1].get("post_id") or "") not in keys.values()]
    if not others:
        return board, calendar_choices(state, calendar) if not board else []

    def line(n: int) -> str:
        """CALENDAR [n]'s choice, marked with its board number when it is a board post."""
        board_n = refs.get(str(listing[n - 1].get("post_id") or ""))
        text = (calendar_choices(state, [n]) or [""])[0]
        return _mark(board_n, text, uk) if board_n else text

    lines = []
    for n in board:
        rows = [i for i, item in enumerate(listing, 1) if str(item.get("post_id") or "") == keys[n]]
        row = next((i for i in rows if i in calendar), rows[0] if rows else None)
        post = board_posts[n - 1] if isinstance(board_posts[n - 1], dict) else {}
        lines.append(line(row) if row else _mark(n, quoted(_preview((post.get('parts') or [None])[0] or post.get('post'))), uk))
    return [], lines + [line(n) for n in others]


def _mark(board_n: int, line: str, uk: bool) -> str:
    return f"{'Пост' if uk else 'Post'} {board_n} {'у цьому чаті' if uk else 'in this chat'}: {line}"


__all__ = ["EDIT_CHOICES", "NOTHING_TO_SCHEDULE", "choices", "edit_asked", "edit_pending", "guessed", "keeps_edit_request",
           "pick_check", "schedulable", "widened"]
