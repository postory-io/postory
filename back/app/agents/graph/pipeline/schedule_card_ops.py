"""The SCHEDULE ops that read a post card: what holds it back and why a delivery failed.
A mixin of ``schedule_ops._Run`` (its authorization holds: posts only from the board or this turn's
list, accounts only the user's); both ops only read, so an AI app's chat runs them too.

* ``show_issues`` — "what's wrong with post 1?", "why can't I queue it?": a board post's issues per ticked
  account from the server's gates (``services/sessions/card_issues``, the card popover's verdict); a calendar
  post's from the same gates over its saved post. An op naming accounts reads those alone.
* ``explain_failure`` — "why did it fail on Threads?": each failed delivery's (a schedule's, or a Publish now's
  where only that failed: ``MoreOps.failed_accounts``) ``failure_code`` as its fixed line
  (``publish/error_summary.public_delivery_error``) and the way on: reconnect first, then Retry.

The reply's lines come from the results' codes and fields (:func:`card_line`, read by
``schedule_finalize.result_line``), never from words.
"""

from __future__ import annotations

from typing import Any, Optional

#: The ok codes these ops answer with, worded by :func:`card_line`.
CARD_CODES = ("card_issues", "card_clean", "failure_explained", "no_failure")


def _ops():
    from app.agents.graph.pipeline import schedule_ops  # deferred: schedule_ops imports this module

    return schedule_ops


def _uuid(value):
    import uuid

    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _iso(value) -> Optional[str]:
    from datetime import timezone

    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


class CardOps:
    def _gone(self, op, entry) -> bool:
        """A calendar post that went out or sits in the archive: its honest answer (``MoreOps.not_for``'s)."""
        kind = entry.get("kind")
        if kind not in ("published", "archived"):
            return False
        self.add(_ops()._result(op.action, "went_out" if kind == "published" else "in_archive",
                                post_id=entry.get("post_id"), connection_ids=list(entry.get("connection_ids") or []),
                                at=entry.get("at"), params={"preview": entry.get("preview") or ""}))
        return True

    def op_show_issues(self, op, where, entry):
        from app.agents.graph.pipeline.op_accounts import named_accounts
        from app.models.social_connection import SocialConnection
        from app.services.sessions.card_issues import account_issues, card_accounts, card_issues, card_locks
        from app.services.studio_actions import ActionResult, _owned_post

        named = named_accounts(self.state, op)
        if where == "board":
            locks = card_locks(self.db, self.user, entry)
            accounts = [c for c in card_accounts(self.db, self.user, self.state, entry, locks) if named is None or c in named]
            issues = card_issues(self.db, self.user, self.state, entry, accounts=named, locks=locks)
            base = {"session_post_id": str(entry.get("id"))}
        else:
            if self._gone(op, entry):
                return
            post = _owned_post(self.db, self.user, entry.get("post_id"))
            if post is None:
                self.add(_ops()._result(op.action, "not_found", post_id=entry.get("post_id")))
                return
            accounts = [str(c) for c in entry.get("connection_ids") or [entry.get("connection_id")] if c
                        and (named is None or str(c) in named)]
            ids = [u for u in (_uuid(c) for c in accounts) if u]
            rows = self.db.query(SocialConnection).filter(SocialConnection.user_id == self.user.id,
                                                          SocialConnection.id.in_(ids)).all() if ids else []
            from app.services.plan_limits import paused_connection_ids

            paused = paused_connection_ids(self.db, self.user.id) if rows else set()
            issues = [i for row in rows if row.id not in paused for i in account_issues(self.db, self.user, post, row)]
            base = {"post_id": str(post.id)}
        self.add(ActionResult(op=op.action, ok=True, code="card_issues" if issues else "card_clean",
                              connection_ids=accounts, params={"issues": issues}, **base))

    def op_explain_failure(self, op, where, entry):
        from app.models.scheduled_post import ScheduledPost
        from app.models.social_connection import SocialConnection
        from app.services.delivery_rearm import connection_needs_reconnect
        from app.services.delivery_supersede import task_attempt_time
        from app.services.publish.error_summary import RECONNECT_FAILURE_CODES, public_delivery_error
        from app.services.sessions.card_issues import failed_publishes
        from app.services.studio_actions import ActionResult

        failed = self._failed_on(op, where, entry)
        if where == "board":
            rows = self._board_deliveries(op, entry, ("failed",))
            base = {"session_post_id": str(entry.get("id"))}
        else:
            # One out on some accounts and failed on others says why there, as a retry takes it (``not_for``).
            if (entry.get("kind") == "archived" or not failed) and self._gone(op, entry):
                return
            own = self.entry_rows(op, entry) if entry.get("status") == "failed" else failed.values()
            ids = [u for u in (_uuid(i) for i in own) if u]
            rows = self.db.query(ScheduledPost).filter(ScheduledPost.user_id == self.user.id,
                                                       ScheduledPost.id.in_(ids), ScheduledPost.status == "failed").all() if ids else []
            base = {"post_id": entry.get("post_id")}
        if direct := {cid for cid, row_id in failed.items() if row_id is None}:
            posts = [u for u in (_uuid(i) for i in self._post_ids(where, entry)) if u]
            tasks = {str(t.social_connection_id): t for t in failed_publishes(self.db, self.user, posts)}
            rows = [*rows, *(task for cid, task in tasks.items() if cid in direct)]
        if not rows:
            from app.agents.graph.pipeline.op_accounts import named_accounts

            self.add(ActionResult(op=op.action, ok=True, code="no_failure", connection_ids=list(named_accounts(
                self.state, op) or []), **base))
            return
        for row in rows:
            conn = self.db.get(SocialConnection, row.social_connection_id)
            queued = isinstance(row, ScheduledPost)  # else a Publish now: no delivery of its own to name
            self.add(ActionResult(
                op=op.action, ok=True, code="failure_explained", connection_ids=[str(row.social_connection_id)],
                scheduled_post_ids=[str(row.id)] if queued else [],
                at=_iso(row.scheduled_at if queued else task_attempt_time(row)),
                params={"failure_code": row.failure_code or "",
                        "reason": public_delivery_error(row.failure_code, row.last_error, row.status, row.media_reason),
                        "reconnect": row.failure_code in RECONNECT_FAILURE_CODES or connection_needs_reconnect(conn)},
                **base))


