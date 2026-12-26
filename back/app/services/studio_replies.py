"""Answering the user's comments from a Studio chat (the account-data
phase 2 plan, rules 3-4, "…").

The same MCP bodies an AI app's ``answer_replies`` runs — ``reply_plan_ops.run_plan``
(drafts, prices, one token) and ``reply_send_ops.run_send`` (the send and the
account queue) — with the Studio principal (``in_app``: no approval page, the
token spendable only by a Studio call, gated by the user state and not by the
AI-app switches). Modelled on ``studio_publish``. Three halves:

* :func:`offer` — the consultant's ``propose_replies``: one offer per channel (at
  most :data:`MAX_PER_CARD` comments each), kept in the chat's state
  (:data:`REPLY_OFFER_KEY`, the token server-side only) and shown as a
  ``reply_offer`` card. Nothing is sent. Lives :data:`OFFER_TTL_SECONDS`;
* :func:`confirm` — the card's click only (``intent="reply_send"`` with
  ``offer_id`` and the selected, possibly edited replies), never a typed "yes":
  the plan is run again with the clicked texts (idempotent by comment), and only
  when every selected reply passes, the price is the one the card showed and the
  balance covers the WHOLE batch (the preflight checks one delivery at a time)
  is the token spent and the batch sent. Otherwise the answer is a refreshed
  ``reply_offer`` card with the reason, nothing sent;
* :func:`dismiss` — the card's Cancel: the offer's unsent drafts are DELETED,
  which frees the comment and its idempotency key. Never archived: an archived
  draft keeps its key, and the next offer's ``posts/crud._find_replay`` would find
  it and refuse ``reply_already_answered``. A stale offer cleans nothing up: the
  next offer reuses the same drafts by their key (``reply_plan_ops.draft_key``).

**Rule 4, on the server, in offer AND confirm, a comment named by id too**
(:func:`rule4_issue`): the chat answers only comments in threads rooted at the
user's own post (``root_is_mine``) on a network that has received replies
(``RECEIVED_PLATFORMS``). No replies under other people's posts, no quotes,
no DMs, no auto-replies. ``answer_replies`` for the AI apps
keeps its own scope.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.user import User
from app.services.studio_actions import StudioPrincipal

logger = logging.getLogger(__name__)

#: The chat's live reply offers: ``{offer_id: offer}`` (``_offer``'s shape, with
#: its token). Kept past expiry for :data:`KEEP_SECONDS` so a Cancel on a stale
#: card still finds the drafts it made; at most :data:`KEEP_OFFERS`.
REPLY_OFFER_KEY = "_reply_offers"
#: The click's selected replies (``SendMessageRequest.replies``), per turn.
TURN_REPLIES_KEY = "_turn_button_replies"
OFFER_TTL_SECONDS = 600
KEEP_SECONDS = 86400
KEEP_OFFERS = 20
MAX_PER_CARD = 10
#: How much of our post the card quotes above a comment.
PARENT_PREVIEW_CHARS = 200
#: A comment's text on the card (the card folds it to two lines).
COMMENT_CHARS = 2000

#: A plan line whose comment already has an answer: no checkbox on the card.
_ANSWERED = frozenset({"reply_target_answered", "reply_already_answered"})
#: Card ``code`` / ``issue`` words for the refusals the user can act on.
_ISSUE_WORDS = {
    "text_too_long": "too_long",
    "reply_daily_limit": "daily_cap",
    "credit_limit": "credit_limit",
}
#: Issues the user can clear from the card itself (edit the text, buy credits):
#: such a reply still counts in the card's price. Any other issue blocks it.
_FIXABLE_ISSUES = frozenset({"too_long", "credit_limit"})


def _principal(user: User) -> StudioPrincipal:
    return StudioPrincipal(user_id=user.id, in_app=True)


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.now(timezone.utc)


def _refusals():
    from app.mcp.bulk_drafts_ops import _refusals as refusals

    return refusals()


# --------------------------------------------------------------------------- #
# Rule 4
# --------------------------------------------------------------------------- #
def _received_row(db: Session, user: User, ref: str, connection_id=None):
    """``(row, connection)``: the user's received comment ``ref`` — on
    ``connection_id`` when given, else on any of their channels (the one under
    their own thread first) — or ``(None, None)``."""
    from app.models.social_connection import SocialConnection
    from app.models.x_received_reply import XReceivedReply

    query = (
        db.query(XReceivedReply, SocialConnection)
        .join(SocialConnection, SocialConnection.id == XReceivedReply.social_connection_id)
        .filter(
            SocialConnection.user_id == user.id,
            XReceivedReply.user_id == user.id,
            XReceivedReply.platform_post_id == str(ref),
        )
    )
    if connection_id is not None:
        query = query.filter(XReceivedReply.social_connection_id == connection_id)
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user.id)  # a channel paused past the plan's channels is none of theirs
    if paused:
        query = query.filter(SocialConnection.id.notin_(paused))
    rows = query.all()
    rows.sort(key=lambda pair: not bool(pair[0].root_is_mine))
    return rows[0] if rows else (None, None)


def rule4_issue(db: Session, user: User, ref: str, connection_id=None) -> Optional[str]:
    """Why the chat may not answer comment ``ref`` (rule 4), or None when it may.

    ``not_found`` — not a comment the user's channel received; ``not_under_your_post``
    — the thread is not rooted at the user's own post; ``network_not_supported`` —
    the network gives no received replies to answer."""
    from app.mcp.accounts import RECEIVED_PLATFORMS

    row, conn = _received_row(db, user, ref, connection_id)
    if row is None:
        return "not_found"
    if conn.platform not in RECEIVED_PLATFORMS:
        return "network_not_supported"
    if not row.root_is_mine:
        return "not_under_your_post"
    return None


# --------------------------------------------------------------------------- #
# The offer, its card and the chat's store
# --------------------------------------------------------------------------- #
def _account_label(conn: Any) -> str:
    from app.services.studio_publish import _account_label as label

    return label(conn)


def _max_chars(conn: Any) -> int:
    """The network's limit to write a reply for (``TextRules.advise_limit``)."""
    from app.services.networks.registry import PROVIDERS
    from app.services.post_length import account_limit

    provider = PROVIDERS.get(conn.platform)
    return provider.text.advise_limit(conn) if provider else account_limit(conn.platform)


