"""What ``upscale_video`` DOES — recreate a video in 1080p, the DB half of
``mcp/tools_videos.upscale_video``; ``POST /api/v1/videos/upscale(/quote)`` is the same tool.

The web's "Recreate in 1080p" for an AI app: the same three upscalers, prices, worker and charge
(``services/videos/upscale``). Paid, so two calls as ``generate_video``:

* a video longer than one job takes is made in parts and joined back: the quote's ``parts`` and ``split_note`` say so
  to the user before the yes;
* :func:`quote` reads the video (a library ``asset_id``, a draft's ``media_id`` or a chat video's id, told apart by
  the row that has it), prices every upscaler on it, checks the chosen one takes it, the limits and the balance, and
  mints a chat-approved confirmation (kind :data:`KIND`) bound to the user, the grant, the video, the upscaler, the
  destination and the price;
* :func:`start` spends it after the user's yes: a retry of the same token from the same grant answers the upscale it
  made (its key derived from the token and the grant) before the token is read; another request beside it is a
  mismatch; a token of another kind is refused unburnt. Answers as ``get_video_generation`` reads.
"""

from __future__ import annotations

from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException

from app.mcp import confirm_store
from app.mcp.errors import McpFailure, Unavailable
from app.mcp.gates import require_writer
from app.mcp.image_ops import _NO_FOLDER, _balance, _sent_folder
from app.mcp.video_ops import _clip_kind, _coded, _session, _short, _too_many, rate_limited, read_row
from app.plans import FEATURE_VIDEO_EDITING
from app.services.plan_limits import plan_features, trial_caps

#: The confirmation kind: spendable by ``upscale_video`` only.
KIND = "video_upscale"
NAMESPACE_UPSCALE = uuid5(NAMESPACE_URL, "https://postory.io/mcp/upscale_video")
QUOTE_NOTE = (
    "Show the user each upscaler's price and time; call upscale_video with only the confirmation_token after an "
    "explicit yes (another upscaler: quote again with it). With split_note, first tell the user what it says."
)


def key_for(token: str, grant_id=None) -> UUID:
    from app.mcp.video_ops import key_for as video_key

    return uuid5(NAMESPACE_UPSCALE, str(video_key(token, grant_id)))


def _video_ref(db, user_id, video_id: str) -> dict:
    from app.mcp.common import parse_uuid
    from app.services.videos.upscale import MESSAGES

    clip_id = parse_uuid(video_id, "video_id")
    kind = _clip_kind(db, user_id, clip_id)
    if kind is None:
        raise McpFailure(MESSAGES["reference_unavailable"], code="reference_unavailable")
    return {"kind": kind, "id": str(clip_id)}


def _refusal(exc: HTTPException) -> McpFailure:
    from app.services.videos.upscale import MESSAGES

    code = _coded(exc)
    if code == "rate_limited":
        return rate_limited(int((getattr(exc, "fields", None) or {}).get("retry_after") or 1))
    if code == "too_many_running":
        return _too_many()
    if code == "queue_unavailable":
        return Unavailable("Postory could not start the upscale right now.")
    fields = ({k: v for k, v in exc.detail.items() if k not in ("code", "message")}
              if isinstance(exc.detail, dict) else {})
    return McpFailure(MESSAGES.get(code or "", "Postory refused this upscale."), code=code or "refused", **fields)


def quote(caller, video_id: str, upscaler: Optional[str], folder: Optional[str]) -> dict:
    """Price every upscaler on the video and mint the confirmation for ``upscaler`` (ByteDance Standard when none)."""
    from app.mcp.media_library_ops import ROOT, resolve_folder
    from app.services.videos import jobs
    from app.services.videos import upscale as ups

    db = _session()
    try:
        user = require_writer(db, caller)
        ref = _video_ref(db, user.id, video_id)
        try:
            chosen = ups.get_upscaler(upscaler)
            offer = ups.options(db, user.id, ref)
        except HTTPException as exc:
            raise _refusal(exc) from exc
        pick = next(o for o in offer["upscalers"] if o["key"] == chosen.key)
        if pick["refusal"]:
            from app.services.videos.upscale import MESSAGES

            raise McpFailure(MESSAGES[pick["refusal"]], code=pick["refusal"], max_seconds=pick["max_seconds"],
                             upscalers=offer["upscalers"])
        wait = jobs.hourly_wait(db, user.id)
        if wait is not None:
            raise rate_limited(wait)
        if jobs.open_count(db, user.id) >= jobs.RUNNING_LIMIT:
            raise _too_many()
        price = pick["price_credits"]
        plan_features.require(user, FEATURE_VIDEO_EDITING)
        trial_caps.require_video(db, user, price)
        balance = _balance(db, user)
        if balance is not None and balance < price:
            raise _short(price, balance)
        found = resolve_folder(db, user.id, folder)
        folder_id = None if found in (None, ROOT) else str(found.id)
        record = {
            "kind": KIND, "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
            "video": ref, "upscaler": chosen.key, "folder_id": folder_id, "price_credits": price,
        }
        return {
            "status": "quote", "price_credits": price, "balance_credits": balance,
            "video": offer["video"], "upscaler": {"key": chosen.key, "label": chosen.label},
            "parts": pick["parts"],
            **({"split_note": split} if (split := ups.split_note(
                chosen.label, offer["video"]["seconds"], pick["part_seconds"], pick["parts"])) else {}),
            "upscalers": offer["upscalers"], "takes_seconds": pick["expected_seconds"],
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "expires_in": confirm_store.CONFIRM_TTL_SECONDS, "approval_status": confirm_store.NEEDS_CHAT_YES,
            "note": QUOTE_NOTE, "hint_id": "upscale_quote",
        }
    finally:
        db.close()


