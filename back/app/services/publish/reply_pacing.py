"""How often one account (X, Threads, Bluesky) may REPLY — the per-account reply pace.

Replies have their own lane: a reply neither consumes
the post budget in ``pacing.py`` nor is refused by it, and a post never moves
a verdict here. Two rules, the same shape as that module's, measured over the
same instants narrowed to the deliveries whose post carries a reply target
(``pacing.Instant.is_reply``) — a hard block with no override:

* **at least ``mcp_account_reply_min_gap_seconds`` (60) between any two
  replies** — ``replying_too_often``;
* **at most ``mcp_account_reply_daily_cap`` (50) in any rolling 24 hours** —
  ``reply_daily_limit``. The code is REUSED, not renamed: what changed is its
  meaning (10 → 50, a pace refusal rather than a preflight issue), so an agent
  that already handles it keeps handling it.

For a reply the remedy is **wait**, never reschedule: both refusals carry
``next_allowed_at`` and there is no override.

**Two questions, two functions, and they are not interchangeable.**
:func:`check_reply_pace` asks *when may this account reply* — a forward search
for the earliest free slot, which is what a preflight or a batch proposal needs
and which therefore counts rows queued in the FUTURE. :func:`reply_send_floor`
asks *may this account reply right now* — a backward-only look, for the gate
immediately before the platform call (``tasks/publisher/reply_gate.py``). Using
the forward search at send time is what stalled every multi-reply batch on
2026-09-20; that function's docstring has the mechanism.

**The duplicate-text rule is not split.** ``check_reply_pace`` scans the whole
timeline for the same copy, posts included, and raises the same
``duplicate_content`` ``pacing.check_account_pace`` does — X judges the
timeline and not the category.

**What counts is every Postory reply to the account**, web app or AI app
alike; only the AI-app surface is refused. Nothing here raises an MCP error or
knows the wire: ``mcp/pace_ops.py`` maps :class:`pacing.PaceRefused` onto the
tool vocabulary. The decisive check runs under ``locks.account_pace_lock``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from app.services.publish import pacing
from app.services.publish.pacing import DAY, Instant, PaceRefused, PaceVerdict

#: ``pacing``'s own codes in the reply lane's vocabulary. ``duplicate_content``
#: is deliberately absent — it is the same rule over the same timeline, so it
#: keeps the same code.
_CODES = {
    "posting_too_often": "replying_too_often",
    "daily_post_limit": "reply_daily_limit",
}

#: ``{name}`` is the platform's ("X", "Threads", "Bluesky").
_RISK = "{name} can restrict or ban accounts that reply this often"
_NAMES = {"x": "X", "threads": "Threads", "bluesky": "Bluesky", "linkedin": "LinkedIn"}


def reply_min_gap() -> timedelta:
    """The floor between two replies on one account, read live."""
    from app.config import settings

    return timedelta(seconds=int(settings.mcp_account_reply_min_gap_seconds))


def reply_daily_cap() -> int:
    """Replies one account may take in any rolling 24 hours, read live."""
    from app.config import settings

    return int(settings.mcp_account_reply_daily_cap)


#: The batch cadence AND the pace floor, one number in one unit: what a reply
#: batch stamps its queued rows apart is exactly what :func:`check_reply_pace`
#: refuses inside, so it is derived from the setting rather than repeated as a
#: second literal. Read once at import; anything that must follow a setting
#: moved at runtime calls :func:`reply_min_gap` instead.
REPLY_SPACING = reply_min_gap()


@dataclass(frozen=True)
class ReplyPaceVerdict(PaceVerdict):
    """A passing reply check — ``posts_in_window`` counts REPLIES.

    A distinct type so ``mcp/pace_ops.cost_fields`` can add the reply lane's
    keys for a reply delivery and leave an ordinary post's ``cost`` block
    byte-identical to what it was before the lanes split.
    """


def is_reply(instant: Instant) -> bool:
    """The reply lane — the mirror of ``pacing.is_post``."""
    return instant.is_reply


def reply_instant(at: datetime, post_id, text: str = "", delivered: bool = False) -> Instant:
    """A reply this batch has not committed yet, for ``check_reply_pace``'s ``extra``.

    The check counts only instants whose ``is_reply`` is set, so a caller that
    builds a bare ``pacing.Instant`` silently drops its own siblings out of the
    60-second floor. Build them with this.
    """
    return Instant(_utc(at), post_id, text, delivered, True)


def _utc(value: datetime) -> datetime:
    # The same normalizer as ``pacing._utc``; kept local so this module reaches
    # for nothing private of its sibling's.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _message(
    code: str, handle: Optional[str], gap: timedelta, cap: int, slot: datetime,
    platform: Optional[str] = "x",
) -> str:
    name = _NAMES.get(platform or "x", (platform or "").title())
    risk = _RISK.format(name=name)
    who = f"@{handle}" if handle else f"This {name} account"
    when = slot.astimezone(timezone.utc).isoformat()
    seconds = int(gap.total_seconds())
    if code == "duplicate_content":
        return (
            f"{who} already has a Postory post with the same text within 24 hours. "
            f"{name} treats repeated identical posts as spam and can restrict or ban the "
            f"account. Change the text, or send it at {when} or later."
        )
    if code == "replying_too_often":
        return (
            f"{who} already has a Postory reply less than {seconds} seconds from "
            f"that time. {risk}, so AI apps keep replies on one account at least "
            f"{seconds} seconds apart. Wait until {when} and send it then."
        )
    return (
        f"{who} would have more than {cap} Postory replies in 24 hours. {risk}, so "
        f"AI apps may reply at most {cap} times per account in any 24 hours. The "
        f"next free slot is {when}."
    )


def check_reply_pace(
    db,
    connection,
    at: datetime,
    *,
    texts: Sequence[str] = (),
    exclude_post_id=None,
    extra: Sequence[Instant] = (),
) -> ReplyPaceVerdict:
    """Raise :class:`pacing.PaceRefused` unless ``connection`` may REPLY at ``at``.

    **The forward, PREFLIGHT-side search — never the send-time check.** Like
    :func:`pacing.check_account_pace` it hunts the earliest free slot over a
    lookahead window, so a reply queued in the future is one of the instants it
    paces against. That is right when the question is "when may this go out",
    and wrong when the question is "may this go out now": at send time use
    :func:`reply_send_floor` instead.

    The same contract as :func:`pacing.check_account_pace`, over the reply
    lane. ``texts`` is the candidate's copy — its duplicate scan reads the
    account's whole timeline, replies and posts alike. ``extra`` are replies
    this batch has not committed yet; build them with :func:`reply_instant` or
    they do not count.

    **``exclude_post_id`` drops that post's own undelivered rows**, which is
    what lets a worker re-check a row it is about to send: a pending scheduled
    row counts at its ``scheduled_at`` and a pending direct row at its
    ``created_at``, both already past, so without this an on-time job would
    defer against itself forever.
    """
    at = _utc(at)
    gap, cap = reply_min_gap(), reply_daily_cap()
    text = pacing.normalize_text(texts)
    extra = [
        Instant(_utc(i.at), i.post_id, i.text, i.delivered, i.is_reply) for i in extra
    ]

    def load(end: datetime) -> list[Instant]:
        rows = pacing.account_delivery_instants(
            db, connection.id, at - DAY, end, exclude_post_id=exclude_post_id
        )
        return rows + extra

    first, slot, instants = pacing.earliest(load, at, text, gap, cap, counts=is_reply)
    if first is not None:
        code = _CODES.get(first, first)
        raise PaceRefused(
            code,
            _message(
                code, connection.platform_username, gap, cap, slot,
                getattr(connection, "platform", "x"),
            ),
            slot,
        )
    counted = [i for i in instants if is_reply(i)]
    replies = max(posts for _start, posts in pacing.window_counts(counted, at)) + 1
    candidate = reply_instant(at, None)
    _none, after, _rows = pacing.earliest(
        lambda end: load(end) + [candidate], at, "", gap, cap, counts=is_reply
    )
    return ReplyPaceVerdict(posts_in_window=replies, next_allowed_at=after)


def reply_send_floor(
    db, connection, at: datetime, *, exclude_post_id=None
) -> Optional[datetime]:
    """``None`` if ``connection`` may reply AT ``at``, else the instant it may.

    **Backward-looking, and that is the whole of it.** The window ends at
    ``at``: only replies already stamped at or before ``at`` are counted, so a
    sibling queued for later — the rest of the batch this row belongs to — is
    invisible here. :func:`check_reply_pace` deliberately counts those siblings,
    which is correct for a preflight and a treadmill at send time (the gate's
    docstring in ``tasks/publisher/reply_gate.py`` has the 2026-09-20 incident).

    Both of the lane's rules, and no third one: the 60-second gap against the
    most recent counted reply, then the rolling-24-hour cap, whose cure is the
    oldest counted reply rolling off. **No duplicate-text scan** — its remedy is
    to change the copy, which no amount of waiting at this point can do, and the
    gate's docstring says why it must not run one.

    ``exclude_post_id`` drops that post's own undelivered rows, exactly as it
    does next door: the row being published counts at a ``scheduled_at`` /
    ``created_at`` already in the past, so without it every on-time reply defers
    against itself forever.
    """
    at = _utc(at)
    instants = pacing.account_delivery_instants(
        db, connection.id, at - DAY, at, exclude_post_id=exclude_post_id
    )
    counted = [_utc(i.at) for i in instants if is_reply(i)]
    if not counted:
        return None
    gap = reply_min_gap()
    last = max(counted)
    if last + gap > at:
        return last + gap
    if len(counted) >= reply_daily_cap():
        return min(counted) + DAY
    return None


__all__ = [
    "REPLY_SPACING",
    "ReplyPaceVerdict",
    "check_reply_pace",
    "is_reply",
    "reply_daily_cap",
    "reply_instant",
    "reply_min_gap",
    "reply_send_floor",
]