def _cap(text: Optional[str], limit: int) -> str:
    from app.services.x_data.content import decoded_text

    value = (decoded_text(text) or "").strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _issue(error: Mapping[str, Any]) -> Optional[str]:
    """One plan line's refusal as the card's ``issue`` word (``_ISSUE_WORDS``).

    A preflight refusal holds several issues: one the card cannot fix (a
    reconnect, a cap) wins over those it can (:data:`_FIXABLE_ISSUES`), so a
    reply both too long and needing a reconnect is blocked, not ``too_long``."""
    if not error:
        return None
    code = str(error.get("code") or "")
    if code == "preflight_failed":
        words = [_ISSUE_WORDS.get(c, c) for c in
                 (str(i.get("code")) for i in error.get("issues") or [] if isinstance(i, dict))]
        blocking = [w for w in words if w not in _FIXABLE_ISSUES]
        fixable = [w for w in ("too_long", "credit_limit") if w in words]
        if blocking or fixable:
            return (blocking or fixable)[0]
    return _ISSUE_WORDS.get(code, code or "failed")


def _answered(error: Mapping[str, Any]) -> bool:
    if not error:
        return False
    codes = {str(error.get("code") or "")}
    codes |= {str(i.get("code")) for i in error.get("issues") or [] if isinstance(i, dict)}
    return bool(codes & _ANSWERED)


