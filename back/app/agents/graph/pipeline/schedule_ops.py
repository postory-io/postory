"""The SCHEDULE branch's code half: which post, which time, which accounts — and the
``services/studio_actions`` call each op becomes.

Everything a model wrote is a proposal; this module is the authorization:

* **posts** only from the board (``state["posts"]``) or the numbered calendar list
  ``schedule_context`` built this turn (``SCHEDULE_LIST_KEY``) — by position in that
  list, or an id that is in it. Any other id is ``unknown_post``;
* **a time** only when the op's ``at_quote`` words are the user's — this turn's
  message, or an earlier one of the chat it continues ("on X" after "move it to
  9:30 tonight") — in order, a word in any inflected form, a number
  exactly (``time_words_this_turn``: "Monday at 10:00" of "Monday, Wednesday and
  Friday at 10:00", one op per day; «…» of «…»);
  else ``needs_time`` ("which time?", naming the post). ``at_local`` is read
  in the user's chat timezone, the zone TURN_CLOCK showed the planner. A queue's
  first day (``range.from_date``) the same way: else ``needs_from_date``;
* **accounts** only among the chat's own (``studio_plan.state_connection_ids``) and
  the user's other connected ones (``nameable_accounts``); an
  op that names none takes the post's own accounts, one that names an account not
  the user's — or picks one in this turn's words (``accounts_quote``) the planner
  found none for — is refused (``unknown_account``), never widened to the post's own; a
  board post's move or cancel touches only the named accounts' deliveries;
* **an AI app's turn in its chat** (``generate_post``, ``studio_placement.agents_turn``) is drafts
  only: a save and the calendar or slot views run, every other op is refused
  (``drafts_only``) — nothing there schedules, moves, cancels, deletes or offers a
  publish under the in-app principal. A generation's own new posts may be scheduled as the app's own
  calls are (``services/generation_schedule``).
"""

from __future__ import annotations

import logging
import zoneinfo
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional, Sequence

from app.agents.graph.pipeline.accounts_plan import only_together
from app.agents.graph.pipeline.archived_refs import resolve_position
from app.agents.graph.pipeline.op_accounts import (
    delivery_accounts, named_accounts, op_ask, op_network, resolve_accounts,
)
from app.agents.graph.pipeline.schedule_card_ops import CardOps
from app.agents.graph.pipeline.schedule_more_ops import MoreOps
from app.agents.generation_turn import generation_id, may_schedule
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan, ScheduleOp
from app.agents.graph.pipeline.schedule_settings_ops import SETTINGS_OPS, SettingsOps
from app.agents.graph.pipeline.schedule_setup_ops import SETUP_OPS, SetupOps
from app.agents.shared.turn_quotes import time_words_this_turn, within_quote

logger = logging.getLogger(__name__)

#: This turn's numbered calendar list (``studio_plan.calendar_items``): ``schedule_context`` writes it,
#: and a search (``schedule.run_search``) appends its FOUND posts to it.
SCHEDULE_LIST_KEY = "_schedule_list"
#: This turn's search, once run: ``{"numbers": [its CALENDAR n], "matched": bool}``; None before
#: (``routing.domain_entry_node`` clears it), so a turn searches at most once.
SCHEDULE_FOUND_KEY = "_schedule_found"
#: ``{connection_id: platform}`` of the chat's accounts, for the reply's wording.
SCHEDULE_ACCOUNTS_KEY = "_schedule_accounts"
#: The results of this turn's ops (``ActionResult.as_dict()``), for finalize.
TURN_ACTIONS_KEY = "_turn_actions"
DEFAULT_VIEW_DAYS = 7  #: Days a calendar or slots view shows when the user named no range.
SLOTS_NAMED = 5  #: Free slots a "show my slots" reply names.
#: Where a result carries the board posts its op added until ``take_board_posts``.
BOARD_POST_PARAM = "_board_posts"
#: Where an ``archive_offered`` result carries its post's offer entry until ``take_archive_entries``.
ARCHIVE_PARAM = "_archive"
#: Ops a post that went out cannot take: its honest answer instead (``already_out``).
_NOT_FOR_PUBLISHED = ("move", "cancel", "open", "restore", "schedule", "schedule_next_slot", "publish_now", "retry")
#: Ops an archived post cannot take until it is restored.
_NOT_FOR_ARCHIVED = ("move", "cancel", "open", "schedule", "schedule_next_slot", "publish_now", "retry")
#: The ops an AI app's chat may run (drafts only, ``studio_placement.drafts_only_kind``).
#: A setup op is a draft change, so it runs there too; one that would cancel a delivery is refused there
#: (``schedule_setup_ops``).
DRAFTS_ONLY_OPS = ("save_draft", "show_calendar", "show_slots", "show_issues", "explain_failure", *SETUP_OPS,
                   *SETTINGS_OPS)


