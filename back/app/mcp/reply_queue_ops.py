"""Choose a reply slot without treating a daily-cap jump as mere spacing.

Only the MCP approval/queue boundary uses this forward allocation. The actual
publisher keeps its backward-only send floor ('s treadmill fix).
"""
from app.mcp import pace_ops
from app.mcp.errors import RateLimited
from app.services.publish import pacing, reply_pacing


def slot(db, target, at, *, texts, exclude_post_id=None, extra=()):
    """Earliest gap-only slot, then the complete unchanged pace check.

    earliest() reports its FIRST conflict even if it subsequently crosses a
    daily-cap boundary. Never follow that combined next_allowed_at blindly:
    find the gap-only position from structured delivery instants and let the
    complete checker expose a cap/duplicate refusal there. A dense legal reply
    chain is bounded by the existing daily cap, not an arbitrary delay policy.
    Caller holds account_pace_lock until its delivery insert commits.
    """
    kwargs = dict(texts=texts, exclude_post_id=exclude_post_id, extra=extra)
    candidate = at
    gap = reply_pacing.reply_min_gap()
    # At most the existing daily cap's dense chain; no new delay policy.
    for _ in range(reply_pacing.reply_daily_cap() + 1):
        try:
            return candidate, pace_ops.require_reply_pace(db, target, candidate, **kwargs)
        except RateLimited as refusal:
            if refusal.code != "replying_too_often":
                raise
            last_refusal = refusal
        # Reload each conflict: a publisher can settle late or a cancellation
        # can reopen a gap. Never advance to earliest()'s combined cap jump.
        rows = pacing.account_delivery_instants(db, target.id, candidate - gap,
                                               candidate + gap,
                                               exclude_post_id=exclude_post_id)
        close = [i.at for i in [*rows, *extra]
                 if reply_pacing.is_reply(i) and abs(i.at - candidate) < gap]
        if not close:
            raise last_refusal  # No structured proof of a spacing-only move.
        candidate = max(close) + gap
    raise last_refusal