def _reply_entry(row, line: Mapping[str, Any], text: str) -> dict:
    """One comment of the card, from its received row and its plan line."""
    error = line.get("error") or {}
    parts = ((line.get("preview") or {}).get("parts") or []) if not error else []
    draft = str(parts[0].get("text") or text) if parts and isinstance(parts[0], dict) else text
    answered = _answered(error)
    return {
        "reply_to": row.platform_post_id,
        "author": row.author_username,
        "author_name": row.author_display_name,
        "comment": _cap(row.text, COMMENT_CHARS),
        "parent_id": row.parent_post_id,
        "parent_preview": _cap(row.parent_text, PARENT_PREVIEW_CHARS),
        "draft": draft,
        "post_id": line.get("post_id"),
        "answered": answered,
        "issue": None if answered else _issue(error),
    }


def sendable(reply: Mapping[str, Any]) -> bool:
    """Whether a card's reply can be sent from it: not answered, and no issue
    beyond one the user fixes on the card (:data:`_FIXABLE_ISSUES`)."""
    return not reply.get("answered") and (not reply.get("issue") or reply.get("issue") in _FIXABLE_ISSUES)


def _drop_blocked_drafts(db: Session, user: User, conn, replies: list[dict]) -> list[dict]:
    """A reply the card cannot send (a blocking issue, :func:`sendable`) keeps no
    draft: the plan writes the draft before its preflight, so a refused line (a
    reconnect, a cap) leaves it behind with no ``post_id`` on the line — found here
    by the Studio draft key. A fixable one keeps its draft for the click."""
    from app.mcp.reply_plan_ops import draft_key
    from app.models.post import Post

    blocked = []
    for reply in replies:
        if reply.get("answered") or sendable(reply):
            continue
        if not reply.get("post_id"):
            key = draft_key(_principal(user), conn, str(reply.get("reply_to")))
            row = db.query(Post.id).filter(Post.user_id == user.id, Post.idempotency_key == key).first()
            reply["post_id"] = str(row[0]) if row else None
        if reply.get("post_id"):
            blocked.append(reply)
    if blocked:
        _delete_drafts(db, user, blocked)
        for reply in blocked:
            reply["post_id"] = None
    return replies


def _reply_price(db: Session, user: User, platform: str) -> dict:
    from app.services import x_post_quota
    from app.services.publish_credits import publication_price

    quota = x_post_quota.quota(db, user) if platform == "x" else None
    return publication_price(user, platform=platform, parts=("",), reply_to="reply", quota=quota)


def _priced(db: Session, user: User, platform: str, replies: Sequence[dict], reserve: float = 0.0) -> tuple[float, float, bool]:
    """``(credits_per_reply, credits, needs_credit)``: the price of each reply, of
    those the card can still send (:func:`sendable`), and whether the balance, less
    ``reserve`` (:func:`offer`), is short of it."""
    from app.services.publish_credits import publish_credits_available

    per = float(_reply_price(db, user, platform)["credits_per_delivery"])
    credits = round(per * sum(1 for r in replies if sendable(r)), 2)
    return per, credits, bool(credits) and publish_credits_available(db, user) - reserve < credits


def _make(db: Session, user: User, conn, replies: list[dict], token: Optional[str],
          now: datetime, code: Optional[str] = None, reserve: float = 0.0) -> dict:
    per, credits, short = _priced(db, user, conn.platform, replies, reserve)
    covers = _balance_covers(db, user, per, sum(1 for r in replies if sendable(r)), reserve) if short else None
    return {
        "offer_id": str(uuid.uuid4()),
        "connection_id": str(conn.id),
        "platform": conn.platform,
        "account": _account_label(conn),
        "max_chars": _max_chars(conn),
        "credits_per_reply": per,
        "credits": credits,
        # Only why a click sent nothing: a fresh offer the balance is short of carries no
        # code, only ``needs_credit`` and ``covers`` — the card pre-ticks ``covers`` with a
        # neutral note, never "nothing was sent" before any click.
        "code": code,
        "needs_credit": short,
        "covers": covers,  # short: how many the balance pays for (the chat's reply says it)
        "expires_at": (now + timedelta(seconds=OFFER_TTL_SECONDS)).isoformat(),
        "replies": replies,
        "token": token,
    }


