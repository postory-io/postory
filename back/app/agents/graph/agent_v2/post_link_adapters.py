"""A saved post's no-login links and a sent post's text, through the MCP operations' own code (
the chat does what MCP and ``/api/v1`` do, by the same bodies).

* **share** — ``review_link_ops``' bodies as the user's own chat (``account_data.chat_caller``):
  ``create_preview_link`` (the post's one live ``/p/`` link, answered again), ``revoke_preview_link``,
  ``request_review`` (retry-safe: a live link on an unchanged draft is answered again; a changed draft or an
  expired link gets a new one, the old one stops), ``revoke_review_link`` (the comments stay), and
  ``review_status`` — ``get_draft``'s review panel: status, expiry, the client's comments.
* **share the chat** — the chat's own public link (``services/chat_share_links``), as its Share
  dialog does: ``chat`` makes it public, ``revoke_chat`` private, ``chat_status`` says which.
* **published edit** — ``edit_published_post``'s body (``published_post_ops.edit``: the web's
  ``request_platform_edit``, the network's own refusal), free and with no confirmation (
  only an immediate publish asks). A model-written text never replaces a post longer than the preview
  ``find_calendar_posts`` showed (:data:`SEEN_CHARS`): the rest of its words would be lost, so the user is
  asked for the whole text instead.
* **published comment / stop** — ``published_comment``.
* **published delete** — nothing runs (the agent and MCP never delete from a network): the
  reply gives the post's link in Postory, whose menu deletes it, and its link on each network.

Each refusal is said from its code and structured fields, never the operation's MCP wording.
The client's comments are a third party's words: code writes them into the reply as quoted data, untranslated
(``localize_reply``'s ``verbatim``); no model reads them this turn.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any, AsyncIterator, Callable, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import PublishedAction, ShareAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.automation_adapters import _post
from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE

logger = logging.getLogger(__name__)

FAILED_LINE = "That couldn't be done this time. Nothing changed."
#: The characters of a post's text ``find_calendar_posts`` shows (``post_finder.FOUND_PREVIEW_CHARS``).
SEEN_CHARS = 300
#: How long the network may take (``edit_published_post``'s own limit).
EDIT_TIMEOUT_S = 45.0
#: A comment's characters the reply shows.
COMMENT_CHARS = 400
_LINK, _COMMENTS = "[[LINK]]", "[[COMMENTS]]"


class _Refused(Exception):
    def __init__(self, code: str, message: str, fields: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code, self.message, self.fields = code, message, fields or {}


def _call(fn: Callable, *args: Any) -> dict:
    """The operation's body on a worker thread; any refusal as :class:`_Refused`, in the body MCP would answer
    (``errors.error_body``: our own words, a platform value only in a structured field)."""
    from app.mcp.errors import error_body
    from app.services.plan_limits import LimitExceeded
    from app.services.turn_credits import limit_line

    try:
        return fn(*args)
    except _Refused:
        raise
    except LimitExceeded as exc:  # the plan has no client approval
        raise _Refused(exc.code, limit_line(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — every refusal is said; a bug is logged and said as one
        body = error_body(exc)
        code = str(body.pop("code", "") or "internal_error")
        if code == "internal_error":
            logger.exception("[GRAPH:v2] %s failed", getattr(fn, "__name__", fn))
        raise _Refused(code, str(body.pop("message", "") or ""), body) from exc


async def _said(state: Any, text: str, verbatim: Optional[dict] = None) -> str:
    from app.agents.graph.reply_language import localize_reply

    return await localize_reply(state, text, verbatim=verbatim) if text else ""


def _when(state: Any, value: Any) -> str:
    """An ISO time on the chat's clock, "Fri 6 Dec, 09:00"; "" when there is none."""
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ""
    at = at.astimezone(chat_zone(state))
    return f"{at:%a} {at.day} {at:%b}, {at:%H:%M}"


def _who(face: dict) -> str:
    """An account as a reply names it: "X @me", "LinkedIn Jane Doe" (``networks.account_handle``)."""
    from app.agents.shared.networks import account_handle
    from app.mcp import networks

    name = networks.name(face.get("network"))
    handle = account_handle(face.get("network"), face.get("handle"))
    return f"{name} {handle}" if handle else name