def _expired() -> McpFailure:
    return McpFailure("This confirmation is expired or already used. Call upscale_video without a token for a new "
                      "price, and show it to the user.", code="confirmation_expired",
                      message_id="upscale_token_expired")


def _mismatch() -> McpFailure:
    return McpFailure("That confirmation was issued for a different upscale. Call upscale_video without a token for "
                      "this one.", code="confirmation_mismatch", message_id="upscale_token_mismatch")


def _same(record: dict, video_id: Optional[str], upscaler: Optional[str], folder) -> bool:
    if video_id and str((record.get("video") or {}).get("id", "")).lower() != video_id.strip().lower():
        return False
    if upscaler and record.get("upscaler") != upscaler:
        return False
    if folder is not ... and (folder is _NO_FOLDER or record.get("folder_id") != folder):
        return False
    return True


@confirm_store.one_spend_at_a_time
def start(caller, token: str, video_id: Optional[str], upscaler: Optional[str], folder: Optional[str]) -> dict:
    """Spend the confirmation: write the upscale and enqueue it. Every refusal comes before the token is consumed."""
    from app.services.videos import jobs
    from app.services.videos import upscale as ups

    db = _session()
    try:
        key = key_for(token, caller.grant_id)
        sent_folder = _sent_folder(db, caller.user_id, {"folder": folder})
        existing = jobs.by_key(db, caller.user_id, key)
        if existing is not None:
            record = confirm_store.peek(token)
            if record is not None and not _same(record, video_id, upscaler, sent_folder):
                raise _mismatch()
            return {**read_row(db, existing), "replayed": True}
        user = require_writer(db, caller)
        peeked = confirm_store.peek(token)
        if peeked is None:
            raise _expired()
        expected = {"kind": KIND, "user_id": str(user.id),
                    "grant_id": str(caller.grant_id) if caller.grant_id else None,
                    "grant_token_version": user.token_version or 0}
        if any(peeked.get(k) != v for k, v in expected.items()) or not _same(peeked, video_id, upscaler, sent_folder):
            raise _mismatch()
        if peeked.get("state") != "approved":
            raise _expired()
        try:  # the price as quoted: a clip changed since (a new length) is a new quote
            offer = ups.options(db, user.id, peeked["video"])
        except HTTPException as exc:
            raise _refusal(exc) from exc
        now = next(o for o in offer["upscalers"] if o["key"] == peeked["upscaler"])
        if now["price_credits"] != peeked["price_credits"]:
            raise McpFailure("The price of this upscale changed after the quote, so nothing was started or charged. "
                             "Call upscale_video without a token for a new price.", code="quote_changed",
                             message_id="upscale_quote_changed")
        payload = confirm_store.consume(token)
        if payload is None:
            raise _expired()
        from app.services.plan_limits.shortfall import CreditShortfall

        try:
            row, _created = ups.request_upscale(
                db, user, payload["video"], payload["upscaler"],
                folder_id=UUID(payload["folder_id"]) if payload.get("folder_id") else None,
                idempotency_key=key, source=caller.created_via)
        except CreditShortfall as exc:
            raise _short(int(exc.cost or 0), float(exc.balance or 0)) from exc
        except HTTPException as exc:
            raise _refusal(exc) from exc
        return read_row(db, row)
    finally:
        db.close()


__all__ = ["KIND", "key_for", "quote", "start"]