def drafts_only(state: Any) -> bool:
    """Whether the turn is an AI app's (``generate_post``), which saves drafts; the user's own turns in that chat are any
    chat turn. A generation may schedule its own new posts (:func:`_schedules`)."""
    from app.services.studio_placement import agents_turn

    return agents_turn(state)


def _schedules(state: Any, op: ScheduleOp) -> bool:
    """A generation's schedule of a board post (its own new one: ``agent_v2/generation_rules``)."""
    return generation_id(state) is not None and op.list == "board" and op.action in ("schedule", "schedule_next_slot")


def take_board_posts(results: list[dict]) -> list[dict]:
    """Pop the board posts this turn's ops added off their results (``run_plan``)."""
    return [post for r in results for post in (r.get("params") or {}).pop(BOARD_POST_PARAM, [])]


def take_archive_entries(results: list[dict]) -> list[dict]:
    """Pop the archive offer's entries off this turn's ``archive_offered`` results (``run_plan``)."""
    return [r["params"].pop(ARCHIVE_PARAM) for r in results if ARCHIVE_PARAM in (r.get("params") or {})]


def chat_zone(state: Any):
    """The user's chat timezone (``_timezone``; UTC when unknown)."""
    name = state.get("_timezone")
    if name:
        try:
            return zoneinfo.ZoneInfo(name)
        except (KeyError, ValueError, zoneinfo.ZoneInfoNotFoundError):
            pass
    return timezone.utc


def resolve_time(state: Any, op: ScheduleOp, target: Optional[tuple[str, dict]] = None) -> Optional[datetime]:
    """The op's time as an aware datetime, or None ("which time?").

    None unless ``at_quote``'s words are the user's, in order (``time_words_this_turn``):
    this turn's, the asked request's, or an earlier message of the chat (``chat_ok``,
    "I did write 9 30 today" after "move it to today 9:30 pm"). A time the user
    did not write is never used. Not one unbroken span: "Monday, Wednesday and Friday
    at 10:00" is three ops quoting "Monday at 10:00", …. Never the words naming which post (pick_quote).
    Its hour too (``schedule_hour.hour_named``): a number they wrote, their ``hour_quote`` or the
    ``target`` post's own time — "on friday" alone names none, but a new day keeps a post's one own time (``kept_hour``).
    """
    from app.agents.graph.pipeline.schedule_hour import hour_named, kept_hour, own_slots

    if not op.at_local or not time_words_this_turn(state, op.at_quote, asked_ok=True, chat_ok=True):
        return None
    slots, at_local = own_slots(state, target, delivery_accounts(state, op)), op.at_local
    own, own_days = {f"{s:%H:%M}" for s in slots}, {f"{s:%Y-%m-%d}" for s in slots}
    if not hour_named(state, at_local, op.at_quote, op.hour_quote, own):
        # A new day alone keeps the post's one own time; its own day asks ("two hours later").
        at_local = kept_hour(at_local, op.hour_quote, own, own_days)
        if at_local is None:
            return None
    if op.pick_quote and within_quote(op.at_quote, op.pick_quote):  # the words naming WHICH post, never its new time
        return None
    try:
        at = datetime.fromisoformat(at_local)
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=chat_zone(state))
    try:
        return at.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        # A model's 9999-12-31T23:59 in a zone behind UTC is past year 9999 there: "which time?",
        # never a crashed turn.
        return None


def _local_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return None


def view_range(state: Any, op: ScheduleOp) -> tuple[datetime, datetime]:
    """``[start, end)`` of a calendar or slots view: the op's local dates, else today
    plus :data:`DEFAULT_VIEW_DAYS`. At most 14 days."""
    zone = chat_zone(state)
    today = datetime.now(zone).date()
    first = _local_date(op.range.from_date) or today
    last = _local_date(op.range.to_date) or (first + timedelta(days=DEFAULT_VIEW_DAYS - 1))
    if last < first:
        last = first
    last = min(last, first + timedelta(days=13))
    start = datetime.combine(first, time(0), tzinfo=zone).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time(0), tzinfo=zone).astimezone(timezone.utc)
    return start, end


