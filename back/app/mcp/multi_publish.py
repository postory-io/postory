"""The publish-now handshake for a draft with several accounts.

One draft can be for X, Threads, Bluesky and LinkedIn at once (``draft_accounts``); each
account still gets its own delivery, its own preflight, its own pace and its
own token, bound to post + account + kind exactly as a one-account draft's
(``publish_ops.verify_token`` is unchanged). This module is the two places the
handshake has to know a draft can have more than one account:

* :func:`preflight_all` — ``preflight_publish`` on such a draft with no
  ``connection_id`` answers ``{"deliveries": [...], "all_ok": ...}``: one
  ``publish_ops.preflight_body`` per account (the body a one-account draft
  gets, plus ``connection_id`` and ``label``). One account's refusal (its pace,
  a queued schedule, a delivery in flight) is that entry's ``ok: false`` with
  the refusal's ``code``/``message``/``next_allowed_at``; it never fails the
  others;
* :func:`token_account` — ``publish_draft`` with no ``connection_id`` acts on
  the account the confirmation token was minted for, read WITHOUT consuming it
  (``confirm_store.peek``). Before this a missing ``connection_id`` meant the
  primary, so the second account's token was consumed and then refused as a
  mismatch: the user's approval burnt.

Scheduling such a draft takes no token: ``schedule_draft`` queues every
account in one call (``bulk_delivery_ops.schedule_draft_accounts``).

Split from ``publish_ops`` (at its 500-line cap) on that seam; it imports
``publish_ops`` inside functions, which imports this module back the same way.
"""

from __future__ import annotations

from typing import Callable, Optional
from uuid import UUID


def preflight_all(db, caller, user, post) -> Optional[dict]:
    """Every account's preflight of ``post``, or None when it has one live
    account (the caller then answers as for any one-account draft)."""
    from app.mcp import draft_accounts
    from app.mcp.bulk_drafts_ops import _refusals
    from app.mcp.default_account import label_for
    from app.mcp.errors import error_body
    from app.mcp.publish_ops import preflight_body

    targets = draft_accounts.current_targets(db, post)
    if len(targets) < 2:
        return None
    deliveries = []
    for target in targets:
        head = {
            "connection_id": str(target.id),
            "label": label_for(target.platform, target.platform_username),
        }
        try:
            body = preflight_body(db, caller, user, post, target)
        except _refusals() as exc:
            # A read-only refusal; nothing of the session needs keeping.
            db.rollback()
            body = {"ok": False, **error_body(exc)}
            body.pop("connection_id", None)
        deliveries.append({**head, **body})
    draft_accounts.note(targets)
    body = {
        "post_id": str(post.id),
        "deliveries": deliveries,
        "all_ok": all(entry.get("ok") for entry in deliveries),
    }
    body.update(_summary(deliveries))
    return body


def _summary(deliveries: list) -> dict:
    """``total_credits`` (only when they cost any) and the top-level ``note`` of a several-account
    preflight: a model summed the entries itself, and with three
    approval_urls nothing said all three go to the user. Facts only (3.7).
    Nothing when no delivery is ok: there is nothing to hand over."""
    from app.mcp.publish_preview import _credits

    oks = [entry for entry in deliveries if entry.get("ok")]
    if not oks:
        return {}
    out = {}
    prices = [(entry.get("cost") or {}).get("credits_per_delivery") for entry in oks]
    prices = [price for price in prices if isinstance(price, (int, float))
              and not isinstance(price, bool)]
    priced = sum(prices) > 0
    if priced:
        out["total_credits"] = _credits(sum(prices))
    if all(entry.get("approval_status") == "not_required" for entry in oks):
        # An API key's publish: nothing to show first, nothing to wait for.
        out["note"] = ("Each ok delivery has its own confirmation_token. Call publish_draft once per "
                       "account, with that account's token.")
        out["hint_id"] = "publish_each_account"
        return out
    urls = any(entry.get("approval_url") for entry in oks)
    out["note"] = (
        "Each ok delivery has its own confirmation_token"
        + (" and its own approval_url for the user to open" if urls else "")
        + ". publish_draft is called once per account, with "
        "that account's token. The user sees every account's full text"
        + (" and total_credits" if priced else "")
        + " before a yes"
        + ("." if urls else "; end your turn and publish only after their next message says yes.")
    )
    out["hint_id"] = "publish_each_account"
    return out


def token_account(db, user, params: dict, *, replay: Optional[Callable] = None):
    """The account a publish call means: ``connection_id`` when named,
    else the one its confirmation token was minted for (same user and post),
    else — the token already spent — the one its replayed ``idempotency_key``
    delivered to; None leaves today's rule (the draft's primary).

    The token is only peeked: ``verify_token`` still checks every field and is
    what consumes it.
    """
    from app.mcp import confirm_store
    from app.mcp.errors import Unavailable

    if params.get("connection_id") is not None:
        return params["connection_id"]
    try:
        record = confirm_store.peek(params.get("confirmation_token"))
    except Unavailable:
        record = None  # `verify_token` answers the outage
    if (record and record.get("user_id") == str(user.id)
            and record.get("post_id") == str(params["post_id"])):
        try:
            return UUID(str(record.get("connection_id")))
        except ValueError:
            pass
    if replay is not None and params.get("idempotency_key"):
        row = replay(db, user.id, params["idempotency_key"])
        if row is not None and row.post_id == params["post_id"]:
            return row.social_connection_id
    return None


__all__ = ["preflight_all", "token_account"]