# --------------------------------------------------------------------------- #
# share
# --------------------------------------------------------------------------- #
def _ops() -> dict[str, Callable]:
    from app.mcp import review_link_ops as ops

    return {"preview": ops.create_preview_link, "revoke_preview": ops.revoke_preview_link,
            "review": ops.request_review, "revoke_review": ops.revoke_review_link,
            "review_status": ops.review_status}


def share_refusal_line(exc: _Refused, where: str) -> str:
    """A link op's refusal in the chat's words, by its code and ``hint_id`` (``review_link_ops``)."""
    hint = exc.fields.get("hint_id")
    if hint == "restore_then_review":
        return f"{where.capitalize()} is archived: restore it first, then I can send it for approval."
    if hint == "duplicate_then_review":
        return (f"{where.capitalize()} has already gone out, so it can't be sent for approval. I can duplicate it "
                "into a new draft and send that.")
    if exc.code == "review_no_accounts":
        return (f"{where.capitalize()} has no account yet, so there's nothing to show your client. Tell me which "
                "account it's for, then ask again.")
    if exc.code == "not_found":
        return NOT_FOUND_LINE
    return exc.message if exc.message and exc.code != "internal_error" else FAILED_LINE


def share_line(op: str, body: dict, where: str) -> tuple[str, dict]:
    """What a link op did, said from its answer: ``(text, verbatim slots)``."""
    if op == "preview":
        link = {_LINK: str(body.get("preview_url") or "")}
        if body.get("already_existed"):
            return f"{where.capitalize()} already has a preview link — the same one: {_LINK}", link
        return f"Preview link for {where}: {_LINK} — anyone with it sees the post as it is now, no login.", link
    if op == "revoke_preview":
        return (f"The preview link of {where} is off: it no longer opens." if body.get("revoked")
                else f"{where.capitalize()} had no live preview link, so nothing changed."), {}
    if op == "revoke_review":
        return (f"The approval link of {where} is off: it no longer opens. Your client's comments stay."
                if body.get("revoked") else f"{where.capitalize()} had no live approval link, so nothing changed."), {}
    return "", {}


def review_line(state: Any, body: dict, where: str) -> tuple[str, dict]:
    """``request_review``'s answer said: the link, until when, and whether it is the same one."""
    link = {_LINK: str(body.get("url") or "")}
    until = _when(state, body.get("expires_at"))
    until = f" It works until {until}." if until else ""
    if body.get("already_existed"):
        decided = {"approved": " Your client has already approved it.",
                   "changes_requested": " Your client has asked for changes."}.get(str(body.get("status")), "")
        return (f"{where.capitalize()} is already out for approval and hasn't changed since — the same link: "
                f"{_LINK}{until}{decided}"), link
    if body.get("replaced_live_link"):
        return (f"New approval link for {where}: {_LINK}{until} The post changed, so the previous link no longer "
                "opens."), link
    return (f"Approval link for {where}: {_LINK} — send it to your client: they can comment and approve, no "
            f"login.{until}"), link


def status_line(state: Any, body: dict, where: str) -> tuple[str, dict]:
    """``review_status``' answer said: status, expiry, and the client's comments as quoted data (a slot)."""
    review = body.get("client_review")
    if not isinstance(review, dict):
        return f"{where.capitalize()} hasn't been sent for approval.", {}
    status = str(review.get("status") or "")
    expires, decided = _when(state, review.get("expires_at")), _when(state, review.get("decided_at"))
    if status == "approved":
        line = f"Your client approved {where}{f' on {decided}' if decided else ''}."
    elif status == "changes_requested":
        line = f"Your client asked for changes to {where}{f' on {decided}' if decided else ''}."
    elif status == "expired":
        line = f"The approval link of {where} expired{f' on {expires}' if expires else ''} with no answer."
    elif status == "revoked":
        line = f"The approval link of {where} was revoked."
    else:
        line = f"Waiting for your client: {where} isn't approved yet."
    if expires and status not in ("expired", "revoked"):
        line += f" The link works until {expires}."
    if review.get("changed_since"):
        line += " The post has changed since it was sent."
    comments = [c for c in review.get("comments") or [] if isinstance(c, dict)]
    if not comments:
        return f"{line} No comments.", {}
    rows = []
    for c in comments:
        text = " ".join(str(c.get("text") or "").split())
        text = text if len(text) <= COMMENT_CHARS else text[:COMMENT_CHARS - 1].rstrip() + "…"
        author = " ".join(str(c.get("author_name") or "").split())[:80] or "Client"
        account = c.get("account") if isinstance(c.get("account"), dict) else None
        on = f" (on {_who({'network': account.get('platform'), 'handle': account.get('handle')})})" if account else ""
        rows.append(f"- {author}{on}, {_when(state, c.get('created_at'))}: “{text}”")
    total = int(review.get("comments_total") or len(comments))
    if total > len(comments):
        rows.append(f"- …and {total - len(comments)} older.")
    return f"{line} Comments, newest first:\n\n{_COMMENTS}", {_COMMENTS: "\n".join(rows)}


