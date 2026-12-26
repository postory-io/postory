"""Delivery: the code behind "publish this now" and "publish this at 09:00".

``routes/publish_tasks.py`` and ``routes/scheduled_posts.py`` were the only way
to reach any of this, so the MCP publish tools would have had to call our own
HTTP API to publish a post. Everything that is not an HTTP concern lives here
now and both surfaces call exactly these functions.

| module | holds |
|---|---|
| ``preflight`` | every gate a publish runs, collected — ``raise_first()`` is the web's fail-fast |
| ``direct`` | ``dispatch_direct_publish`` + the one-active-delivery guard |
| ``claims`` | the one live delivery claim per (post, account), across BOTH tables |
| ``takeover`` | Publish now on a post queued for that account: the queued delivery gives way |
| ``batch`` | ``dispatch_batch`` — one saved version fanned out to several accounts |
| ``schedule`` | ``schedule_post`` + the grant gate the delivery worker re-runs |
| ``cancel`` | ``cancel_scheduled_post``, ``cancel_grant_schedules``, ``unschedule_post`` |
| ``status`` | ``delivery_status`` — the durable row, never Redis |
| ``locks`` | the advisory lock every writer of an active row takes, and the per-account pace lock |
| ``pacing`` | the per-X-account posting pace an AI-app delivery must keep |
| ``notify`` | the notification (and first email) an AI-app delivery sends |
| ``views`` | the composer's two reads: what failed, and what is still live |
"""

# NOT ``batch`` (nor ``views``): ``batch`` imports ``app.tasks.publisher`` at
# module level, and ``publisher.scheduled`` imports this package — re-exporting
# it here would make that a cycle. Both are imported from the leaf at the call
# site, like the ``preflight`` function below.
from .claims import (
    DeliveryClaim,
    DeliveryClaimConflict,
    live_publish_claim,
)
from .direct import (
    AlreadyPublishing,
    DeliveryPayload,
    active_task_for,
    dispatch_direct_publish,
    rearm_publish_task,
    task_for_idempotency_key,
)
from .locks import account_pace_lock, delivery_lock, take_delivery_lock
# NOT the ``preflight`` FUNCTION: it shares its name with this package's
# ``preflight`` SUBMODULE, and whichever binding lands on the package last wins
# (the lazy-facade trap `tests/unit/contract/test_lazy_facades.py` exists for).
# Import it from the leaf at the call site:
# ``from app.services.publish.preflight import preflight``.
from .preflight import (
    KIND_PUBLISH,
    KIND_SCHEDULE,
    Preflight,
    PreflightIssue,
    fingerprint_for,
)
from .cancel import (
    cancel_grant_schedules,
    cancel_scheduled_post,
    lock_for_cancel,
    rows_to_keep_clause,
    unschedule_post,
)
from .schedule import (
    ACTIVE_DELIVERY_STATUSES,
    MCP_HORIZON,
    MCP_LATE_GRACE,
    MCP_MIN_LEAD,
    SCHEDULABLE_POST_STATUSES,
    ScheduleResult,
    mcp_time,
    far_bound,
    live_schedule_for,
    load_post_for_schedule,
    mcp_delivery_allowed,
    schedule_entry,
    schedule_for_idempotency_key,
    schedule_post,
)
from .status import delivery_status

__all__ = [
    "ACTIVE_DELIVERY_STATUSES",
    "account_pace_lock",
    "AlreadyPublishing",
    "DeliveryClaim",
    "DeliveryClaimConflict",
    "DeliveryPayload",
    "KIND_PUBLISH",
    "KIND_SCHEDULE",
    "MCP_HORIZON",
    "MCP_LATE_GRACE",
    "MCP_MIN_LEAD",
    "Preflight",
    "PreflightIssue",
    "SCHEDULABLE_POST_STATUSES",
    "ScheduleResult",
    "active_task_for",
    "cancel_grant_schedules",
    "cancel_scheduled_post",
    "mcp_time",
    "far_bound",
    "delivery_lock",
    "delivery_status",
    "dispatch_direct_publish",
    "fingerprint_for",
    "live_publish_claim",
    "live_schedule_for",
    "lock_for_cancel",
    "load_post_for_schedule",
    "mcp_delivery_allowed",
    "rearm_publish_task",
    "rows_to_keep_clause",
    "schedule_entry",
    "schedule_for_idempotency_key",
    "schedule_post",
    "take_delivery_lock",
    "task_for_idempotency_key",
    "unschedule_post",
]