def card(made: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """The offer as its reply's ``reply_offer`` card (``schemas.session.ActionCard``):
    no token, no draft ids."""
    if not isinstance(made, Mapping) or not made.get("offer_id"):
        return None
    return {
        "kind": "reply_offer",
        "offer_id": made["offer_id"],
        "expires_at": made.get("expires_at"),
        "connection_id": made.get("connection_id"),
        "connection_ids": [made["connection_id"]] if made.get("connection_id") else [],
        "platform": made.get("platform"),
        "account": made.get("account"),
        "max_chars": made.get("max_chars"),
        "credits_per_reply": made.get("credits_per_reply"),
        "credits": made.get("credits") or 0,
        "code": made.get("code"),
        "needs_credit": bool(made.get("needs_credit")),
        "covers": made.get("covers") if made.get("needs_credit") else None,
        "dismissed": False,
        "replies": [
            {k: r.get(k) for k in (
                "reply_to", "author", "author_name", "comment", "parent_id", "parent_preview",
                "draft", "answered", "issue",
            )}
            for r in made.get("replies") or []
        ],
    }


def failure_card(code: str, offer_id: Optional[str] = None) -> dict:
    """A click that found no live offer: ``offer_expired`` / ``offer_spent``."""
    return {"kind": "failure", "action": "reply_send", "code": code, "offer_id": offer_id}


def keep(offers: Any, made: Iterable[Mapping[str, Any]] = (), *, drop: Iterable[str] = (),
         now: Optional[datetime] = None) -> dict:
    """The chat's offers to store: ``offers`` less those past :data:`KEEP_SECONDS`
    and ``drop``, plus ``made``; the newest :data:`KEEP_OFFERS`."""
    now = _now(now)
    dropped = set(drop)
    out: dict = {}
    for offer_id, offer in (offers or {}).items() if isinstance(offers, Mapping) else ():
        if offer_id in dropped or not isinstance(offer, Mapping):
            continue
        try:
            expires = datetime.fromisoformat(str(offer.get("expires_at")))
        except ValueError:
            continue
        if expires + timedelta(seconds=KEEP_SECONDS) > now:
            out[offer_id] = dict(offer)
    for offer in made:
        out[offer["offer_id"]] = dict(offer)
    return dict(list(out.items())[-KEEP_OFFERS:])


def _expired(made: Mapping[str, Any], now: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(made.get("expires_at"))) <= now
    except ValueError:
        return True


def _plan(db: Session, user: User, conn, items: list[dict], created: list) -> dict:
    """``run_plan`` as the Studio for one channel; a whole-batch refusal is
    ``{"error": {...}}`` (the gate, a channel gone or needing a reconnect).
    ``created`` gains the ids of the drafts it newly made (:func:`_capture_kept`)."""
    from app.mcp.errors import error_body
    from app.mcp.reply_plan_ops import run_plan

    principal = _principal(user)
    try:
        body = run_plan(principal, {"connection_id": conn.id, "items": items})
    except _refusals() as exc:
        return {"error": error_body(exc)}
    finally:
        created.extend(principal.created_drafts)
        db.expire_all()
    return body


def _capture_kept(db: Session, user: User, created: Sequence) -> None:
    """``post_created`` for each draft the chat's plan newly made that is still
    there: a reply the card cannot send had its draft deleted
    (:func:`_drop_blocked_drafts`), and a post the user never had fires no event.
    A replayed draft is never in ``created``: it fired when made.
    Best effort — analytics never fails the offer or the click."""
    from app.models.post import Post
    from app.models.social_connection import SocialConnection
    from app.services.posts.created_event import capture_post_created_safe

    for post_id in dict.fromkeys(created):
        try:
            post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).first()
            if post is None:
                continue
            conn = db.get(SocialConnection, post.social_connection_id) if post.social_connection_id else None
        except Exception:  # noqa: BLE001 — a broken session must not mask the caller's outcome
            logger.warning("[STUDIO:replies] post_created read failed", exc_info=True)
            return
        capture_post_created_safe(db=db, user=user, post=post, source="chat", connection=conn)