def _label(state: Any, account_id: Optional[str]) -> str:
    """"Threads @handle" — an account as the card's tab names it (the user's connected accounts)."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import account_handle, network_name

    account = next((a for a in connected_accounts(state) if str(a.get("id")) == str(account_id)), None)
    if account is None:
        return ""
    # ``network_name``, never ``provider_of`` (None for a preview network): "YouTube @me", not "youtube".
    network = network_name(account.get("platform"))
    handle = account_handle(account.get("platform"), account.get("username"))
    return f"{network} {handle}" if handle else network


#: The fix each issue kind leads to, as the card's popover row does.
_FIX = {"text": "shorten or fix its text", "settings": "set it in its settings strip",
        "media": "add the media it needs", "accounts": "tick another account"}


def card_line(state: Any, r: dict, uk: bool) -> Optional[str]:
    """The reply's line for a card op's result (English only for now), else None."""
    from app.agents.graph.schedule_finalize import _nets, _when

    code, params, n = r.get("code"), r.get("params") or {}, r.get("board_n")
    post = f"Post {n}" if n else "That post"
    if code == "card_clean":
        nets = _nets(state, r.get("connection_ids") or [])
        return f"{post} has no issues{f' on {nets}' if nets else ''} — it can go out as it is."
    if code == "card_issues":
        issues = params.get("issues") or []
        if any(i.get("code") == "no_channel" for i in issues):
            from app.agents.shared.connected_accounts import none_connected
            from app.agents.shared.state_helpers import CHANNELS_LINK

            return (f"{post} is on no account yet — connect a channel in {CHANNELS_LINK} first." if none_connected(state)
                    else f"{post} is on no account yet — tick one on its card or tell me where it goes.")
        lines = []
        for issue in issues:
            who = _label(state, issue.get("account_id")) or "An account"
            if issue.get("kind") == "reconnect":  # its own message names the handle again: worded from the kind
                lines.append(f"- {who}: needs a reconnect on the Channels page.")
                continue
            message = str(issue.get("message") or "").rstrip(".")
            lines.append(f"- {who}: {message} ({_FIX.get(issue.get('kind'), 'fix it on the card')}).")
        blocked = list(dict.fromkeys(i.get("account_id") for i in issues))
        clean = [c for c in r.get("connection_ids") or [] if c not in blocked]
        tail = f"\n\nIt can go out as it is on {_nets(state, clean)}." if clean and _nets(state, clean) else ""
        return f"{post} can't go out yet on {len(blocked)} account{'s' if len(blocked) != 1 else ''}:\n" + \
            "\n".join(lines) + tail
    if code == "no_failure":
        nets = _nets(state, r.get("connection_ids") or [])
        return f"{post} hasn't failed{f' on {nets}' if nets else ''} — nothing went wrong with its delivery."
    if code == "failure_explained":
        nets = _nets(state, r.get("connection_ids") or []) or "that account"
        when = _when(state, r.get("at"), False)
        retry = f'"retry post {n}"' if n else '"retry it"'
        way = (f"Reconnect {nets} on the Channels page, then say {retry}." if params.get("reconnect")
               else f"Say {retry} to publish it again now, or add a time to re-schedule it.")
        return f"{post} failed on {nets}{f' ({when})' if when else ''}: {params.get('reason') or 'the delivery failed.'} {way}"
    return None


__all__ = ["CARD_CODES", "CardOps", "card_line"]