#: The deliveries an op takes, the first of these there is (:func:`_acted_line`), as a board post's ops do.
_QUEUED, _SENDING, _FAILED = ("pending", "reminded"), ("publishing",), ("failed",)


def _acted_line(state: Any, op: ScheduleOp, lines: list[dict]) -> dict:
    """The one line ``op`` acts on of its calendar post's ``lines``. A post named by its id stands on one line per time,
    status and mode ("next free slot" gives each account its own), and a found post's line holds queued and sending
    deliveries alike: its queued deliveries together, else those being sent, else the failed ones — a retry or a
    failure's reason the failed ones first. A cancel or a move naming an account takes the first of them on it. The
    line itself when it is all of that, else a new one with each delivery's own time (``schedule_hour.own_slots``)."""
    rows = list({d.get("scheduled_post_id") or id(d): {
        **d, "status": d.get("status") or line.get("status") or "pending", "mode": d.get("mode") or line.get("mode"),
        "at": d.get("at") or line.get("at"), "line": line}
        for line in lines if line.get("kind") == "scheduled" for d in line.get("deliveries") or [line]}.values())
    groups = [[r for r in rows if r["status"] in names] for names in (_QUEUED, _SENDING, _FAILED)]
    if op.action in ("retry", "explain_failure"):
        groups.insert(0, groups[2])
    elif op.action in ("cancel", "move") and sum(map(bool, groups)) > 1:
        named = delivery_accounts(state, op) or []
        groups = [g for g in groups[:2 if op.action == "cancel" else 3]
                  if any(str(r.get("connection_id")) in named for r in g)] + groups
    taken = next((g for g in groups if g), None)
    if taken is None:
        return lines[0]
    first = min(taken, key=lambda r: str(r["at"] or ""))
    if [r for r in rows if r["line"] is first["line"]] == taken:
        return first["line"]
    return {**first["line"], "status": first["status"], "mode": first["mode"], "at": first["at"],
            "scheduled_post_id": first.get("scheduled_post_id"), "connection_id": first.get("connection_id"),
            "connection_ids": list(dict.fromkeys(str(r.get("connection_id")) for r in taken)),
            "deliveries": [{k: r.get(k) for k in ("scheduled_post_id", "connection_id", "status", "mode", "at")}
                           for r in taken]}


def resolve_target(state: Any, op: ScheduleOp) -> Optional[tuple[str, dict]]:
    """``("board", session_post)`` or ``("calendar", item)``; None for a post the
    user could not have meant (not on the board, not in this turn's list)."""
    listing = list(state.get(SCHEDULE_LIST_KEY) or [])
    board = list(state.get("posts") or [])
    if op.list == "calendar":
        if op.position is not None:
            index = resolve_position(op.position, len(listing))
            return ("calendar", _acted_line(state, op, [listing[index]])) if index is not None else None
        lines = [i for i in listing if op.post_id and i.get("post_id") == op.post_id] or \
            [i for i in listing if op.post_id and i.get("scheduled_post_id") == op.post_id][:1]
        return ("calendar", _acted_line(state, op, lines)) if lines else None
    if op.position is not None:
        index = resolve_position(op.position, len(board))
        return ("board", board[index]) if index is not None else None
    if op.post_id:
        found = next((p for p in board if p.get("id") == op.post_id), None)
        return ("board", found) if found else None
    selected = state.get("selected_post_id")
    found = next((p for p in board if selected and p.get("id") == selected), None)
    if found:
        return "board", found
    if len(board) == 1:
        return "board", board[0]
    # "it" with nothing selected: the one post the last turn acted on (schedule_targets).
    from app.agents.graph.pipeline.schedule_targets import last_acted_post

    acted = last_acted_post(state)
    return ("board", acted) if acted is not None else None


def _result(op: str, code: str, **extra) -> dict:
    from app.services.studio_actions import ActionResult

    return ActionResult(op=op, ok=False, code=code, **extra).as_dict()


