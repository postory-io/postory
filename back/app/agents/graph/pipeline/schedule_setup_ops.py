"""The SCHEDULE ops that change a board post's setup as its card does.

A mixin of ``schedule_ops._Run`` (its authorization holds: posts only from the board, accounts only
the user's, ``nameable_accounts``). Both ops write through the card's own write path,
all or nothing (``services/sessions/card_change``), and record the turn's undo (``setup_undo``).

* ``set_accounts {accounts_mode: only|add|remove|none|all, connection_ids | network, accounts_quote}`` —
  the accounts the post goes to (which, ``accounts_plan``), its card's ticks: that post alone, whatever the chat's "Write for" is (each
  post owns its accounts). A network named where the user has several accounts
  is settled by the post's own accounts on it, else by ``pick_accounts`` (the chat's one there), else
  asked (``needs_account``, D7); the user's own pick (a handle, "both") stands. At most
  :data:`MAX_ACCOUNTS`. An account the post went out or is going out to is never ticked or unticked
  (``account_sent``, D8). Unticking a queued account: the whole change is dry-validated first, then that
  account's delivery is cancelled (``studio_actions.cancel_delivery``, commits on its own), then the card
  written; a write that still fails re-queues each cancelled account at once (its old time, or its next
  slot when that has passed) and the reply says so. An AI app's chat refuses a change that would cancel
  a delivery (``drafts_only``).
* ``use_shared_text {connection_ids | network}`` — the account's own text version goes (the card's "Use
  shared text again"); a version that went out stays (``version_sent``).

Its post is resolved as any schedule op's — the board, or the numbered calendar list (a day, a search's FOUND
line, a which-post ask) — and a calendar post not on the board is opened onto it first by the ``open`` op's own
path, then changed there, in the same turn (one writer for calendar posts).

A setup op on a post that is refused or asks holds that post: the plan's later ops on it are skipped
and named (``skipped_setup``, D4) — "only LinkedIn and queue it" never queues what was not saved.
The reply's lines come from the result codes (:func:`setup_line`, read first by
``schedule_finalize.result_line``).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from app.agents.graph.pipeline.accounts_plan import (
    MAX_ACCOUNTS, UNCHANGED, account_networks, accounts_plan, names_unknown)

logger = logging.getLogger(__name__)

SETUP_OPS = ("set_accounts", "use_shared_text")
#: A later op of the plan on a post whose setup op was refused.
SKIPPED = "skipped_setup"
#: A board post a setup op brought from the calendar (``SetupOps.setup_board``): the undo of that turn puts the
#: setup back and leaves the card on the board — never an archive offer for a post the user had before the turn
#: (``post_undo.change_delta``).
OPENED_FOR_SETUP = "opened_for_setup"

_OK_CODES = ("accounts_set", "accounts_unchanged", "shared_text_used", "already_shared", "chat_accounts_set",
             "chat_accounts_unchanged")
_REFUSALS = (
    "post_not_found", "staged_edit", "account_not_found", "version_sent", "account_sent", "publishing",
    "multipart_unsupported", "settings_invalid", "parts_invalid", "undeliverable", "save_refused",
    "save_failed", "too_many_accounts", "drafts_only", "accounts_unnamed", "not_on_post", "cancel_failed",
    "last_account", "card_changed",
)


def _ops():
    from app.agents.graph.pipeline import schedule_ops  # deferred: schedule_ops imports this module

    return schedule_ops


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    value = _aware(value)
    return value.isoformat() if value else None


class SetupOps:
    """``set_accounts`` and ``use_shared_text`` (module docstring)."""

    @property
    def held_posts(self) -> set[str]:
        """The board posts a refused setup op holds this turn (module docstring)."""
        if not hasattr(self, "_setup_held"):
            self._setup_held: set[str] = set()
        return self._setup_held

    def held_by_setup(self, op, where: str, entry: Mapping) -> bool:
        """A later op on a post a setup op left unchanged: skipped and named, never run on it. A calendar line
        is the board post it is (one a setup op opened this turn too)."""
        if where == "calendar":
            entry = self._board_of(entry, take=False) or {}
        if str(entry.get("id") or "") not in self.held_posts:
            return False
        self.add(_ops()._result(op.action, SKIPPED, session_post_id=str(entry.get("id")),
                                params={"op": op.action}))
        return True

    # -- which post: a calendar post is opened onto the board first -----------
    def _board_of(self, entry: Mapping, take: bool = True) -> Optional[dict]:
        """The board post a calendar line is: on the board, else opened earlier this turn (an ``open`` op of the
        plan, or a setup op's) — then (``take``) moved onto ``state["posts"]`` now (the card's write path reads it
        there) and off its ``open`` result, so the apply node does not put it on the board twice
        (``schedule_ops.take_board_posts``; the result was mirrored with it, a Stop's rescue still has it)."""
        ops = _ops()
        draft_id = str(entry.get("post_id") or "")
        if not draft_id:
            return None
        board = next((p for p in self.state.get("posts") or [] if isinstance(p, dict)
                      and str(p.get("saved_draft_id") or "") == draft_id), None)
        if board is not None:
            return board
        for result in self.results:
            carried = (result.get("params") or {}).get(ops.BOARD_POST_PARAM) or []
            found = next((p for p in carried if str(p.get("saved_draft_id") or "") == draft_id), None)
            if found is not None and not take:
                return found
            if found is not None:
                result["params"][ops.BOARD_POST_PARAM] = [p for p in carried if p is not found]
                if not result["params"][ops.BOARD_POST_PARAM]:
                    del result["params"][ops.BOARD_POST_PARAM]
                found[OPENED_FOR_SETUP] = True
                self.state["posts"] = [*(self.state.get("posts") or []), found]
                return found
        return None

    def setup_board(self, op, where: str, entry: Mapping) -> Optional[dict]:
        """A setup op's post as a board post: the board's own; a calendar line's board post (:meth:`_board_of`);
        else that calendar post opened onto the board by the ``open`` op's own path (``MoreOps.open_onto_board``:
        its ``opened`` result, the card), so the change applies there through the card's write path — one writer
        for calendar posts. None with the answer added: a post that went out or sits in the
        Archive (its honest line), one that can't be opened (``not_found``)."""
        if where == "board":
            return entry
        board = self._board_of(entry)
        if board is not None:
            return board
        kind = entry.get("kind")
        if kind in ("published", "archived"):
            # op "change": the line says it can't be changed (``schedule_refusals``), whichever setup op asked.
            self.add(_ops()._result("change", "went_out" if kind == "published" else "in_archive",
                                    post_id=entry.get("post_id"), connection_ids=list(entry.get("connection_ids") or []),
                                    at=entry.get("at"), params={"preview": entry.get("preview") or "", "op": op.action}))
            return None
        if self.open_onto_board(entry) is None:
            return None
        return self._board_of(entry)

    def _done(self, action: str, code: str, **extra) -> None:
        from app.services.studio_actions import ActionResult

        self.add(ActionResult(op=action, ok=True, code=code, **extra))

    def _refuse(self, op, entry: Mapping, code: str, **extra) -> None:
        self.held_posts.add(str(entry.get("id")))
        self.add(_ops()._result(op.action, code, session_post_id=str(entry.get("id")), **extra))

    def run_setup(self, op) -> None:
        """A setup op: its post (the board's; a calendar line's board post, the calendar post opened onto the
        board first when it is not there: :meth:`setup_board`), its accounts checked, then its handler. Called by
        ``_Run.run`` after the drafts-only gate."""
        ops = _ops()
        if op.action == "set_accounts" and op.accounts_mode == "none":  # no account: nothing named counts
            op = op.model_copy(update={"connection_ids": [], "accounts_quote": "", "network": "",
                                       "network_quote": "", "every_account": False})
        target = ops.resolve_target(self.state, op)
        if target is None:
            self.add(ops._result(op.action, "unknown_post", params={"list": op.list, "position": op.position}))
            return
        where, entry = target
        if self.held_by_setup(op, where, entry):
            return
        entry = self.setup_board(op, where, entry)  # a calendar post: opened onto the board first
        if entry is None:
            return
        if names_unknown(self.state, op):
            self._refuse(op, entry, "unknown_account", params={"list": op.list, "position": op.position})
            return
        logger.info("[GRAPH:schedule] setup %s mode=%s ids=%s network=%s quote=%r every=%s on post %s", op.action,
                    op.accounts_mode, op.connection_ids, op.network, op.accounts_quote, op.every_account,
                    entry.get("id"))
        getattr(self, f"_setup_{op.action}")(op, entry)

    # -- set_accounts -------------------------------------------------------
    def _setup_set_accounts(self, op, entry: dict) -> None:
        plan = accounts_plan(self.state, op, entry)
        current, target = plan.current, plan.target
        if plan.code == UNCHANGED:
            self._done(op.action, UNCHANGED, session_post_id=str(entry.get("id")), connection_ids=current,
                       params=plan.params)
            return
        if plan.code:
            self._refuse(op, entry, plan.code, params=plan.params)
            return
        added = [a for a in target if a not in current]
        if added and self._sent(entry, added):
            self._refuse(op, entry, "account_sent", connection_ids=self._sent(entry, added))
            return
        from app.schemas.session import UpdateSessionPostRequest

        request = UpdateSessionPostRequest(target_connection_ids=target)
        done = self._apply(op, entry, request, added + [c for c in current if c not in target])
        if done is None:
            return
        change, cancelled = done
        self._done(
            op.action, "accounts_set", session_post_id=str(entry.get("id")), connection_ids=target,
            params={"mode": op.accounts_mode or "add", "added": added,
                    "removed": [c for c in current if c not in target], "cancelled": cancelled, **plan.params})

    def _sent(self, entry: Mapping, accounts: list[str]) -> list[str]:
        """Those of ``accounts`` the card went out or is going out to (D8)."""
        from app.services.sessions.card_edit import card_sent_accounts
        from app.services.sessions.posts import card_draft

        sent = card_sent_accounts(self.db, self.user, dict(entry), card_draft(self.db, self.user, dict(entry)))
        return [a for a in accounts if sent.get(a) in ("published", "publishing")]

    # -- use_shared_text ----------------------------------------------------
    def _setup_use_shared_text(self, op, entry: dict) -> None:
        from app.agents.graph.pipeline.op_accounts import named_accounts, op_network
        from app.agents.tools.post_limits import card_account_ids
        from app.schemas.session import UpdateSessionPostRequest
        from app.services.post_variants import has_own_version

        current = card_account_ids(self.state, entry)
        settings = entry.get("per_connection_settings") or {}
        own = [c for c in current if has_own_version(settings.get(c))]
        network = op_network(self.state, op)
        named = named_accounts(self.state, op) if op.connection_ids or op.every_account or not network else None
        if named is None and network:
            net_of = account_networks(self.state)
            named = [c for c in current if net_of.get(c) == network] or \
                [cid for cid, net in net_of.items() if net == network]
        wanted = list(named) if named is not None else own  # none named: every own version
        not_on = [a for a in wanted if a not in current]
        if wanted and len(not_on) == len(wanted):
            self._refuse(op, entry, "not_on_post", connection_ids=not_on)
            return
        reverting = [a for a in wanted if a in own]
        if not reverting:
            self._done(op.action, "already_shared", session_post_id=str(entry.get("id")),
                       connection_ids=[a for a in wanted if a in current])
            return
        request = UpdateSessionPostRequest(connection_content_overrides={a: None for a in reverting},
                                           connection_parts_overrides={a: None for a in reverting})
        if self._apply(op, entry, request, reverting) is None:
            return
        self._done(op.action, "shared_text_used", session_post_id=str(entry.get("id")),
                   connection_ids=reverting, params={"not_on": not_on})

    # -- the write, all or nothing (card_change's contract) -------------------
    def _apply(self, op, entry: dict, request, scope: list[str]) -> Optional[tuple[Any, list[dict]]]:
        """(a) build, (b) dry-validate, (c) cancel the queued deliveries of the accounts taken off, (d)
        write; on success the board post, its History, the undo record and placement follow (e).
        ``(change, cancelled)``, or None when refused (its result added, the post held); a refusal names the
        accounts it is about (its own, else ``scope``: the accounts the op changes)."""
        from app.agents.graph.pipeline.setup_undo import record_setup_undo
        from app.services.sessions.card_change import (
            CardChangeResult, board_with, build_card_change, validate_card_change, write_card_change)

        db, user, state = self.db, self.user, self.state
        post_id = str(entry.get("id"))
        entry = self._with_turn_draft(entry)
        change = build_card_change(db, user, state, post_id, request)
        if isinstance(change, CardChangeResult):
            self._refuse(op, entry, change.code, params={"fields": change.fields},
                         connection_ids=list(change.fields.get("connection_ids") or scope))
            return None
        verdict = validate_card_change(db, user, state, change)
        if not verdict.ok:
            self._refuse(op, entry, verdict.code, params={"fields": verdict.fields},
                         connection_ids=list(verdict.fields.get("connection_ids") or scope))
            return None
        if change.queued_dropped and _ops().drafts_only(state):
            self._refuse(op, entry, "drafts_only", connection_ids=[q.connection_id for q in change.queued_dropped])
            return None
        cancelled, stuck, code = self._cancel(change)
        if stuck is not None:
            requeue = self._requeue(change, cancelled, entry)
            # The scheduler claimed it: publishing now; any other code (gone — cancelled in the Calendar
            # or sent —, a cancel request, a refusal): the post changed under the change.
            self._refuse(op, entry, "cancel_failed" if code == "publishing" else "card_changed",
                         connection_ids=[stuck], params=requeue)
            return None
        result = write_card_change(db, user, state, change)
        if not result.ok:
            requeue = self._requeue(change, cancelled, entry) if cancelled else {}
            self._refuse(op, entry, result.code, params={"fields": result.fields, **requeue},
                         connection_ids=list(result.fields.get("connection_ids") or scope))
            return None
        state["posts"] = board_with(state, result.post)
        if change.draft_id:  # the turn's own write: a later edit of the draft in it checks this
            from app.agents.graph.pipeline.edit_drafts import note_draft_version

            note_draft_version(state, change.draft_id, result.edit_version)
        if change.history:
            state["archived_posts"] = [*(state.get("archived_posts") or []), *change.history]
        record_setup_undo(state, post_id, change.before, cancelled)
        if cancelled:
            self._settle_placement(post_id, [c["connection_id"] for c in cancelled])
        return change, cancelled

    def _with_turn_draft(self, entry: dict) -> dict:
        """The board post with the draft an earlier op of this plan saved it as (``_Run.draft_for``'s
        ``saved``; the board gets ``saved_draft_id`` only at the turn's end, ``schedule._record_saved``) and
        that save's revision — the board post's ``updated_at`` then, as ``draft_for`` marks it; no op of the
        plan moves it in between but a setup write, which carries the id on. So "save it as a draft and use
        the shared text for X", or "schedule X and Threads … remove Threads", change that draft and its
        fresh deliveries, never the shadow alone."""
        from app.services.sessions.card_change import board_with

        post_id = str(entry.get("id"))
        saved = (getattr(self, "saved", None) or {}).get(post_id)
        board = next((p for p in self.state.get("posts") or [] if isinstance(p, dict)
                      and str(p.get("id")) == post_id), None)
        if not saved or board is None or str(board.get("saved_draft_id") or "") == saved:
            return entry
        board = {**board, "saved_draft_id": saved, "saved_revision": board.get("updated_at")}
        self.state["posts"] = board_with(self.state, board)
        return board

    def _cancel(self, change) -> tuple[list[dict], Optional[str], Optional[str]]:
        """Cancel each queued delivery of an account taken off (D8): ``(cancelled, None, None)``, or the
        account whose cancel did not go through (publishing now — left untouched, no cancel request
        stamped — or gone) with the ones cancelled before it and ``cancel_delivery``'s code. Its
        ``scheduled_at`` and ``mode`` are the locked row's (the validate-time snapshot's when the result
        carries none)."""
        from app.services import studio_actions

        cancelled: list[dict] = []
        for row in change.queued_dropped:
            done = studio_actions.cancel_delivery(self.db, self.user, row.scheduled_post_id,
                                                  refuse_publishing=True)
            if not (done.ok and done.code == "cancelled"):
                return cancelled, row.connection_id, done.code
            cancelled.append({"connection_id": row.connection_id, "scheduled_at": done.at or _iso(row.scheduled_at),
                              "mode": (done.params or {}).get("mode") or row.mode,
                              "scheduled_post_id": str(row.scheduled_post_id)})
            self.mirror(results=[{**done.as_dict(), "session_post_id": change.post_id}])
        return cancelled, None, None

    def _requeue(self, change, cancelled: list[dict], entry: Mapping) -> dict:
        """Each cancelled account queued again at once through the undo's own re-queue
        (``setup_restore.requeue``: its old time, or its next slot when that has passed, D4):
        ``{"requeued": [{"connection_id", "at", "slot"}], "not_requeued": [ids]}``."""
        from app.agents.graph.pipeline.setup_restore import rebind_receipts, requeue

        try:
            self.db.rollback()  # the failed write's transaction, before the re-queue reads the draft
            out = requeue(self.db, self.user, entry, cancelled)
            rebind_receipts(self.state, out["requeued"])  # the receipts that named the cancelled rows
        except Exception:  # noqa: BLE001 — a re-queue never loses the reply
            logger.exception("[GRAPH:schedule] re-queue of post %s failed", change.post_id)
            out = {"requeued": [], "not_requeued": [str(c.get("connection_id")) for c in cancelled]}
        return {"requeued": out["requeued"], "not_requeued": out["not_requeued"]}

    def _settle_placement(self, post_id: str, gone: list[str]) -> None:
        """The card's placement without the accounts whose delivery was cancelled (none left: a draft)."""
        from app.agents.graph.pipeline.schedule_board import PLACEMENT_KEY

        posts = []
        for post in self.state.get("posts") or []:
            placed = post.get(PLACEMENT_KEY) if isinstance(post, dict) else None
            if isinstance(placed, dict) and str(post.get("id")) == post_id:
                left = [c for c in placed.get("connection_ids") or [] if str(c) not in gone]
                post = {**post, PLACEMENT_KEY: {**placed, "connection_ids": left} if left else
                        {**placed, "state": "draft_saved", "at": None, "connection_ids": []}}
            posts.append(post)
        self.state["posts"] = posts


# -- the reply's lines (English only for now) --------------------------------------
_VERBS = {"schedule_next_slot": "queue", "schedule": "schedule", "publish_now": "offer to publish",
          "save_draft": "save", "move": "move", "cancel": "cancel", "set_accounts": "change the accounts of",
          "use_shared_text": "change the text of", "duplicate": "copy", "retry": "retry"}


def _requeue_tail(state: Any, params: Mapping) -> str:
    from app.agents.graph.schedule_finalize import _nets, _when

    tail = ""
    for row in params.get("requeued") or []:
        tail += (f" Its delivery on {_nets(state, [row.get('connection_id')]) or 'that account'} was cancelled "
                 f"for a moment and is queued again for {_when(state, row.get('at'), False)}.")
    missed = params.get("not_requeued") or []
    if missed:
        tail += (f" Its delivery on {_nets(state, missed) or 'that account'} was cancelled and I couldn't queue it "
                 "again — queue it from its card.")
    return tail


def kept_own(state: Any, r: Mapping) -> list[str]:
    """The accounts of a ``shared_text_used`` result's post that still go out with their own text, as the board
    stands at the reply: the reply never says the post now reads the same everywhere when one still differs
    (S2b qa: "will now match the other accounts" beside an account that kept its own text)."""
    from app.agents.tools.post_limits import card_account_ids
    from app.services.post_variants import has_own_version

    post = next((p for p in state.get("posts") or [] if isinstance(p, dict)
                 and str(p.get("id")) == str(r.get("session_post_id"))), None)
    if post is None:
        return []
    done = {str(c) for c in r.get("connection_ids") or []}
    settings = post.get("per_connection_settings") or {}
    return [c for c in card_account_ids(state, post) if c not in done and has_own_version(settings.get(c))]


def setup_line(state: Any, r: dict, uk: bool) -> Optional[str]:
    """The reply's line for a setup op's result, or a later op it skipped; None for any other. A refusal
    after a cancel says what became of the cancelled delivery (re-queued, or not)."""
    line = _setup_text(state, r)
    if line is not None and not r.get("ok"):
        line += _requeue_tail(state, r.get("params") or {})
    return line


def _setup_text(state: Any, r: dict) -> Optional[str]:
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.graph.schedule_finalize import _nets, _when

    code, params, n = r.get("code"), r.get("params") or {}, r.get("board_n")
    post = f"Post {n}" if n else "That post"
    lower = f"post {n}" if n else "that post"
    if code == SKIPPED:
        return f"I didn't {_VERBS.get(params.get('op'), 'do the rest for')} {lower}: the change to it above didn't go through."
    if r.get("op") not in SETUP_OPS or code not in (*_OK_CODES, *_REFUSALS):
        return None
    ids = r.get("connection_ids") or []
    nets = _nets(state, ids) or "that account"

    def who(cid: Any) -> str:
        return _label(state, cid) or _nets(state, [cid]) or "an account"

    fields = params.get("fields") or {}
    if code == "accounts_set":
        when = {c.get("connection_id"): c.get("scheduled_at") for c in params.get("cancelled") or []}
        lines = [f"- Added {who(a)}." for a in params.get("added") or []]
        for a in params.get("removed") or []:
            gone = f" — its queued delivery for {_when(state, when[a], False)} is cancelled" if a in when else ""
            lines.append(f"- Took {who(a)} off{gone}.")
        lines += [f"- {who(a)} wasn't on it." for a in params.get("absent") or []]
        lines += [f"- {who(a)} was already on it." for a in params.get("present") or []]
        head = (f"{post} now goes to {_nets(state, ids)}." if ids else
                f"{post} now goes to no account — tick one on its card or tell me where it goes.")
        return head + ("\n" + "\n".join(lines) if lines else "")
    if code in ("chat_accounts_set", "chat_accounts_unchanged"):
        lines = [f"- Added {who(a)}." for a in params.get("added") or []]
        lines += [f"- Took {who(a)} off." for a in params.get("removed") or []]
        lines += [f"- {who(a)} wasn't one of them." for a in params.get("absent") or []]
        lines += [f"- {who(a)} was already one of them." for a in params.get("present") or []]
        head = (f"New posts in this chat now go to {_nets(state, ids)}; the posts already here keep their accounts."
                if code == "chat_accounts_set" else f"New posts in this chat already go to {_nets(state, ids)}.")
        return head + ("\n" + "\n".join(lines) if lines else "")
    if code == "last_account":
        return f"A chat needs at least one account, so it stays on {nets}."
    if code == "accounts_unchanged":
        extra = "".join(f" {who(a)} wasn't on it." for a in params.get("absent") or [])
        return (f"{post} already goes to {_nets(state, ids)} — nothing to change.{extra}" if ids
                else f"{post} already goes to no account — nothing to change.")
    if code == "shared_text_used":
        lines = [f"- {who(a)} uses the shared text again." for a in ids]
        lines += [f"- {who(a)} still has its own text." for a in kept_own(state, r)]
        lines += [f"- {who(a)} isn't on it." for a in params.get("not_on") or []]
        return f"{post}:\n" + "\n".join(lines)
    if code == "already_shared":
        return (f"{post} already uses the shared text on {nets} — nothing to put back." if ids
                else f"{post} has no account with its own text — every account uses the shared text.")
    if code == "not_on_post":
        return f"{post} doesn't go to {nets}, so there's no text of its own to put back."
    if code == "account_sent":
        return (f"{post} already went out or is going out on {nets} — that can't be taken back here, "
                "so I left its accounts as they were.")
    if code == "version_sent":
        return f"{post}'s text already went out on {nets} — it keeps the text it went out with."
    if code == "multipart_unsupported":
        from app.agents.shared.networks import network_name

        network = network_name(fields.get("network")) if fields.get("network") else "that network"
        return (f"{post} is a thread, and {network} doesn't take threads, so I left its accounts as they were. "
                "Make it one post first, or keep an account that takes threads.")
    if code == "publishing":
        return f"{post} is publishing right now, so I left it as it was — ask me again in a minute."
    if code == "card_changed":
        return f"{post} changed in the Calendar just now, so I left it as it was — ask me again."
    if code == "cancel_failed":
        return (f"{post} is publishing on {nets} right now, so I left its accounts as they were — "
                "ask me again in a minute.")
    if code == "drafts_only":
        return (f"An AI app started this chat, so I can't cancel {lower}'s queued delivery on {nets} here — "
                "cancel it from the calendar first, then ask me again.")
    if code == "too_many_accounts":
        what = "A chat writes for" if params.get("chat") else "A post can go to"
        return (f"{what} at most {params.get('max', MAX_ACCOUNTS)} accounts — that would be "
                f"{params.get('count')}. Name fewer.")
    if code == "accounts_unnamed":
        return f'Which accounts should {lower} go to? Name them, e.g. "only X and Threads".'
    if code == "staged_edit":
        return f"{post} has a text change still being saved — ask me again in a moment."
    if code == "settings_invalid":
        return (f"A network setting on {lower} isn't valid there, so I left it as it was — check its settings "
                "strip on the card.")
    if code == "undeliverable":
        return (f"{post}'s queued delivery couldn't take that change, so I left it as it was."
               )
    if code == "account_not_found":
        return "That account isn't one you have connected — connect it on the Channels page."
    if code == "post_not_found":
        return "I couldn't find that post on the board — tell me its number."
    return f"I couldn't save that change to {lower}, so nothing changed — try again."


__all__ = ["MAX_ACCOUNTS", "OPENED_FOR_SETUP", "SETUP_OPS", "SKIPPED", "SetupOps", "setup_line"]
