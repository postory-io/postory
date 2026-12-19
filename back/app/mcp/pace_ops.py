"""The per-account posting pace, in the MCP tools' vocabulary.

``services/publish/pacing.py`` owns the post rules and
``services/publish/reply_pacing.py`` the reply ones; this module is the thin
half the publish tools call — it turns a :class:`PaceRefused` into the
refusal an agent reads (with ``next_allowed_at``), and builds the ``cost`` keys a
preflight shows. Split out because ``publish_ops.py`` sits at the 500-line cap.

Where it runs (the order is the point):

* ``run_preflight`` — before a token is minted, so the user is never asked to
  approve a post the account cannot take;
* ``run_publish`` — once as a pre-check before ``verify_token``, so a refusal
  never burns the user's approval, and once more under ``account_pace_lock``,
  right before the insert, which is what decides;
* ``schedule_ops.schedule_one`` — under ``account_pace_lock`` before the
  insert; a ``bulk_deliveries`` batch also checks each item first with its
  earlier items counted (``extra``).

**Which lane a delivery is on is decided here, once** —
:func:`require_pace_for` reads the post's reply target and sends it to the
post pace or the reply pace. A path that can carry a reply draft and calls
:func:`require_pace` directly is paced by nothing at all, because the post
pace no longer counts replies.
"""

from __future__ import annotations

from datetime import datetime
from typing import NoReturn, Optional, Sequence

from app.mcp.common import iso
from app.mcp.errors import McpFailure, RateLimited
from app.services.publish import pacing, reply_pacing

_HINTS = {
    "posting_too_often": (
        "It may go at or after next_allowed_at: schedule it then, or at a later "
        "time the user picks. There is no override."
    ),
    "daily_post_limit": (
        "It may go at or after next_allowed_at: schedule it then, or at a later "
        "time the user picks. There is no override."
    ),
    "duplicate_content": (
        "Change the text, or schedule it at or after next_allowed_at. "
        "allow_republish does not override this."
    ),
    "replying_too_often": (
        "Approved batches use the next free reply slot; otherwise retry at "
        "next_allowed_at. There is no override."
    ),
    "reply_daily_limit": (
        "The daily reply cap requires waiting. Preview and approve again at "
        "next_allowed_at; batches are not automatically deferred to another day."
    ),
}


def draft_texts(post, target) -> list[str]:
    """The copy this post sends to ``target`` — for the pre-checks, which run
    before the preflight has resolved the parts."""
    from app.services.post_variants import effective_post_parts

    return effective_post_parts(post, target)


def pf_texts(pf) -> list[str]:
    """The copy a preflight resolved (what the confirmation fingerprints)."""
    return [text for text, _media in pf.resolved_parts]


def _refuse(exc: pacing.PaceRefused, target) -> NoReturn:
    """Turn a pace refusal into the one an agent reads. Both lanes, one shape."""
    # Pace refusals are recorded as rate limits in the audit trail; a
    # duplicate is a content refusal, not a rate.
    cls = McpFailure if exc.code == "duplicate_content" else RateLimited
    message = exc.message
    if exc.code == "replying_too_often":
        seconds = int(reply_pacing.reply_min_gap().total_seconds())
        message = ("This account's reply slot is busy. Postory keeps replies "
                   f"at least {seconds} seconds apart.")
    elif exc.code == "reply_daily_limit":
        message = "This account has reached its rolling daily reply limit."
    raise cls(
        message,
        code=exc.code,
        next_allowed_at=iso(exc.next_allowed_at),
        connection_id=str(target.id),
        hint=_HINTS.get(exc.code),
    ) from exc


def require_pace(
    db,
    target,
    at: datetime,
    *,
    texts: Sequence[str],
    exclude_post_id=None,
    extra: Sequence[pacing.Instant] = (),
) -> pacing.PaceVerdict:
    """Pass, or raise the refusal — the POST lane. Never overridable.

    Reply instants do not move this verdict any more: a delivery that can be a
    reply goes through :func:`require_pace_for`.
    """
    try:
        return pacing.check_account_pace(
            db, target, at, texts=texts, exclude_post_id=exclude_post_id, extra=extra
        )
    except pacing.PaceRefused as exc:
        _refuse(exc, target)


def require_reply_pace(
    db,
    target,
    at: datetime,
    *,
    texts: Sequence[str],
    exclude_post_id=None,
    extra: Sequence[pacing.Instant] = (),
) -> reply_pacing.ReplyPaceVerdict:
    """Pass, or raise the refusal — the REPLY lane. Never overridable.

    ``extra`` are the batch's own uncommitted replies; build them with
    ``reply_pacing.reply_instant`` or they do not count.
    """
    try:
        return reply_pacing.check_reply_pace(
            db, target, at, texts=texts, exclude_post_id=exclude_post_id, extra=extra
        )
    except pacing.PaceRefused as exc:
        _refuse(exc, target)