def offer(
    db: Session, user: User, items: Sequence[Mapping[str, Any]], *, now: Optional[datetime] = None,
    reserve: float = 0.0,
) -> tuple[list[dict], list[dict]]:
    """``(offers, refused)``: the new offers (one per channel, at most
    :data:`MAX_PER_CARD` comments each; a channel with more gets several) and the
    comments refused before any draft (rule 4, an empty or repeated one), each
    ``{"reply_to", "code"}`` (module docstring).

    ``reserve``: credits the balance loses before the click can come — the chat turn
    making the offer is billed at its end (``turn_credits.unpriced_base``), so ``needs_credit``
    and ``covers`` price the replies against the balance after it, and the replies the
    card pre-ticks are ones the click can pay for. Each next card of the
    offer is priced against what the earlier ones leave (:func:`_preticked`), so together
    they never pre-tick more than the balance pays for."""
    created: list = []
    try:
        return _offer(db, user, items, created, _now(now), reserve)
    finally:
        _capture_kept(db, user, created)


def _offer(db: Session, user: User, items: Sequence[Mapping[str, Any]], created: list,
           now: datetime, reserve: float = 0.0) -> tuple[list[dict], list[dict]]:
    refused: list[dict] = []
    seen: set[str] = set()
    channels: dict[Any, tuple[Any, list]] = {}
    for item in items:
        ref = str(item.get("reply_to") or "").strip()
        text = str(item.get("text") or "").strip()
        if not ref or ref in seen:
            refused.append({"reply_to": ref, "code": "duplicate" if ref else "not_found"})
            continue
        seen.add(ref)
        if not text:
            refused.append({"reply_to": ref, "code": "empty_text"})
            continue
        code = rule4_issue(db, user, ref)
        if code:
            refused.append({"reply_to": ref, "code": code})
            continue
        row, conn = _received_row(db, user, ref)
        channels.setdefault(conn.id, (conn, []))[1].append((row, text))
    made: list[dict] = []
    for conn, rows in channels.values():
        for start in range(0, len(rows), MAX_PER_CARD):
            chunk = rows[start:start + MAX_PER_CARD]
            body = _plan(db, user, conn, [{"reply_to": r.platform_post_id, "text": t} for r, t in chunk], created)
            if "error" in body:
                code = _issue(body["error"])
                refused.extend({"reply_to": r.platform_post_id, "code": code} for r, _t in chunk)
                continue
            lines = body.get("items") or []
            replies = _drop_blocked_drafts(db, user, conn, [_reply_entry(r, line, t) for (r, t), line in zip(chunk, lines)])
            made.append(_make(db, user, conn, replies, body.get("confirmation_token"), now, reserve=reserve))
            reserve += _preticked(made[-1]) * made[-1]["credits_per_reply"]
    return made, refused


def _preticked(made: Mapping[str, Any]) -> int:
    """How many replies an offer's card ticks at first (the front's ``initialTicks``):
    ``covers`` when the balance is short, else every sendable one."""
    if made["needs_credit"]:
        return int(made.get("covers") or 0)
    return sum(1 for r in made["replies"] if sendable(r))


# --------------------------------------------------------------------------- #
# The click
# --------------------------------------------------------------------------- #
def _refreshed(db: Session, user: User, conn, made: Mapping[str, Any], *, code: str,
               lines: Optional[dict] = None, texts: Optional[dict] = None,
               token: Optional[str] = None, now: datetime) -> dict:
    """The offer again, each selected reply with its clicked text and its line's
    issue, carrying ``code``: nothing was sent."""
    lines, texts = lines or {}, texts or {}
    replies = []
    for reply in made.get("replies") or []:
        entry = dict(reply)
        ref = entry.get("reply_to")
        if ref in texts:
            entry["draft"] = texts[ref]
        line = lines.get(ref)
        if line is not None:
            error = line.get("error") or {}
            entry["answered"] = entry.get("answered") or _answered(error)
            entry["issue"] = None if entry["answered"] else _issue(error)
            parts = (line.get("preview") or {}).get("parts") or []
            if not error and parts and isinstance(parts[0], dict):
                entry["draft"] = str(parts[0].get("text") or entry["draft"])
        replies.append(entry)
    out = _make(db, user, conn, _drop_blocked_drafts(db, user, conn, replies), token, now, code=code)
    if code == "credit_limit":
        out["needs_credit"] = True
    return out