def _live_deliveries(db, user, post_id, statuses=("pending", "reminded")) -> list:
    """The post's deliveries in ``statuses`` (default: queued — what a move or cancel acts on)."""
    from app.models.scheduled_post import ScheduledPost

    return db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id == post_id,
                                          ScheduledPost.status.in_(statuses)).all()


class _Run(MoreOps, CardOps, SetupOps, SettingsOps):
    """One turn's ops against one DB session (``run_plan``); publish now, retry, duplicate, open and the views
    are :class:`schedule_more_ops.MoreOps`', a card's issues and a failure's reason ``schedule_card_ops``', a
    card's accounts and shared text ``schedule_setup_ops``', its network settings
    ``schedule_settings_ops``'."""

    def __init__(self, db, user, state):
        self.db, self.user, self.state = db, user, state
        self.results: list[dict] = []
        #: {session_post_id: draft id} saved this turn; finalize writes them back.
        self.saved: dict[str, str] = {}
        self.session_id = str(state.get("_session_id") or "")
        self._new_board: list[dict] = []
        self.untimed = False  #: no schedule op of the turn names a time (``run_plan``, ``MoreOps.op_schedule``)

    def add(self, result) -> None:
        from app.agents.graph.pipeline.schedule_undo import record_scheduled

        result = result if isinstance(result, dict) else result.as_dict()
        self.results.append(result)
        record_scheduled(self.state, result)  # a board post's deliveries this turn queued: its undo cancels them
        if self._new_board:
            result.setdefault("params", {})[BOARD_POST_PARAM] = self._new_board
            self._new_board = []
        self.mirror(results=[result])

    def mirror(self, **entry) -> None:
        """What this op committed, mirrored for a stopped turn's rescue (``in_progress``)."""
        from app.agents.tools.in_progress import add_in_progress_action
        add_in_progress_action(self.session_id, entry)

    def add_board_post(self, post: dict) -> dict:
        """A post the board gains (an opened calendar post, a copy), on the next result."""
        self._new_board.append(post)
        return post

    def draft_for(self, op_name: str, session_post: dict, accounts: Sequence = ()):
        """The board post as a draft (saved now, or the draft it already is; for
        ``accounts`` it never reached, the one that went out to its others)."""
        from app.services import studio_actions

        saved_id = self.saved.get(str(session_post.get("id")))
        if saved_id:
            # Saved by an earlier op of this turn: that draft, never a second copy.
            session_post = {**session_post, "saved_draft_id": saved_id,
                            "saved_revision": session_post.get("updated_at")}
        result, post = studio_actions.save_draft(
            self.db, self.user, self.state, session_post, unschedule=op_name == "save_draft", reopen_for=accounts,
        )
        if post is not None:
            self.saved[str(session_post.get("id"))] = str(post.id)
            self.mirror(marks={str(session_post.get("id")): {
                "saved_draft_id": str(post.id), "saved_revision": session_post.get("updated_at")}})
        elif op_name != "save_draft":
            self.add(result)
        return result, post

    def already_out(self, op_name: str, session_post: dict, accounts: list) -> bool:
        """Refuse a Queue, schedule or publish offer of this board post — sent as its
        shadow or its saved draft — to an account it is going out to, went out to, or
        reached only partly (``claims.refusal_for_copy``): the draft this op would save
        is a new copy, and the post would go out twice."""
        from app.services.publish.claims import refusal_for_copy

        refusal = refusal_for_copy(self.db, [session_post.get(k) for k in ("db_post_id", "saved_draft_id")], accounts)
        if refusal:
            self.add(_result(op_name, refusal[0], session_post_id=str(session_post.get("id")), connection_ids=refusal[1]))
        return bool(refusal)

    def saved_draft(self, session_post: dict):
        from app.services.studio_actions import _owned_post

        saved_id = self.saved.get(str(session_post.get("id"))) or session_post.get("saved_draft_id")
        return _owned_post(self.db, self.user, saved_id) if saved_id else None

    # -- ops ---------------------------------------------------------------
    def run(self, op: ScheduleOp) -> None:
        if op.action in SETTINGS_OPS:  # a draft change as the setup ops below
            self.run_settings(op)
            return
        if op.action in SETUP_OPS:  # a draft change: an AI app's chat runs it too (its own gate on a cancel)
            self.run_setup(op)
            return
        handler = getattr(self, f"op_{op.action}", None)
        if handler is None:
            self.add(_result(op.action, "unsupported"))
            return
        if op.action not in DRAFTS_ONLY_OPS and drafts_only(self.state) and not _schedules(self.state, op):
            self.add(_result(op.action, "drafts_only"))
            return
        if op.action in ("show_calendar", "show_slots", "delete_forever"):
            handler(op)
            return
        if named_accounts(self.state, op) == []:
            self.add(_result(op.action, "unknown_account", params={"list": op.list, "position": op.position}))
            return
        target = resolve_target(self.state, op)
        if target is None:
            self.add(_result(op.action, "unknown_post", params={"list": op.list, "position": op.position}))
            return
        if op.action == "cancel" and self.stop_rest(op, *target):
            return
        if target[0] == "calendar" and self.not_for(op, target[1]):
            return
        if self.held_by_setup(op, *target):  # its post's setup change was refused: never acted on (D4)
            return
        handler(op, *target)

    def op_save_draft(self, op, where, entry):
        if where == "calendar":
            self.add(_result("save_draft", "already_saved", post_id=entry.get("post_id")))
            return
        # A one-account chat's card from before posts kept their account (none on it), saved
        # from its button: on the account the card shows and names, never the chat's later one.
        named = named_accounts(self.state, op) or []
        if (len(named) == 1 and not entry.get("social_connection_id")
                and len(self.state.get("social_connection_ids") or []) <= 1):
            entry = {**entry, "social_connection_id": named[0]}
        result, _post = self.draft_for("save_draft", entry)
        self.add(result)

    def _schedule(self, op, where, entry, at, after=None, before=None):
        from app.agents.graph.pipeline.schedule_queue import schedule_post
        from app.services import studio_actions
        from app.services.studio_actions import _owned_post

        if where == "calendar":
            if entry.get("kind") == "scheduled":
                if self.add_accounts(op, entry, at, after, before):  # "add it to Bluesky too"
                    return
                if at is None or at == "next_slot":
                    self.add(_result(op.action, "already_scheduled", post_id=entry.get("post_id"),
                                     scheduled_post_ids=self.entry_rows(op, entry, widen=True), at=entry.get("at")))
                    return
                if self.off_accounts(op, entry):
                    return
                for row_id in self.entry_rows(op, entry):
                    self.add(studio_actions.move_delivery(self.db, self.user, row_id, at))
                return
            post = _owned_post(self.db, self.user, entry.get("post_id"))
            if post is None:
                self.add(_result(op.action, "not_found", post_id=entry.get("post_id")))
                return
            accounts = resolve_accounts(self.state, op, item=entry)
            if self._asks_account(op, accounts, entry):
                return
            for result in schedule_post(self.db, self.user, post, accounts, at, after=after, before=before):
                self.add(result)
            return
        generation = generation_id(self.state) is not None
        retimed = not generation and isinstance(at, datetime) and self._retime(op, entry, at)
        if not (accounts := resolve_accounts(self.state, op, session_post=entry)):
            if not retimed and not (not generation and self._date_with_no_account(op, entry, at)):
                self.add(_result(op.action, "needs_account", session_post_id=str(entry.get("id")),
                                 params={**op_ask(self.state, op, entry), "held": 1}))
            return
        # Queued already: the accounts it is not on yet, at that time or its own; else done.
        if (added := self.board_added(op, entry, accounts, at, retimed)) is None:
            return
        accounts, at = added
        if self.already_out(op.action, entry, accounts):
            return
        _saved, post = self.draft_for(op.action, entry, accounts)
        if post is None:
            return
        if generation:
            from app.services.generation_schedule import queue_or_date

            for result in queue_or_date(self.db, self.user, post, accounts, at, allowed=may_schedule(self.state),
                                        session_post_id=str(entry.get("id")), after=after, before=before):
                self.add(result)
            return
        for result in schedule_post(self.db, self.user, post, accounts, at, session_post_id=str(entry.get("id")),
                                    after=after, before=before):
            self.add(result)

    def _date_with_no_account(self, op, entry, at) -> bool:
        """A board post timed by a user with no account connected at all is a draft on that day, as a new post
        placed there is (``create_place``), never a request to repeat once one is connected. False
        with an account to choose, a list that could not be read, or no exact time: the op asks."""
        from app.agents.shared.connected_accounts import none_connected
        from app.services import studio_actions

        if not isinstance(at, datetime) or not none_connected(self.state):
            return False
        _saved, post = self.draft_for(op.action, entry)
        if post is None:
            return True  # its refusal is told
        dated = studio_actions.move_draft(self.db, self.user, post.id, at).as_dict()
        if dated["ok"]:
            dated.update(code="draft_saved", params={"not_scheduled": "needs_account"})
        self.add({**dated, "op": op.action, "session_post_id": str(entry.get("id"))})
        return True

    def _retime(self, op, entry, at) -> bool:
        """"Schedule post 1 for Tue 10:00" while queued for Mon 9:00 moves it there; False
        when nothing is queued, or all at that time already."""
        from app.services import studio_actions

        rows = self._board_deliveries(op, entry)
        moving = [r for r in rows if abs((r.scheduled_at.replace(tzinfo=r.scheduled_at.tzinfo or timezone.utc) - at)
                                         .total_seconds()) >= 60]
        if not rows or not moving:
            return False
        for row in moving:
            self.add(studio_actions.move_delivery(self.db, self.user, row.id, at))
        return True

    def _asks_account(self, op, accounts, entry) -> bool:
        """A calendar entry's op that named accounts (or a network) and kept none (several on the network, none
        picked: ``resolve_accounts``) asks which, as a board post's does — never the planner's guess."""
        if accounts or not (op.connection_ids or op_network(self.state, op) or op.every_account):
            return False
        self.add(_result(op.action, "needs_account", post_id=entry.get("post_id"),
                         params={**op_ask(self.state, op, None), "held": 1}))
        return True

    def op_move(self, op, where, entry):
        from app.services import studio_actions

        at = resolve_time(self.state, op, (where, entry))
        if at is None:
            self.add(_result("move", "needs_time", session_post_id=entry.get("id") if where == "board" else None,
                             post_id=entry.get("post_id") if where == "calendar" else None))
            return
        if where == "calendar":
            if entry.get("kind") == "scheduled":
                if self.off_accounts(op, entry):  # "move my Bluesky post" on an X-only one
                    return
                for row_id in self.entry_rows(op, entry):
                    self.add(studio_actions.move_delivery(self.db, self.user, row_id, at))
            else:
                self.add(studio_actions.move_draft(self.db, self.user, entry["post_id"], at))
            return
        rows = self._board_deliveries(op, entry)
        if not rows and self._not_queued("move", op, entry):
            return
        if not rows:  # a failed one moved to a time is retried then (studio_actions.move_delivery)
            rows = self._board_deliveries(op, entry, ("failed",))
        if not rows:
            draft = self.saved_draft(entry)
            if draft is None and not entry.get("saved_draft_id"):  # written in the chat, not saved yet
                _saved, draft = self.draft_for("move", entry)
                if draft is None:
                    return
            if draft is not None and draft.status == "draft":
                # A draft on the board: its date moves, an undated one gets it, as one from the calendar
                # list does; it stays a draft (was "isn't scheduled").
                self.add({**studio_actions.move_draft(self.db, self.user, draft.id, at).as_dict(),
                          "session_post_id": str(entry.get("id"))})
                return
            self.add(_result("move", "not_scheduled", session_post_id=entry.get("id")))
            return
        for row in rows:
            self.add(studio_actions.move_delivery(self.db, self.user, row.id, at))

    def _board_deliveries(self, op, entry, statuses=("pending", "reminded")) -> list:
        """A board post's deliveries in ``statuses`` (queued), only the named accounts' (or the named
        network's, :func:`delivery_accounts`) when the op names any."""
        post = self.saved_draft(entry)
        rows = _live_deliveries(self.db, self.user, post.id, statuses) if post is not None else []
        named = delivery_accounts(self.state, op)
        if named is None:
            return rows
        return [row for row in rows if str(row.social_connection_id) in named]

    def _not_queued(self, op_name, op, entry) -> bool:
        """A board post publishing right now: ``already_publishing``, never "isn't scheduled"."""
        rows = self._board_deliveries(op, entry, ("publishing",))
        if rows:
            self.add(_result(op_name, "already_publishing", session_post_id=str(entry.get("id")),
                             connection_ids=[str(r.social_connection_id) for r in rows]))
        return bool(rows)

    def op_cancel(self, op, where, entry):
        from app.services import studio_actions

        if where == "calendar":
            if entry.get("kind") != "scheduled":
                self.add(_result("cancel", "not_scheduled", post_id=entry.get("post_id")))
                return
            if self.off_accounts(op, entry):  # "cancel my Bluesky post" never cancels its X one
                return
            for row_id in self.entry_rows(op, entry):
                self.add(studio_actions.cancel_delivery(self.db, self.user, row_id))
            return
        rows = self._board_deliveries(op, entry)
        if not rows and self._not_queued("cancel", op, entry):
            return
        if not rows:
            self.add(_result("cancel", "not_scheduled", session_post_id=entry.get("id")))
            return
        for row in rows:
            self.add(studio_actions.cancel_delivery(self.db, self.user, row.id))