def _chat_link(op: str, user_id: str, session_id: str) -> dict:
    """One op on the chat's own public link (worker thread): ``{url, revoked, already}``."""
    from app.database import SessionLocal
    from app.services import chat_share_links

    db, owner = SessionLocal(), uuid.UUID(user_id)
    try:
        link = chat_share_links.live_link(db, owner, session_id)
        if op == "revoke_chat":
            return {"revoked": chat_share_links.revoke_link(db, owner, session_id)}
        already = link is not None
        if op == "chat":
            link = chat_share_links.create_link(db, owner, session_id)
        return {"url": chat_share_links.share_url(link.token) if link is not None else "", "already": already}
    finally:
        db.close()


def chat_link_line(op: str, body: dict) -> tuple[str, dict]:
    """What an op on the chat's own link did: ``(text, verbatim slots)``."""
    if op == "revoke_chat":
        return ("This chat is private again: its link no longer opens." if body.get("revoked")
                else "This chat is already private, so nothing changed."), {}
    link = {_LINK: str(body.get("url") or "")}
    if not link[_LINK]:
        return "This chat is private: only you can see it.", {}
    if body.get("already"):
        return f"This chat is public. Anyone with the link can read it: {_LINK}", link
    return (f"This chat is public now: {_LINK} — anyone with the link can read all of it, new messages too, but "
            "not write in it. You can make it private again at any time."), link


async def run_share(ctx: Any, action: ShareAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import chat_caller

    state = ctx.state
    if action.of_chat:
        try:
            body = await asyncio.to_thread(_call, _chat_link, action.op, str(state.get("_user_id")), ctx.session.id)
        except _Refused as exc:
            yield ActionResult(ok=False, noop=True, text=await _said(state, FAILED_LINE), code=exc.code)
            return
        text, verbatim = chat_link_line(action.op, body)
        logger.info("[GRAPH:v2] share %s: done", action.op)
        yield ActionResult(ok=True, noop=True, text=await _said(state, text, verbatim))
        return
    post_id, where, code = await _post(ctx, action.target, made)
    where = where or "that post"
    if code == "not_saved":
        text = f"{where.capitalize()} isn't saved yet: save it to your drafts first, then ask me again."
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code=code)
        return
    if not post_id:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=code or "not_found")
        return
    try:
        body = await asyncio.to_thread(_call, _ops()[action.op], chat_caller(state), uuid.UUID(post_id))
    except _Refused as exc:
        logger.info("[GRAPH:v2] share %s %s refused: %s %s", action.op, post_id, exc.code,
                    exc.fields.get("hint_id") or "")
        yield ActionResult(ok=False, noop=True, text=await _said(state, share_refusal_line(exc, where)),
                           code=exc.code)
        return
    if action.op == "review":
        text, verbatim = review_line(state, body, where)
    elif action.op == "review_status":
        text, verbatim = status_line(state, body, where)
    else:
        text, verbatim = share_line(action.op, body, where)
    logger.info("[GRAPH:v2] share %s %s: done", action.op, post_id)
    yield ActionResult(ok=True, noop=True, text=await _said(state, text, verbatim))


# --------------------------------------------------------------------------- #
# published
# --------------------------------------------------------------------------- #
def _links(user_id: str, post_id: str) -> tuple[str, list[tuple[str, str]]]:
    """``(the post's link in Postory, [(account, its link on the network)])`` (worker thread); the Published
    list's link when the post is not the user's or is gone."""
    from app.database import SessionLocal
    from app.mcp import links
    from app.mcp.errors import McpFailure
    from app.mcp.published_post_ops import _deliveries, _face
    from app.models.user import User

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        try:
            deliveries = _deliveries(db, user, uuid.UUID(post_id)) if user is not None and post_id else None
        except McpFailure:
            deliveries = None
        if deliveries is None:
            return links.published_url(), []
        live = [(_who(_face(d)), str(getattr(d.row, "platform_post_url", "") or "")) for d in deliveries]
        return links.draft_url(post_id), [(who, url) for who, url in live if url]
    finally:
        db.rollback()
        db.close()