def _balance_covers(db: Session, user: User, per: float, ticked: int, reserve: float = 0.0) -> int:
    """How many of ``ticked`` replies at ``per`` credits each the balance, less
    ``reserve`` (:func:`offer`), pays for."""
    from app.services.publish_credits import publish_credits_available

    available = publish_credits_available(db, user)
    if per <= 0 or available == float("inf"):
        return ticked
    return max(0, min(int(max(available - reserve, 0) // per), ticked))


def _covered(db: Session, user: User, made: Mapping[str, Any], ticked: int) -> dict:
    """``{"ticked", "covers"}``: how many of the ticked replies the balance pays for, so a
    refused click says the number and what it can send now, never only "not all"."""
    per = float(made.get("credits_per_reply") or 0)
    return {"ticked": ticked, "covers": _balance_covers(db, user, per, ticked)}


def _status_card(made: Mapping[str, Any], body: Mapping[str, Any], task_ids: list[str]) -> dict:
    """The send's ``reply_status`` card: each reply's delivery as it stands now."""
    rows = []
    for line in body.get("results") or []:
        error = line.get("error") or {}
        if not line.get("ok"):
            status = "failed"
        elif line.get("kind") == "queued":
            status = "queued"
        elif line.get("status") == "success":
            status = "published"
        elif line.get("status") == "failed":
            status = "failed"
        else:
            status = "publishing"
        rows.append({
            "reply_to": line.get("reply_to"),
            "post_id": line.get("post_id"),
            # The queued reply's ``scheduled_posts`` row: the card cancels it there.
            "scheduled_post_id": line.get("scheduled_post_id"),
            "status": status,
            "at": line.get("scheduled_at") if status == "queued" else None,
            "url": line.get("permalink"),
            "code": error.get("code") if error else None,
        })
    return {
        "kind": "reply_status",
        "offer_id": made.get("offer_id"),
        "connection_id": made.get("connection_id"),
        "connection_ids": [made["connection_id"]] if made.get("connection_id") else [],
        "account": made.get("account"),
        "credits": body.get("credits") or 0,
        "task_ids": task_ids,
        "replies": rows,
    }


def _celery_ids(db: Session, body: Mapping[str, Any]) -> list[str]:
    """What ``GET /api/publish-tasks/status`` polls: the sent replies' Celery ids."""
    from app.models.publish_task import PublishTask

    ids = [UUID(str(line["task_id"])) for line in body.get("results") or [] if line.get("task_id")]
    if not ids:
        return []
    rows = db.query(PublishTask).filter(PublishTask.id.in_(ids)).all()
    return [row.celery_task_id for row in rows if row.celery_task_id]


def _burn(token: Optional[str]) -> None:
    """Spend an offer's own token so nothing else can (best effort)."""
    if not token:
        return
    from app.mcp import confirm_store

    try:
        confirm_store.consume(token)
    except Exception:  # noqa: BLE001 — a lapsed Redis key is already gone
        logger.info("[STUDIO:replies] offer token already gone")


def confirm(
    db: Session, user: User, offers: Any, offer_id: Optional[str],
    selected: Sequence[Mapping[str, Any]], *, now: Optional[datetime] = None,
) -> dict:
    """The card's Send click (module docstring).

    Returns ``{"code", "cards", "offers"}`` — ``code`` what happened (``sent``,
    ``refreshed``, ``offer_expired``, ``offer_spent``), ``cards`` the reply's cards,
    ``offers`` the chat's offers to store — plus ``account``, ``sent``, ``queued``,
    ``failed``, ``credits`` and, refreshed, ``reason`` (the card's ``code``).

    The click re-plans, which makes a draft again when its comment's was deleted
    since the offer (a Cancel in another chat, an AI app's plan): it fires once
    the click is done, if it is still there (:func:`_capture_kept`)."""
    created: list = []
    try:
        return _confirm(db, user, offers, offer_id, selected, created, _now(now))
    finally:
        _capture_kept(db, user, created)


def _confirm(db: Session, user: User, offers: Any, offer_id: Optional[str],
             selected: Sequence[Mapping[str, Any]], created: list, now: datetime) -> dict:
    from app.models.social_connection import SocialConnection

    made = (offers or {}).get(offer_id) if isinstance(offers, Mapping) and offer_id else None
    if not isinstance(made, Mapping):
        return {"code": "offer_spent", "cards": [failure_card("offer_spent", offer_id)], "offers": keep(offers, now=now)}
    if _expired(made, now):
        return {"code": "offer_expired", "cards": [failure_card("offer_expired", offer_id)],
                "offers": keep(offers, now=now)}
    from app.services.plan_limits import paused_connection_ids

    conn = db.get(SocialConnection, UUID(str(made.get("connection_id"))))
    if conn is None or conn.user_id != user.id or conn.id in paused_connection_ids(db, user.id):
        return {"code": "offer_spent", "cards": [failure_card("offer_spent", offer_id)],
                "offers": keep(offers, drop=[offer_id], now=now)}

    def refresh(code: str, **kw) -> dict:
        fresh = _refreshed(db, user, conn, made, code=code, now=now, **kw)
        _burn(made.get("token"))
        out = {"code": "refreshed", "reason": code, "account": made.get("account"),
               "cards": [card(fresh)], "offers": keep(offers, [fresh], drop=[offer_id], now=now)}
        if code == "credit_limit" and kw.get("texts"):
            out.update(_covered(db, user, made, len(kw["texts"])))
        return out

    open_refs = {r.get("reply_to") for r in made.get("replies") or [] if not r.get("answered")}
    texts: dict[str, str] = {}
    for item in selected:
        ref, text = str(item.get("reply_to") or ""), str(item.get("text") or "").strip()
        if ref not in open_refs or ref in texts or not text:
            return refresh("changed")
        texts[ref] = text
    if not texts:
        return refresh("changed")
    # Rule 4 again, on the click: the ids came back from the browser.
    for ref in texts:
        code = rule4_issue(db, user, ref, conn.id)
        if code:
            return refresh(code, texts=texts)
    items = [{"reply_to": ref, "text": text} for ref, text in texts.items()]
    body = _plan(db, user, conn, items, created)
    if "error" in body:
        return refresh(_issue(body["error"]) or "failed", texts=texts)
    lines = {line.get("reply_to"): line for line in body.get("items") or []}
    refused = [line for line in lines.values() if not line.get("will_send")]
    if refused:
        issues = [_issue(line.get("error") or {}) or "failed" for line in refused]
        first = next((i for i in issues if i not in _FIXABLE_ISSUES), issues[0])
        return refresh(first, lines=lines, texts=texts, token=body.get("confirmation_token"))
    expected = round(float(made.get("credits_per_reply") or 0) * len(texts), 2)
    total = round(float((body.get("cost") or {}).get("credits_total") or 0), 2)
    if total != expected or not body.get("confirmation_token"):
        return refresh("changed", lines=lines, texts=texts, token=body.get("confirmation_token"))
    # The whole batch, not one delivery at a time as each item's preflight did.
    from app.services.plan_limits import LimitExceeded
    from app.services.publish_credits import require_publish_credits

    try:
        require_publish_credits(db, user, prices=[_reply_price(db, user, conn.platform)] * len(texts))
    except LimitExceeded as exc:
        return refresh("trial_limit" if exc.code == "trial_limit" else "credit_limit", lines=lines, texts=texts, token=body.get("confirmation_token"))

    from app.mcp.errors import error_body
    from app.mcp.reply_send_ops import run_send

    try:
        sent = run_send(_principal(user), {"confirmation_token": body["confirmation_token"], "idempotency_key": None})
    except _refusals() as exc:
        db.expire_all()
        return refresh(_issue(error_body(exc)) or "failed", lines=lines, texts=texts)
    db.expire_all()
    sent.pop("_pending", None)
    _burn(made.get("token"))
    # The comments the click left unticked: their drafts go, as on Cancel.
    _delete_drafts(db, user, [r for r in made.get("replies") or [] if r.get("reply_to") not in texts])
    status = _status_card(made, sent, _celery_ids(db, sent))
    return {
        "code": "sent", "account": made.get("account"), "cards": [status],
        "sent": int(sent.get("sent") or 0), "queued": int(sent.get("queued") or 0),
        "failed": int(sent.get("failed") or 0), "credits": sent.get("credits") or 0,
        "offers": keep(offers, drop=[offer_id], now=now),
    }


# --------------------------------------------------------------------------- #
# Cancel
# --------------------------------------------------------------------------- #
def _delete_drafts(db: Session, user: User, replies: Iterable[Mapping[str, Any]]) -> int:
    """Delete the offer's drafts that are still unsent drafts answering their
    comment; a draft dispatched or queued since is left alone.

    Checked under the post's row lock (``posts/locking.lock_post``), held through
    ``delete_post``'s commit: two chats share one reply draft (its key is the
    comment's), and the queue path (``reply_send_ops._queue``) locks the same row
    before its ``scheduled_posts`` insert — so a send from another chat either
    lands first and is seen here, or waits for the delete. Every caller comes
    with a clean session (reads only), so a skip's rollback releases the lock and
    loses nothing."""
    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services import posts as posts_service
    from app.services.posts.locking import lock_post

    deleted = 0
    for reply in replies:
        post_id, ref = reply.get("post_id"), reply.get("reply_to")
        if not post_id or not ref:
            continue
        try:
            pid = UUID(str(post_id))
        except ValueError:
            continue
        if not lock_post(db, user.id, pid):
            db.rollback()
            continue
        post = db.query(Post).filter(Post.id == pid, Post.user_id == user.id).populate_existing().first()
        if (post is None or post.status != "draft" or post.reply_to_platform_post_id != str(ref)
                or db.query(PublishTask.id).filter(PublishTask.post_id == pid).first() is not None
                or db.query(ScheduledPost.id).filter(ScheduledPost.post_id == pid).first() is not None):
            db.rollback()
            continue
        try:
            posts_service.delete_post(db, user, pid)
            deleted += 1
        except _refusals():
            db.rollback()
    return deleted


def dismissed_log(log: Any, offer_id: str) -> Optional[list]:
    """The chat's card log with the ``reply_offer`` card of ``offer_id`` marked
    ``dismissed``, or None when the chat holds no such card."""
    found = False
    out = []
    for entry in log or []:
        if not isinstance(entry, Mapping):
            out.append(entry)
            continue
        cards = []
        for item in entry.get("cards") or []:
            if isinstance(item, Mapping) and item.get("kind") == "reply_offer" and item.get("offer_id") == offer_id:
                item = {**item, "dismissed": True}
                found = True
            cards.append(item)
        out.append({**entry, "cards": cards})
    return out if found else None


def dismiss(db: Session, user: User, offers: Any, offer_id: str, *, now: Optional[datetime] = None) -> tuple[int, dict]:
    """``(deleted, offers)``: the Cancel on ``offer_id`` — its unsent drafts
    deleted, its token spent, the offer gone from the chat's store."""
    made = (offers or {}).get(offer_id) if isinstance(offers, Mapping) else None
    deleted = 0
    if isinstance(made, Mapping):
        deleted = _delete_drafts(db, user, made.get("replies") or [])
        _burn(made.get("token"))
    return deleted, keep(offers, drop=[offer_id], now=now)


__all__ = [
    "MAX_PER_CARD",
    "OFFER_TTL_SECONDS",
    "REPLY_OFFER_KEY",
    "TURN_REPLIES_KEY",
    "card",
    "confirm",
    "dismiss",
    "dismissed_log",
    "failure_card",
    "keep",
    "offer",
    "rule4_issue",
]