def run_plan(user_id: str, state: Any, plan: SchedulePlan) -> tuple[list[dict], dict[str, str]]:
    """Run ``plan``'s ops for the user (worker thread): ``(results, saved)`` — every op's ``ActionResult``
    dict (with the posts the board gains, ``take_board_posts``) and the board posts saved as drafts. Each
    result is mirrored as it lands (``in_progress``, a Stop's rescue), and a Stop ends it before its next op."""
    import uuid as uuid_mod

    from app.agents.tools.in_progress import set_acting, turn_stopped, turn_token
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.studio_actions import MAX_OPS

    db = SessionLocal()
    try:
        user = db.get(User, uuid_mod.UUID(str(user_id)))
        if user is None:
            return [_result("none", "no_user")], {}
        run = _Run(db, user, state)
        from app.agents.graph.pipeline.setup_undo import start_turn as start_setup_undo

        start_setup_undo(state)  # the turn's setup undo record starts empty
        run.untimed = not any(o.at_local or o.at_quote or o.at_placed for o in plan.operations if o.action == "schedule")
        set_acting(run.session_id, True)
        token = turn_token(run.session_id)
        run.mirror(accounts=dict(state.get(SCHEDULE_ACCOUNTS_KEY) or {}))
        operations = only_together(plan.operations)
        for n, op in enumerate(operations[:MAX_OPS]):
            if n and turn_stopped(token):  # Stop: the ops done stand (mirrored), the rest named not done
                rest = operations[n:MAX_OPS]
                run.add(_result("none", "stopped", params={"op": op.action if len({o.action for o in rest}) == 1
                                                             else "", "skipped": skipped_numbers(state, rest)}))
                break
            try:
                run.run(op)
            except Exception:  # noqa: BLE001 — one op's bug never loses the others' answers
                db.rollback()
                logger.exception("[GRAPH:schedule] op %s failed", op.action)
                run.add(_result(op.action, "failed"))
        if len(operations) > MAX_OPS:
            run.add(_result("none", "too_many_ops", params={
                "max": MAX_OPS, "op": operations[MAX_OPS].action,
                "skipped": skipped_numbers(state, operations[MAX_OPS:])}))
        return run.results, run.saved
    finally:
        set_acting(str(state.get("_session_id") or ""), False)
        db.close()


def skipped_numbers(state: Any, ops: Sequence[ScheduleOp]) -> list[int]:
    """The board numbers of the ops past :data:`studio_actions.MAX_OPS` (the reply names them), by position or by the
    post's id (the chat agent's ops, one per network: a post the cap cut between two of them is named too). None when
    one names a calendar post by its id: it has no number, so the reply says "the rest" instead of only some."""
    ids = [str(p.get("id")) for p in state.get("posts") or []]
    found = []
    for op in ops:
        if op.position is not None:
            found += [resolve_position(op.position, len(ids))] if op.list == "board" else []
        elif op.post_id and op.list != "board":
            return []
        elif op.post_id in ids:
            found.append(ids.index(op.post_id))
    return sorted({i + 1 for i in found if i is not None})


__all__ = [
    "DRAFTS_ONLY_OPS", "SCHEDULE_ACCOUNTS_KEY", "SCHEDULE_FOUND_KEY", "SCHEDULE_LIST_KEY", "TURN_ACTIONS_KEY",
    "chat_zone", "drafts_only", "resolve_target", "resolve_time", "run_plan", "skipped_numbers",
    "take_archive_entries", "take_board_posts", "view_range",
]