def delete_line(post_url: str, live: list[tuple[str, str]]) -> tuple[str, dict]:
    """The answer to a delete from a network: only the user deletes it, here is where."""
    slots = {_LINK: post_url}
    lines = [f"I can't delete posts from a network — only you can, from the post's menu in Postory: {_LINK}"]
    for n, (who, url) in enumerate(live[:6], 1):
        slot = f"[[LIVE{n}]]"
        slots[slot] = url
        lines.append(f"On {who}: {slot}")
    return "\n".join(lines), slots


def _longest_live_text(user, db, post_id: uuid.UUID) -> int:
    from app.mcp.published_post_ops import _deliveries
    from app.services.publish.platform_edit import live_text

    return max((len(" ".join(str(live_text(db, d) or "").split())) for d in _deliveries(db, user, post_id)),
               default=0)


def _edit(caller, post_id: str, account: str, text: str, their_words: bool) -> dict:
    """``edit_published_post``'s body for the delivery on ``account`` (or the one that takes an edit), on one
    worker thread (module docstring)."""
    from app.database import SessionLocal
    from app.mcp.gates import publisher_for
    from app.mcp.published_post_ops import _deliveries
    from app.services import agent_network_ops

    pid, delivery_id = uuid.UUID(post_id), None
    db = SessionLocal()
    try:
        user = publisher_for(db, caller)
        if not their_words and _longest_live_text(user, db, pid) > SEEN_CHARS:
            raise _Refused("unseen_text", "")
        if account:
            delivery = next((d for d in _deliveries(db, user, pid) if str(d.connection_id) == account), None)
            if delivery is None:
                raise _Refused("not_on_account", "")
            delivery_id = delivery.id
    finally:
        db.rollback()
        db.close()
    chosen = str(delivery_id) if delivery_id else None
    if agent_network_ops.keyless():  # this role holds no network key: ``back`` runs :func:`edit_here`
        try:
            return agent_network_ops.ask(agent_network_ops.EDIT_POST, caller.user_id,
                                         {"post_id": post_id, "delivery_id": chosen, "text": text})
        except agent_network_ops.Refused as exc:
            raise _Refused(exc.code, exc.message, exc.fields) from exc
    return edit_here(caller, post_id, chosen, text)


def edit_here(caller, post_id: str, delivery_id: Optional[str], text: str) -> dict:
    """Worker thread: the edit itself, in the process that holds the networks' keys; a refusal is :class:`_Refused`."""
    from app.mcp import published_post_ops

    return _call(published_post_ops.edit, caller, uuid.UUID(post_id), uuid.UUID(delivery_id) if delivery_id else None, text)


#: :func:`edit_here`'s refusal, for the endpoint that runs it.
EditRefused = _Refused


def edit_refusal_line(exc: _Refused, where: str) -> tuple[str, dict]:
    """An edit's refusal in the chat's words, by its code and structured fields (``published_post_ops.edit``)."""
    fields = exc.fields
    link = {_LINK: str(fields.get("post_url") or "")} if fields.get("post_url") else {}
    if exc.code == "unseen_text":
        return ("That post is longer than the part I can see, so I'd lose the rest of its words. Send me its whole "
                "new text and I'll put it up."), {}
    if exc.code == "not_on_account":
        return f"{where.capitalize()} didn't go out on that account.", {}
    if exc.code == "delivery_choice_required":
        names = ", ".join(_who(d) for d in fields.get("deliveries") or [] if isinstance(d, dict))
        return f"{where.capitalize()} is live on several accounts that take an edit: {names}. Which one?", {}
    if exc.code == "not_editable":
        why = [f"{_who(d)}: {d.get('reason')}" for d in fields.get("deliveries") or []
               if isinstance(d, dict) and d.get("reason")]
        if not why:
            return f"{where.capitalize()} never went out, so there's no live post to edit.", {}
        text = f"I can't change the text of {where} on its network — " + "; ".join(why)
        text = text if text.endswith((".", "!", "?")) else f"{text}."
        return (f"{text} Open it in Postory: {_LINK}" if link else text), link
    if exc.code == "not_found":
        return NOT_FOUND_LINE, {}
    if exc.code in ("internal_error", "timeout"):
        text = "I couldn't confirm the change, so check the post"
        return (f"{text}: {_LINK}" if link else f"{text} in Postory."), link
    return exc.message or FAILED_LINE, {}


