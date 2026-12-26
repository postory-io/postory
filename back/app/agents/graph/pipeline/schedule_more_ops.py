"""The SCHEDULE branch's ops that schedule, offer, re-arm, copy or show (split out of
``schedule_ops.py``, its 500-line cap): a schedule's time or next slot, Publish now's offer, retry a failed post,
duplicate a post, open a calendar post on the board, the calendar
and slot views, and the archive's ops: a delete's offer, restore, the
delete-forever answer, and what a post that went out or sits in the archive cannot take. A mixin of ``schedule_ops._Run``: the same authorization holds
(``schedule_ops`` module docstring); its helpers are imported inside each method —
that module imports this one."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.graph.pipeline.op_accounts import (
    delivery_accounts, named_accounts, op_ask, op_network, resolve_accounts,
)
from app.agents.shared.turn_quotes import within_quote


#: A planner-list line that is a card of this chat's archive (:func:`chat_archive_items`), its ``post_id``
#: the card's id.
CHAT_ARCHIVED = "chat_archived"
#: Most of this chat's archived cards the planner's list carries, newest first.
CHAT_ARCHIVE_LISTED = 10


def chat_archive_items(db, user, state: Any) -> list[dict]:
    """This chat's archived board cards no post of the user's Archive stands for: a card
    never saved, or removed by its own button with no publish queued, is in the chat's archive alone — its
    draft, if saved, is still a draft — so the calendar search never finds it as archived. Each as a planner-list line
    (``kind="archived"``, :data:`CHAT_ARCHIVED`); a card whose saved draft or cancelled-delivery post is
    archived is that post's line already (``op_restore``'s ``_chat_archive_card``), an edit's history
    snapshot (``original_post_id``) is no post."""
    from uuid import UUID

    from app.agents.graph.pipeline.archive_offer import board_entry
    from app.models.post import Post

    def linked(card: dict) -> list[str]:
        return [str(i) for i in [card.get("saved_draft_id"), *(card.get("cancelled_delivery_post_ids") or [])] if i]

    cards = [a for a in state.get("archived_posts") or [] if isinstance(a, dict) and a.get("id")
             and not a.get("original_post_id")]
    ids = []
    for card in cards:
        for value in linked(card):
            try:
                ids.append(UUID(value))
            except ValueError:
                pass
    archived = {str(i) for (i,) in db.query(Post.id).filter(
        Post.user_id == user.id, Post.id.in_(ids), Post.status == "archived").all()} if ids else set()
    cards = [c for c in cards if not set(linked(c)) & archived]
    cards.sort(key=lambda c: str(c.get("archived_at") or ""), reverse=True)
    out = []
    for card in cards[:CHAT_ARCHIVE_LISTED]:
        entry = board_entry(state, card)
        line = {"post_id": str(card["id"]), "kind": "archived", CHAT_ARCHIVED: True, "at": None,
                "preview": entry["preview"], "connection_ids": entry["connection_ids"]}
        if isinstance(card.get("restore_index"), int) and card["restore_index"] >= 0:
            # The board number the user knew it by ("restore post 2"): its 0-based board
            # place at archive time (``post_restore_order.remember_restore_position``).
            line["was_board_n"] = card["restore_index"] + 1
        out.append(line)
    return out


def names_accounts(state: Any, op) -> bool:
    """Whether the op names accounts: ids, a network (its words the user's), or every account."""
    from app.agents.graph.pipeline.op_accounts import op_network

    return bool(op.connection_ids or op_network(state, op) or op.every_account)


def _aware(value) -> Optional[datetime]:
    """An ISO string or a datetime as an aware UTC datetime; None when unreadable."""
    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _time_given(op) -> bool:
    """Whether the op carries a time at all, usable or not (``schedule_ops.resolve_time``) — the words naming which
    post are none."""
    named_post = op.pick_quote and within_quote(op.at_quote, op.pick_quote)
    return bool(op.at_local or op.at_quote or op.hour_quote) and not named_post


def _ops():
    from app.agents.graph.pipeline import schedule_ops  # deferred: schedule_ops imports this module

    return schedule_ops


class MoreOps:
    def placed_time(self, op, where, entry) -> Optional[datetime]:
        """A dated draft's own time for ``at_placed`` ("schedule them where you placed them"): the
        draft the placement dated on a slot; None when it has none, or it has passed."""
        if not op.at_placed:
            return None
        if where == "calendar":
            at = datetime.fromisoformat(entry["at"]) if entry.get("kind") == "draft" and entry.get("at") else None
        else:
            draft = self.saved_draft(entry)
            dated = draft is not None and draft.status == "draft" and draft.event_date not in (None, draft.created_at)
            at = draft.event_date if dated else None
        at = at.replace(tzinfo=timezone.utc) if at is not None and at.tzinfo is None else at
        return at if at is not None and at > datetime.now(timezone.utc) else None

    def op_schedule(self, op, where, entry):
        """The user's time (``resolve_time``) or, "where you placed them", the draft's own; else the next free
        slot when the planner marked it so or no schedule op of the turn names a time at all ("at my best
        time" read as a bare schedule asked "Which time?") — a dated draft's own time first then;
        else ``needs_time`` (one post of several given none: asked)."""
        ops = _ops()
        untimed = getattr(self, "untimed", False)
        at = ops.resolve_time(self.state, op, (where, entry)) or self.placed_time(
            op.model_copy(update={"at_placed": True}) if untimed else op, where, entry)
        if at is None and (op.at_placed or untimed):
            self.op_schedule_next_slot(op, where, entry)
            return
        if at is None:
            self.add(ops._result("schedule", "needs_time", session_post_id=entry.get("id") if where == "board" else None,
                                 post_id=entry.get("post_id") if where == "calendar" else None))
            return
        self._schedule(op, where, entry, at)

    def op_schedule_next_slot(self, op, where, entry):
        from app.agents.graph.pipeline.schedule_queue import queue_end, queue_start
        from app.services.publish.queue import NEXT_SLOT

        ok, after = queue_start(self.state, op)
        if not ok:  # a first day named but not usable: asked, never dropped
            self.add(_ops()._result(op.action, "needs_from_date"))
            return
        self._schedule(op, where, entry, NEXT_SLOT, after, queue_end(self.state, op, after))

    def accounts_on(self, post_id, accounts) -> set[str]:
        """Which of ``accounts`` the post is on already: a delivery queued or going out, a direct publish
        out, or one that went out (``claims``) — an added account is never sent the post twice."""
        from app.services.publish.claims import delivered_accounts, publishing_accounts

        rows = _ops()._live_deliveries(self.db, self.user, post_id, ("pending", "reminded", "publishing"))
        return ({str(r.social_connection_id) for r in rows} | set(delivered_accounts(self.db, [post_id], accounts))
                | set(publishing_accounts(self.db, [post_id], accounts)))

    def add_accounts(self, op, entry, at, after=None, before=None) -> bool:
        """"Add it to my Threads and Bluesky too" on a scheduled CALENDAR post: the accounts
        the op names that the post is not on yet are scheduled — at the time the user named (its own
        deliveries moved there too, as a move does), else at the post's own time (an explicit queue: the
        next free slot). False when the op names no account the post is not on: the caller's answer stands
        (``already_scheduled``, or the move)."""
        from app.agents.graph.pipeline.schedule_queue import schedule_post
        from app.services import studio_actions
        from app.services.studio_actions import _owned_post

        if not names_accounts(self.state, op):
            return False
        accounts = resolve_accounts(self.state, op, item=entry)
        if self._asks_account(op, accounts, entry):
            return True
        post = _owned_post(self.db, self.user, entry.get("post_id"))
        new = [cid for cid in accounts if cid not in self.accounts_on(post.id, accounts)] if post is not None else []
        if not new:
            return False
        if isinstance(at, datetime):
            for row_id in self.entry_rows(op, entry, widen=True):
                self.add(studio_actions.move_delivery(self.db, self.user, row_id, at))
        elif op.action != "schedule_next_slot" and (own := _aware(entry.get("at"))) is not None:
            at, after, before = own, None, None
        for result in schedule_post(self.db, self.user, post, new, at, after=after, before=before):
            self.add(result)
        return True

    def board_added(self, op, entry, accounts: list, at, retimed: bool) -> Optional[tuple[list, Any]]:
        """A queued board post the op adds accounts to ("schedule it on Bluesky too"): ``(the accounts
        it is not queued on, the time)`` — the time named, else its own queued time; None when nothing is
        left to schedule (a re-time moved every account named, ``_retime``). Else ``(accounts, at)``."""
        from app.services.publish.queue import NEXT_SLOT

        if not retimed and not (op.action == "schedule" and at == NEXT_SLOT):
            return accounts, at
        named = names_accounts(self.state, op)
        if retimed and not named:
            return None
        post = self.saved_draft(entry)
        rows = _ops()._live_deliveries(self.db, self.user, post.id) if post is not None else []
        queued = {str(r.social_connection_id): _aware(r.scheduled_at) for r in rows}
        new = [cid for cid in accounts if cid not in queued]
        if retimed:
            return (new, at) if new else None
        if not (named and new and queued):
            return accounts, at
        return new, min(queued.values())

    def entry_rows(self, op, entry, widen: bool = False) -> list[str]:
        """A calendar item's deliveries (``studio_plan.by_post``: one post at one time on X and
        Bluesky), the named accounts' when the op names any of them — a move moves the whole post.
        None on the named accounts: none — "cancel my Bluesky post" on an X-only post cancelled the X
        one (:meth:`off_accounts` says so) — but with ``widen``, every one: a post adding
        accounts at a new time moves its own deliveries there."""
        rows = entry.get("deliveries") or [{"scheduled_post_id": entry.get("scheduled_post_id"),
                                            "connection_id": entry.get("connection_id")}]
        named = delivery_accounts(self.state, op)
        picked = [r for r in rows if named is None or str(r.get("connection_id")) in named]
        return [str(r["scheduled_post_id"]) for r in (picked or (rows if widen else [])) if r.get("scheduled_post_id")]

    def off_accounts(self, op, entry) -> bool:
        """An op on a calendar post that names accounts the post has no delivery on: its refusal added
        (``not_on_account`` with the accounts named and the post's own, ``unknown_account`` when one
        named is not the user's) — never every delivery acted on. Else False."""
        named = delivery_accounts(self.state, op)
        if named is None or self.entry_rows(op, entry):
            return False
        if not named:
            self.add(_ops()._result(op.action, "unknown_account", post_id=entry.get("post_id")))
            return True
        rows = entry.get("deliveries") or [{"connection_id": entry.get("connection_id")}]
        own = list(dict.fromkeys(str(r.get("connection_id")) for r in rows if r.get("connection_id")))
        self.add(_ops()._result(op.action, "not_on_account", post_id=entry.get("post_id"), connection_ids=named,
                                at=entry.get("at"), params={"on": own}))
        return True

    def op_publish_now(self, op, where, entry, accounts: Optional[list[str]] = None):
        """Publishes at once, no confirmation (``studio_publish.publish``): the user's words asked,
        or the card's Publish now was confirmed in its dialog. ``accounts``: exactly these (a retry's failed ones),
        never the post's own."""
        from app.services import studio_publish
        from app.services.studio_actions import _owned_post

        if where == "calendar":
            post = _owned_post(self.db, self.user, entry.get("post_id"))
            if post is None:
                self.add(_ops()._result("publish_now", "not_found", post_id=entry.get("post_id")))
                return
            session_post_id = None
            if accounts is None:
                accounts = resolve_accounts(self.state, op, item=entry)
                if self._asks_account(op, accounts, entry):
                    return
        else:
            if accounts is None:
                accounts = self._queued_accounts(op, entry) or resolve_accounts(self.state, op, session_post=entry)
            session_post_id = str(entry.get("id"))
            if not accounts:
                self.add(_ops()._result("publish_now", "needs_account", session_post_id=session_post_id,
                                 params={**op_ask(self.state, op, entry), "held": 1}))
                return
            if self.already_out("publish_now", entry, accounts):
                return
            _saved, post = self.draft_for("publish_now", entry, accounts)
            if post is None:
                return
        for result in studio_publish.publish(self.db, self.user, post, accounts, session_post_id=session_post_id):
            self.add(result)

    def _queued_accounts(self, op, entry) -> list[str]:
        """A board post on no account of its own that is queued: the accounts its queued deliveries are on —
        the best guess over "which X account?". None when the post has an account or
        the op names accounts ("on @b", "on both accounts")."""
        if entry.get("social_connection_id") or op.connection_ids or op.every_account:
            return []
        from app.agents.graph.pipeline.op_accounts import _on_network

        queued = list(dict.fromkeys(str(r.social_connection_id) for r in self._board_deliveries(op, entry)))
        return _on_network(self.state, op, queued) if queued else []

    def failed_accounts(self, post_ids) -> dict[str, Optional[str]]:
        """``{account: its failed scheduled delivery, or None when only a direct publish failed there}`` of
        ``post_ids``: the failures nothing replaced (``delivery_supersede``; the card's other copy published there
        replaces it too), each account once. One queued or going out again is no failure; one a direct publish is on
        its way to counts only when every failed one is (its retry then says so)."""
        from app.models.publish_task import PublishTask
        from app.models.scheduled_post import ScheduledPost
        from app.services.delivery_supersede import live_failure_clause, live_task_failure_clause
        from app.services.publish.claims import _uuids, delivered_accounts, publishing_accounts

        ids = _uuids(post_ids)
        if not ids:
            return {}
        found = [(str(cid), post_id, None) for cid, post_id in self.db.query(
            PublishTask.social_connection_id, PublishTask.post_id).filter(
                PublishTask.user_id == self.user.id, PublishTask.post_id.in_(ids), live_task_failure_clause())]
        found += [(str(cid), post_id, str(row_id)) for cid, post_id, row_id in self.db.query(
            ScheduledPost.social_connection_id, ScheduledPost.post_id, ScheduledPost.id).filter(
                ScheduledPost.user_id == self.user.id, ScheduledPost.post_id.in_(ids),
                ScheduledPost.social_connection_id.isnot(None), live_failure_clause(),
            ).order_by(ScheduledPost.scheduled_at.asc())]
        failed: dict[str, Optional[str]] = {
            cid: row_id for cid, post_id, row_id in found
            if delivered_accounts(self.db, [i for i in ids if i != post_id], [cid]).get(cid) != "published"}
        for post_id in ids if failed else ():
            for row in _ops()._live_deliveries(self.db, self.user, post_id, ("pending", "reminded", "publishing")):
                failed.pop(str(row.social_connection_id), None)
        sending = publishing_accounts(self.db, ids, failed)
        return {cid: row_id for cid, row_id in failed.items() if cid not in sending} or failed

    def _post_ids(self, where, entry) -> list:
        """The DB posts ``entry``'s deliveries hang on: a board card's shadow and saved draft."""
        if where == "calendar":
            return [entry.get("post_id")]
        return [entry.get("db_post_id"), self.saved.get(str(entry.get("id"))) or entry.get("saved_draft_id")]

    def _failed_on(self, op, where, entry) -> dict[str, Optional[str]]:
        """:meth:`failed_accounts` of ``entry`` the op is about: the accounts or network it names, and a failed
        calendar line picked by its number only its own."""
        failed = self.failed_accounts(self._post_ids(where, entry))
        if where == "calendar" and op.position is not None and entry.get("status") == "failed":
            own = {str(r.get("connection_id")) for r in entry.get("deliveries") or [entry]}
            failed = {cid: row_id for cid, row_id in failed.items() if cid in own}
        named = delivery_accounts(self.state, op)
        return failed if named is None else {cid: row_id for cid, row_id in failed.items() if cid in named}

    def _retryable(self, op, where, entry) -> dict[str, Optional[str]]:
        """:meth:`_failed_on` a retry takes: with no account named, only those the post is still for — a failure
        stays on an account the user took off it since. A failed line picked by its number is its own account."""
        from app.agents.tools.post_limits import card_account_ids
        from app.services.studio_actions import _accounts, _owned_post

        failed = self._failed_on(op, where, entry)
        by_number = where == "calendar" and op.position is not None and entry.get("status") == "failed"
        if not failed or by_number or delivery_accounts(self.state, op) is not None:
            return failed
        if where == "board":
            on = card_account_ids(self.state, entry)
        else:
            if (post := _owned_post(self.db, self.user, entry.get("post_id"))) is None:
                return failed  # gone: the retry's own refusal says so
            on = _accounts(post)
        return {cid: row_id for cid, row_id in failed.items() if cid in on}

    def op_retry(self, op, where, entry):
        """A FAILED post published again on the accounts it failed on, its queued and published ones untouched: at
        the time the user names (a failed scheduled delivery re-armed, ``studio_actions.retry_delivery``; an account
        only a direct publish failed on scheduled), else published now. A time given but not usable is asked."""
        from app.services import studio_actions

        base = {"session_post_id": str(entry.get("id"))} if where == "board" else {"post_id": entry.get("post_id")}
        failed = self._retryable(op, where, entry)
        if not failed and (off := self._failed_on(op, where, entry)):
            self.add(_ops()._result("retry", "failed_off_post", connection_ids=list(off), **base))
            return
        if not failed:
            # Never re-armed or published on an account not named.
            if not (where == "calendar" and entry.get("status") == "failed" and self.off_accounts(op, entry)):
                self.add(_ops()._result("retry", "not_failed", **base))
            return
        at = _ops().resolve_time(self.state, op, (where, entry))
        if at is None and _time_given(op):
            self.add(_ops()._result("retry", "needs_time", **base))
            return
        if at is None:  # "retry post 2": again, now
            self.op_publish_now(op, where, entry, accounts=list(failed))
            return
        for row_id in filter(None, failed.values()):
            self.add({**studio_actions.retry_delivery(self.db, self.user, row_id, at).as_dict(), **base})
        if direct := [cid for cid, row_id in failed.items() if row_id is None]:
            self._schedule_failed(where, entry, direct, at)

    def _schedule_failed(self, where, entry, accounts: list[str], at: datetime) -> None:
        """``entry`` scheduled at ``at`` on ``accounts``, where only a direct publish failed: no row to re-arm, and
        its queued deliveries keep their times (``_schedule`` would move them)."""
        from app.agents.graph.pipeline.schedule_queue import schedule_post
        from app.services.publish.claims import refusal_for_copy
        from app.services.studio_actions import _owned_post

        if where == "board":
            if self.already_out("retry", entry, accounts):
                return
            _saved, post = self.draft_for("retry", entry, accounts)
            if post is None:
                return
        else:
            post = _owned_post(self.db, self.user, entry.get("post_id"))
            refusal = refusal_for_copy(self.db, [entry.get("post_id")], accounts) if post is not None else ("not_found", [])
            if refusal:
                self.add(_ops()._result("retry", refusal[0], post_id=entry.get("post_id"), connection_ids=refusal[1]))
                return
        for result in schedule_post(self.db, self.user, post, accounts, at,
                                    session_post_id=str(entry.get("id")) if where == "board" else None):
            self.add(result)

    def op_duplicate(self, op, where, entry):
        """A copy of the post as a new board post (the calendar's Duplicate:
        ``studio_actions.duplicate``), scheduled when the user named a time."""
        import uuid as uuid_mod

        from app.services import studio_actions

        source_id = entry.get("post_id") if where == "calendar" else entry.get("saved_draft_id")
        named = named_accounts(self.state, op)  # "for LinkedIn": the copy goes on that account (tester1)
        if named is None and op_network(self.state, op):  # a network, no ids (chat v2's networks)
            named = self._on_named_network(op)
            if not named:  # several there in scope, or none connected: which one — never the source's account
                self.add(_ops()._result("duplicate", "needs_account", session_post_id=entry.get("id") if where ==
                                        "board" else None, post_id=entry.get("post_id") if where == "calendar"
                                        else None, params={**op_ask(self.state, op, None), "held": 1}))
                return
        if source_id:
            result, copy = studio_actions.duplicate(self.db, self.user, source_id)
            if copy is None:
                self.add(result)
                return
            if named:
                from app.services.studio_post_ops import retarget

                source = str(copy.social_connection_id or "")
                copy = retarget(self.db, self.user, copy, named)
                result.connection_ids = named  # its text fits that network in finalize (copy_versions)
                result.params.update(retargeted=True, source_account=source)
            board = self.add_board_post(studio_actions.board_post(copy))
        else:
            # Never saved: a copy of the card itself (its photos copied to the copy's own shadow).
            now = datetime.now(timezone.utc).isoformat()
            board = {k: v for k, v in entry.items()
                     if k not in ("id", "saved_draft_id", "saved_revision", "placement", "db_post_id")}
            board.update(id=str(uuid_mod.uuid4()), created_at=now, updated_at=now)
            if named:  # the accounts named for the copy are its own; else the card's, marker too
                settings = {k: v for k, v in (board.get("per_connection_settings") or {}).items() if k in named}
                board.update(social_connection_id=named[0], accounts_set=True, per_connection_settings={
                    **settings, **{c: {**(settings.get(c) or {}), "target": True} for c in named[1:]}})
                board.pop("accounts_cleared", None)
            else:  # the card's accounts, as its own: a later "Write for" never moves the copy
                from app.services.sessions.account_set import stamp

                board = stamp(self.state, board)
            if entry.get("db_post_id"):
                refused, shadow = studio_actions.duplicate(self.db, self.user, entry["db_post_id"], shadow=True)
                if shadow is None and refused.code != "not_found":
                    # Its photos found no room (media_library_full) or no copy: no card without them, the
                    # refusal said. A shadow gone (not_found) has no photos to lose.
                    refused.post_id, refused.session_post_id = None, str(entry.get("id"))
                    self.add(refused)
                    return
                if shadow is not None:
                    board["db_post_id"] = str(shadow.id)
            self.add_board_post(board)
            result = studio_actions.ActionResult(op="duplicate", ok=True, code="duplicated",
                                                 **({"connection_ids": named, "params": {"retargeted": True, "source_account": str(
                                                     entry.get("social_connection_id") or self.state.get("social_connection_id") or "")}}
                                                    if named else {}))
        self.add({**result.as_dict(), "session_post_id": board["id"],
                  "params": {**result.params, "source_board_n": self._board_n(where, entry)}})
        at = _ops().resolve_time(self.state, op, (where, entry))  # the source's own time kept too
        if at is not None:
            self._schedule(op, "board", board, at)

    def _on_named_network(self, op) -> list[str]:
        """The user's account on the network ``op`` names (:func:`op_accounts.op_network`), as
        :func:`op_accounts.pick_accounts` takes it: their one there, else the chat's; ``[]`` when it must ask."""
        from app.agents.graph.pipeline.op_accounts import pick_accounts
        from app.agents.shared.connected_accounts import connected_accounts
        from app.agents.shared.networks import canonical_platform

        network = op_network(self.state, op)
        on = [str(a.get("id")) for a in connected_accounts(self.state) if canonical_platform(a.get("platform")) == network]
        picked, ask = pick_accounts(self.state, on, "") if on else ([], {})
        return [] if ask else picked

    def _board_n(self, where, entry) -> Optional[int]:
        from app.agents.graph.pipeline.schedule_targets import board_refs

        if where == "board":
            ids = [str(p.get("id")) for p in self.state.get("posts") or []]
            return ids.index(str(entry.get("id"))) + 1 if str(entry.get("id")) in ids else None
        return board_refs(self.state).get(str(entry.get("post_id")))

    def stop_rest(self, op, where, entry) -> bool:
        """A cancel of a post going out now, or one already out: what of it still waits (a thread's next parts, an
        upload, a comment added to it) never goes out (``publish/stop_waiting``). True: that was
        the whole cancel; False: nothing waits, or it has queued deliveries for ``op_cancel`` to cancel too."""
        from app.services.publish import stop_waiting
        from app.services.sessions.card_issues import _delivery_post_ids

        ids = _delivery_post_ids(entry) if where == "board" else [entry["post_id"]] if entry.get("post_id") else []
        body = stop_waiting.stop(self.db, self.user, ids, connection_ids=delivery_accounts(self.state, op))
        if not body["stopped"] and not body["sending"]:
            return False
        ids_of = {"session_post_id": str(entry.get("id"))} if where == "board" else {"post_id": entry.get("post_id")}
        faces = body["stopped"] + body["sending"]
        self.add({**_ops()._result("cancel", "rest_stopped", params=body, **ids_of,
                                   connection_ids=[f["connection_id"] for f in faces if f["connection_id"]]),
                  "ok": bool(body["stopped"])})
        named = delivery_accounts(self.state, op)
        return not any(named is None or str(row.social_connection_id) in named
                       for post_id in ids for row in _ops()._live_deliveries(self.db, self.user, post_id))

    def not_for(self, op, entry) -> bool:
        """A found post that went out or sits in the archive, asked what it cannot take: its honest
        answer — when and where it went out (a copy is possible), or restore it first. One that went out to some
        accounts and failed on others is retried there."""
        kind = entry.get("kind")
        base = {"post_id": entry.get("post_id"), "connection_ids": list(entry.get("connection_ids") or []),
                "at": entry.get("at"), "params": {"preview": entry.get("preview") or ""}}
        if kind == "published" and op.action in _ops()._NOT_FOR_PUBLISHED and not (
                op.action == "retry" and self._retryable(op, "calendar", entry)):
            self.add(_ops()._result(op.action, "went_out", **base))
            return True
        if kind == "archived" and op.action in _ops()._NOT_FOR_ARCHIVED:
            self.add(_ops()._result(op.action, "in_archive", **base))
            return True
        return False

    def op_delete(self, op, where, entry):
        """Never archives: the post joins this reply's archive offer (``archive_offer``), and only
        its click archives. A post that went out stays out; one archived already says so."""
        from app.agents.graph.pipeline.archive_offer import board_entry, calendar_entry

        if where == "calendar":
            if entry.get("kind") == "published":
                self.add(_ops()._result("delete", "published_stays", post_id=entry.get("post_id"),
                                 connection_ids=list(entry.get("connection_ids") or []), at=entry.get("at")))
                return
            if entry.get("kind") == "archived":
                self.add(_ops()._result("delete", "already_archived", post_id=entry.get("post_id"),
                                 params={"preview": entry.get("preview") or ""}))
                return
            offered = calendar_entry(entry)
        else:
            offered = board_entry(self.state, entry)
        from app.services.studio_actions import ActionResult

        self.add(ActionResult(op="delete", ok=True, code="archive_offered", post_id=offered.get("post_id"),
                              session_post_id=offered.get("session_post_id"),
                              params={_ops().ARCHIVE_PARAM: offered}))

    def op_restore(self, op, where, entry):
        """An archived post back to a draft (``studio_archive.restore_archived``) — one this chat's
        archive offer archived with the publishes that archive cancelled (``restore_card``); a board
        post's restore is MANAGE's undo, and a post not archived says so."""
        from app.services.studio_archive import restore_archived

        if where == "calendar" and entry.get(CHAT_ARCHIVED):
            self._restore_chat_card(entry)
            return
        if where != "calendar" or entry.get("kind") != "archived":
            self.add(_ops()._result("restore", "not_archived", post_id=entry.get("post_id") if where == "calendar" else None,
                             session_post_id=str(entry.get("id")) if where == "board" else None))
            return
        from app.services import studio_actions
        from app.services.studio_actions import _owned_post

        card = self._chat_archive_card(entry.get("post_id"))
        if card is not None:
            # Archived by this chat's archive offer: back with the publishes that archive cancelled, as
            # MANAGE's restore and undo do (studio_archive.restore_card); went out or its time gone, said.
            from app.services.studio_archive import restore_card

            card = dict(card)  # restore_card takes the ids off its card: the chat's stays whole until it leaves
            result = restore_card(self.db, self.user, card)
        else:  # archived elsewhere (the Calendar page): back as a draft
            result = restore_archived(self.db, self.user, entry.get("post_id"))
        result.connection_ids = list(entry.get("connection_ids") or [])
        rearmed = (result.params or {}).get("rearmed") or []
        result.at = rearmed[0].get("at") if rearmed else (entry.get("at") if result.code == "went_out" else None)
        result.params["preview"] = entry.get("preview") or ""
        if entry.get("was_board_n"):  # the reply names it as the user asked for it
            result.params["was_board_n"] = entry["was_board_n"]
        post = _owned_post(self.db, self.user, entry.get("post_id")) if result.ok else None
        if post is not None and not self._board_n(where, entry):
            # Back on the board: the panel shows it there, and "make it shorter" reaches it.
            board = studio_actions.board_post(post)
            if card is not None:
                # Back in its board place, as the History panel's Restore puts it (it came back last).
                board.update({k: card[k] for k in ("restore_index", "restore_before_id") if k in card})
                # A draft saved with no account (scheduled by naming one) keeps the card's (the
                # next archive offer named the chat's LinkedIn for a post on X).
                for key in ("social_connection_id", "per_connection_settings"):
                    if not board.get(key) and card.get(key):
                        board[key] = card[key]
                # Where it stands now, as the History panel's Restore sets it: Scheduled at the re-armed times.
                from app.services.sessions.post_archive import _restored_placement

                _restored_placement(board, result)
                # Its shadow too: a later Remove reaches a delivery queued on it.
                from app.services.session_shadow import owned_post

                if owned_post(self.db, self.user.id, card.get("db_post_id")) is not None:
                    board["db_post_id"] = str(card["db_post_id"])
                self.state["archived_posts"] = [a for a in self.state.get("archived_posts") or []
                                             if not (isinstance(a, dict) and a.get("id") == card.get("id"))]
            self._restored_account(board, result, card, entry)
            result.session_post_id = self.add_board_post(board)["id"]
        elif post is not None:  # on the board already: that card
            ids = [str(p.get("id")) for p in self.state.get("posts") or [] if isinstance(p, dict)]
            n = self._board_n(where, entry)
            result.session_post_id = ids[n - 1] if n and n <= len(ids) else None
        if result.session_post_id:
            # The post the chat's words brought back is selected, alone (the user named it).
            from app.agents.shared.selection import set_selection

            set_selection(self.state, [result.session_post_id])
        self.add(result)

    def _restored_account(self, board: dict, result, card: Optional[dict], entry: dict) -> None:
        """A restored post on no account (written on none, scheduled by naming one: the account lived only on
        its delivery) takes the account its publishes are on — re-armed, passed or refused —
        else its archive card's placement's, else the calendar entry's; its ``content_platform`` that
        account's network. The next "delete it" offer then names that account, never the chat's other one."""
        if not board.get("social_connection_id"):
            params = result.params or {}
            lines = [q for key in ("rearmed", "passed", "refused") for q in params.get(key) or []]
            placement = (card or {}).get("placement") if isinstance((card or {}).get("placement"), dict) else {}
            ids = ([q.get("connection_id") for q in lines] or list(placement.get("connection_ids") or [])
                   or list(entry.get("connection_ids") or []))
            ids = [str(i) for i in ids if i]
            if not ids:
                return
            board["social_connection_id"] = ids[0]
        if board.get("content_platform"):
            return
        from uuid import UUID

        from app.agents.shared.networks import canonical_platform
        from app.models.social_connection import SocialConnection

        try:
            account = self.db.query(SocialConnection).filter(
                SocialConnection.id == UUID(str(board["social_connection_id"])),
                SocialConnection.user_id == self.user.id).first()
        except ValueError:
            return
        if account is not None:
            board["content_platform"] = canonical_platform(account.platform)

    def _restore_chat_card(self, entry) -> None:
        """A card of this chat's archive no calendar post stands for (:func:`chat_archive_items`) back on the
        board by the History panel's Restore (``sessions.post_archive.restore_card_to_board``), selected."""
        from app.services.sessions.errors import ArchivedPostNotFound
        from app.services.sessions.post_archive import restore_card_to_board
        from app.services.studio_actions import ActionResult

        preview = entry.get("preview") or ""
        try:
            posts, archived, _outcome, card, restored = restore_card_to_board(
                self.db, self.user, self.state, entry["post_id"])
        except ArchivedPostNotFound:  # restored meanwhile (the History panel)
            self.add(_ops()._result("restore", "not_archived", params={"preview": preview}))
            return
        self.state["posts"], self.state["archived_posts"] = posts, archived
        from app.agents.shared.selection import set_selection

        set_selection(self.state, [card["id"]])  # the post the chat's words named, alone
        # What its calendar half did (re-armed, passed, refused), as the History panel's Restore says it.
        params = dict(restored.params or {}) if restored is not None and restored.ok else {}
        rearmed = params.get("rearmed") or []
        self.add(ActionResult(
            op="restore", ok=True, code="restored", session_post_id=str(card["id"]),
            post_id=str(card["saved_draft_id"]) if card.get("saved_draft_id") else None,
            connection_ids=list(entry.get("connection_ids") or []), at=rearmed[0].get("at") if rearmed else None,
            params={**params, "preview": preview, "unsaved": not card.get("saved_draft_id"),
                    **({"was_board_n": entry["was_board_n"]} if entry.get("was_board_n") else {})},
        ))

    def _chat_archive_card(self, post_id) -> Optional[dict]:
        """The chat's archive card of a calendar post its archive offer archived (``archive_offer.
        _archive_calendar``: it names the post and the deliveries the archive cancelled), or None."""
        return next((a for a in self.state.get("archived_posts") or [] if isinstance(a, dict)
                     and "cancelled_delivery_ids" in a
                     and str(post_id) in [str(p) for p in a.get("cancelled_delivery_post_ids") or []]), None)

    def op_delete_forever(self, op):
        """The agent never deletes a post forever: the answer names where the user
        does it by hand — their Archive."""
        self.add(_ops()._result("delete_forever", "manual_only"))

    def op_open(self, op, where, entry):
        """A calendar post that is not on the board, put on it linked to its draft: the
        chat's next edit writes onto that draft (``edit_drafts``), a scheduled one keeping
        its time. One on the board already is named by its number."""
        n = self._board_n(where, entry)
        if where == "board" or n:
            self.add(_ops()._result("open", "already_on_board", session_post_id=str(entry.get("id")) if where == "board"
                             else None, post_id=entry.get("post_id")))
            return
        self.open_onto_board(entry)

    def open_onto_board(self, entry) -> Optional[dict]:
        """The calendar line's post put on the board (its ``opened`` result added, the board post carried on it):
        the board post, or None with ``not_found`` added. The ``open`` op's, and a setup op's on a calendar post
        (``SetupOps.setup_board``)."""
        from app.services import studio_actions
        from app.services.sessions.attached_posts import linked_card
        from app.services.studio_actions import _owned_post

        post = _owned_post(self.db, self.user, entry.get("post_id"))
        if post is None or post.status not in ("draft", "scheduled"):
            self.add(_ops()._result("open", "not_found", post_id=entry.get("post_id")))
            return None
        board = self.add_board_post(linked_card(self.db, self.user.id, post))
        self.add(studio_actions.ActionResult(
            op="open", ok=True, code="opened", post_id=str(post.id), session_post_id=board["id"],
            connection_ids=entry.get("connection_ids") or ([entry["connection_id"]] if entry.get("connection_id") else []),
            at=entry.get("at") if entry.get("kind") == "scheduled" else None,
            params={"preview": entry.get("preview") or ""},
        ))
        return board

    def _view(self, op, focus: str) -> None:
        from app.services.studio_plan import shown_connection_ids, week_plan

        start, end = _ops().view_range(self.state, op)
        accounts = [cid for cid in op.connection_ids if cid in shown_connection_ids(self.state)] \
            or shown_connection_ids(self.state)
        items = week_plan(self.db, self.user, accounts, start, days=max(1, (end - start).days))
        params: dict[str, Any] = {
            "focus": focus,
            "from": start.isoformat(),
            "to": end.isoformat(),
            # Posts, as the Calendar counts them — never a delivery per account (28 for 14).
            "scheduled": len({i["post_id"] for i in items if i["kind"] == "scheduled"}),
            "drafts": len({i["post_id"] for i in items if i["kind"] == "draft"}),
            "free_slots": sum(1 for i in items if i["kind"] == "slot"),
        }
        if focus == "slots":
            params["slots"] = [
                {"at": i["at"].isoformat(), "connection_id": i["connection_id"]}
                for i in items if i["kind"] == "slot"
            ][:_ops().SLOTS_NAMED]
            # Accounts whose posting slots are off have none: the reply says so.
            from app.services.studio_plan import chat_connections
            from app.services.publish.queue import handles, slots_off_ids

            rows = chat_connections(self.db, self.user, accounts)
            off = slots_off_ids(self.db, [c.id for c in rows])
            if off:
                params["slots_off"] = handles([c for c in rows if c.id in off])
        code = "calendar_shown" if focus == "calendar" else "slots_shown"
        from app.services.studio_actions import ActionResult

        self.add(ActionResult(op=op.action, ok=True, code=code, connection_ids=accounts, params=params))

    def op_show_calendar(self, op):
        self._view(op, "calendar")

    def op_show_slots(self, op):
        self._view(op, "slots")


__all__ = ["CHAT_ARCHIVED", "MoreOps", "chat_archive_items"]