def require_pace_for(
    db,
    target,
    at: datetime,
    *,
    post,
    texts: Sequence[str],
    exclude_post_id=None,
    extra: Sequence[pacing.Instant] = (),
) -> pacing.PaceVerdict:
    """Pace ``post`` on the lane it belongs to. Never overridable.

    A post carrying a reply target is held to the reply floor and reply cap;
    anything else to the post gap and post cap. Every publish or schedule path
    that can be handed a reply draft calls this rather than
    :func:`require_pace` — the post pace no longer counts replies, so such a
    draft would otherwise be paced by nothing.
    """
    if getattr(post, "reply_to_platform_post_id", None):
        return require_reply_pace(
            db, target, at, texts=texts, exclude_post_id=exclude_post_id, extra=extra
        )
    return require_pace(
        db, target, at, texts=texts, exclude_post_id=exclude_post_id, extra=extra
    )


def pace_for(
    caller,
    db,
    target,
    at: datetime,
    *,
    post,
    texts: Sequence[str],
    exclude_post_id=None,
    extra: Sequence[pacing.Instant] = (),
) -> tuple[Optional[pacing.PaceVerdict], Optional[dict]]:
    """:func:`require_pace_for` by who asks: ``(verdict, None)`` on a pass.

    An AI app (MCP, API) is refused as before, never overridable. The user in
    Postory itself (``caller.in_app``: a Studio chat — their own click, or a
    time they wrote) is WARNED instead, the web's rule
    (``publish/schedule_when.pace_warning``, plan decision 3.2): ``(None,
    warning)`` with ``connection_id``, ``code``, ``next_allowed_at`` and, when a
    post on the same lane went out (or is queued) in the gap before ``at``,
    ``minutes_ago`` — how long before ``at`` it was.
    """
    try:
        verdict = require_pace_for(
            db, target, at, post=post, texts=texts, exclude_post_id=exclude_post_id, extra=extra
        )
    except McpFailure as exc:
        if not getattr(caller, "in_app", False) or exc.code not in _HINTS:
            raise
        return None, {
            "connection_id": str(target.id),
            "code": exc.code,
            "next_allowed_at": exc.fields.get("next_allowed_at"),
            "minutes_ago": _minutes_since_last(db, target, at, post),
        }
    return verdict, None


def _minutes_since_last(db, target, at: datetime, post) -> Optional[int]:
    """Minutes from the latest post on ``post``'s lane inside the gap before
    ``at`` to ``at``; None when the clash is a later post (or a duplicate)."""
    reply = bool(getattr(post, "reply_to_platform_post_id", None))
    gap = reply_pacing.reply_min_gap() if reply else pacing.min_gap()
    rows = pacing.account_delivery_instants(db, target.id, at - gap, at, exclude_post_id=post.id)
    before = [i.at for i in rows if i.is_reply == reply and i.at <= at]
    if not before:
        return None
    return int((at - max(before)).total_seconds() // 60)


def _already(verdict: pacing.PaceVerdict) -> int:
    """The verdict's window count without the candidate it includes."""
    return max(verdict.posts_in_window - 1, 0)


def cost_fields(verdict: Optional[pacing.PaceVerdict]) -> dict:
    """The ``cost`` block's pace keys (replacing the old per-user publish count).

    A REPLY verdict adds the reply lane's two keys; anything else — a post
    verdict or none at all — returns exactly the three keys it always did, so
    an ordinary post's ``cost`` block is byte-identical to before the split.

    ``account_posts_in_24h`` (and ``account_replies_in_24h``) are the posts
    (replies) ALREADY on the account in the busiest 24-hour window around the
    candidate's time — the one being previewed NOT counted, so an idle account
    reads 0. The verdict's ``posts_in_window`` counts the candidate (it is what
    the cap is measured against, and the refusal stays on that); a model reads
    the key literally, and "1 post in 24 h" for an account idle for weeks told
    users they had already posted.

    On a reply ``account_posts_in_24h`` is ``None`` on purpose: a reply is not
    on the post budget, so this check read no post count and there is none to
    report. (Assumption, P1: the plan fixed the two new keys and the post
    block's bytes; it did not say what the post keys say on a reply.)
    """
    if not isinstance(verdict, reply_pacing.ReplyPaceVerdict):
        return {
            "account_posts_in_24h": _already(verdict) if verdict else None,
            "account_daily_cap": pacing.daily_cap(),
            "next_allowed_at": iso(verdict.next_allowed_at) if verdict else None,
        }
    return {
        "account_posts_in_24h": None,
        "account_daily_cap": pacing.daily_cap(),
        "next_allowed_at": iso(verdict.next_allowed_at),
        "account_replies_in_24h": _already(verdict),
        "account_reply_daily_cap": reply_pacing.reply_daily_cap(),
    }


__all__ = [
    "cost_fields",
    "draft_texts",
    "pace_for",
    "pf_texts",
    "require_pace",
    "require_pace_for",
    "require_reply_pace",
]