def edit_line(body: dict, where: str) -> tuple[str, dict]:
    """A done edit, said from its answer."""
    permalink = str(body.get("permalink") or "")
    text = f"Changed the text of {where} on {_who(body)}, and in Postory."
    return (f"{text} {_LINK}" if permalink else text), ({_LINK: permalink} if permalink else {})


def _sent_card_post(user_id: str, card: dict) -> Optional[str]:
    """The DB post a board card went out as — its saved draft or its shadow, whichever holds a live delivery, or one
    going out now that can still be stopped (worker thread); None when neither does."""
    from app.database import SessionLocal
    from app.services.publish.platform_delete import load_deliveries
    from app.services.publish.stop_waiting import has_waiting
    from app.services.sessions.card_issues import _delivery_post_ids

    db = SessionLocal()
    try:
        owner = uuid.UUID(user_id)
        return next((str(i) for i in _delivery_post_ids(card)
                     if load_deliveries(db, owner, i) or has_waiting(db, owner, i)), None)
    finally:
        db.rollback()
        db.close()


async def _published_post(ctx: Any, ref: str, made: dict) -> tuple[Optional[str], str, str]:
    """``automation_adapters._post``, a board card read as the post it went out as."""
    from app.agents.graph.agent_v2.refs import resolve

    post_id, where, code = await _post(ctx, ref, made)
    targets = await resolve(ctx.state, [ref], made, on_board=False)
    if targets.code or len(targets.board) != 1 or targets.calendar:
        return post_id, where, code
    card = next((p for p in ctx.state.get("posts") or [] if isinstance(p, dict)
                 and str(p.get("id")) == targets.board[0]), {})
    sent = await asyncio.to_thread(_sent_card_post, str(ctx.state.get("_user_id")), card)
    return (sent, where, "") if sent else (post_id, where, code)


async def run_published(ctx: Any, action: PublishedAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import chat_caller

    state = ctx.state
    post_id, where, code = await _published_post(ctx, action.target, made)
    where = where or "that post"
    if action.op == "delete":
        post_url, live = await asyncio.to_thread(_links, str(state.get("_user_id")), post_id or "")
        text, verbatim = delete_line(post_url, live)
        logger.info("[GRAPH:v2] published delete %s: answered with its links", post_id)
        yield ActionResult(ok=True, noop=True, text=await _said(state, text, verbatim))
        return
    if code == "not_saved":
        text = f"{where.capitalize()} hasn't gone out, so there's no live post to change: I can edit it here."
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code=code)
        return
    if not post_id:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=code or "not_found")
        return
    if action.op in ("comment", "stop"):
        from app.agents.graph.agent_v2.published_comment import run_comment

        yield await run_comment(ctx, action, post_id, where)
        return
    try:
        body = await asyncio.wait_for(asyncio.to_thread(
            _call, _edit, chat_caller(state), post_id, action.account.strip(), action.text, action.their_words),
            EDIT_TIMEOUT_S)
    except (asyncio.TimeoutError, TimeoutError):
        logger.warning("[GRAPH:v2] published edit %s: no answer in %gs", post_id, EDIT_TIMEOUT_S)
        post_url, _ = await asyncio.to_thread(_links, str(state.get("_user_id")), post_id)
        text, verbatim = edit_refusal_line(_Refused("timeout", "", {"post_url": post_url}), where)
        yield ActionResult(ok=False, noop=True, text=await _said(state, text, verbatim), code="timeout")
        return
    except _Refused as exc:
        logger.info("[GRAPH:v2] published edit %s refused: %s", post_id, exc.code)
        text, verbatim = edit_refusal_line(exc, where)
        yield ActionResult(ok=False, noop=True, text=await _said(state, text, verbatim), code=exc.code)
        return
    logger.info("[GRAPH:v2] published edit %s: %s on %s", post_id, body.get("status"), body.get("network"))
    text, verbatim = edit_line(body, where)
    yield ActionResult(ok=True, noop=True, text=await _said(state, text, verbatim))


__all__ = ["COMMENT_CHARS", "SEEN_CHARS", "chat_link_line", "delete_line", "edit_line", "edit_refusal_line", "review_line",
           "run_published", "run_share", "share_line", "share_refusal_line", "status_line"]
