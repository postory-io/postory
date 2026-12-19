"""Where a save to drafts put the post, and "on one of my accounts".

"Make it more upbeat and save it as a draft on one of my accounts" saved the post on no
account while the reply said "Saved it as a draft on one of your accounts"; on a LinkedIn
post with no LinkedIn account connected it said a bare "Saved to drafts!". The manage
planner reads "one of my accounts" into ``ManageOperation.any_account`` (its quote the
user's words); :func:`any_account_pick` puts the post on the one account that
fits, or asks which. Every save's reply line and fact (:func:`saved_where`) come from the
accounts the saved draft is on — the save's own result — never from the request's words:
on no account, the line says so and why.
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from app.agents.graph.pipeline.destination_account import _handle
from app.agents.shared.connected_accounts import connected_accounts
from app.agents.shared.networks import canonical_platform, network_name

logger = logging.getLogger(__name__)

#: Where a post on no account gets one (the board card's account picker).
_PICK = "pick it in Edit & Schedule on the post's card"


def _board_post(state: Any, op: Any) -> Optional[dict]:
    post_id = str(getattr(op, "post_id", "") or "")
    return next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == post_id), None)


def _accounts(state: Any) -> list[dict]:
    return [{"id": str(a.get("id")), "network": canonical_platform(a.get("platform")), "username": a.get("username")}
            for a in connected_accounts(state) if a.get("id")]


def any_account_pick(state: Any, op: Any) -> Optional[tuple[list[dict], Optional[dict]]]:
    """"Save it on one of my accounts" naming none: ``(accounts, None)`` to save on — ``[]`` keeps the
    post's own account, or none when nothing fits (its line says why) — or ``([], ask)`` when several
    fit. The fitting accounts: the user's on the network the post was written for, else all of theirs.
    None when the op does not ask it (``any_account`` false, or its quote not the user's words)."""
    from app.agents.shared.turn_quotes import quoted_this_turn, remember_asked_request
    from app.services.studio_drafts import card_connection_id

    if not getattr(op, "any_account", False) or not quoted_this_turn(
            state, getattr(op, "accounts_quote", ""), brief_ok=True, asked_ok=True):
        return None
    post = _board_post(state, op)
    if post is None or card_connection_id(state, post):
        return [], None  # text, or a post already on an account: it stays there, its line names it
    network = canonical_platform(post.get("content_platform"))
    fits = [a for a in _accounts(state) if not network or a["network"] == network]
    if len(fits) <= 1:
        return fits, None
    remember_asked_request(state)  # the answer ("the X one") may quote the request
    handles = ", ".join(_handle(a["username"], a["network"]) if network
                        else f"{_handle(a['username'], a['network'])} ({network_name(a['network'])})"
                        for a in fits)
    mine = f"{network_name(network)} " if network else ""
    return [], {"success": False, "ask": True, "accounts": handles,
                "error": f"you have {len(fits)} {mine}accounts ({handles}) — say which one the draft is for."}


def saved_where(state: Any, post: Optional[dict], ids: Sequence[str]) -> tuple[str, list[str]]:
    """The reply's line for a saved draft and the accounts it is on (``"X @alice"``) from ``ids``, the
    accounts the save put it on: each named; none — on no account, and why (no account connected on the
    network it was written for, none at all, or none picked)."""
    by_id = {a["id"]: a for a in _accounts(state)}
    on = [by_id[str(i)] for i in ids if str(i) in by_id]
    if on:
        named = [f"your {network_name(a['network'])} account {_handle(a['username'], a['network'])}".rstrip() for a in on]
        line = f"It is on {', '.join(named[:-1]) + ' and ' if len(named) > 1 else ''}{named[-1]}."
        if over := _over_free_x(post, [a["id"] for a in on if a["network"] == "x"]):
            line += f" {over}"
        return line, [f"{network_name(a['network'])} {_handle(a['username'], a['network'])}".rstrip() for a in on]
    if ids:
        return "", []  # on accounts no longer connected: nothing to name, nothing hidden
    network = canonical_platform((post or {}).get("content_platform"))
    if network and not any(a["network"] == network for a in by_id.values()):
        return (f"You have no {network_name(network)} account connected, so it is a draft on no account — "
                f"connect one on the Channels page, then {_PICK}."), []
    if not by_id:
        return f"You have no account connected, so it is a draft on no account — connect one on the Channels page, then {_PICK}.", []
    return f"It is a draft on no account — {_PICK}, or name the account and I'll put it there.", []


def _over_free_x(post: Optional[dict], x_ids: Sequence[str]) -> str:
    """The note when the draft lands on a free X account and a part of it is past X's 280 (
    a 619-char card saved "on one of my accounts" went on the free X one unsaid). The
    tier is the account's own (``post_length.account_limit``); a read that fails says nothing."""
    from app.services.post_length import X_FREE_LIMIT, account_limit, post_length

    parts = [t for t in ((post or {}).get("parts") or [(post or {}).get("post") or (post or {}).get("content") or ""]) if t]
    if not x_ids or not any(post_length("x", text) > X_FREE_LIMIT for text in parts):
        return ""
    from uuid import UUID

    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    db = SessionLocal()
    try:
        rows = db.query(SocialConnection).filter(SocialConnection.id.in_([UUID(str(i)) for i in x_ids])).all()
        free = any(account_limit("x", r.verified_type, r.subscription_type) == X_FREE_LIMIT for r in rows)
    except Exception:
        logger.exception("[AGENT] X tier read failed for a saved draft")
        return ""
    finally:
        db.close()
    if not free:
        return ""
    return (f"A free X account publishes up to {X_FREE_LIMIT} characters per post and this one is longer: "
            "fit it on the card, or X Premium publishes it as is.")


def saved_fact(state: Any, op: Any, result: dict) -> dict:
    """One save for the reply's facts: the post's board number (none: text the user gave) and the
    accounts its draft is on (``[]``: no account)."""
    ids = [str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, dict)]
    post_id = str(getattr(op, "post_id", "") or "")
    fact: dict[str, Any] = {"post": ids.index(post_id) + 1} if post_id in ids else {"text": True}
    return {**fact, "accounts": list(result.get("saved_on") or []), "on_no_account": not result.get("connection_ids")}


def account_question(plan: Any, ops: Sequence[Any]) -> bool:
    """The planner's "which account?" (``needs_account``) beside saves that each have their post (
    "Which account should I save it to?" for "on one of my accounts" read as a second, failed post —
    "the other couldn't be saved"): the account is code's to pick or ask (:func:`any_account_pick`),
    never a failure. A "which post?" (``needs_selection``) is never this: it is asked."""
    return plan.error_code == "needs_account" and plan.error_action in ("", "save_to_drafts") and bool(ops) \
        and all(op.action == "save_to_drafts" and op.post_id for op in ops)


__all__ = ["account_question", "any_account_pick", "saved_fact", "saved_where"]
