"""Limits of the open edition: none. Everyone may do everything, as often as they like.

The same names the product's code calls in every edition; a hosted edition lays its own
package over this one (``app/edition.py``). Only what protects the server itself is real
here: the size of one video and the number of files in a library.
"""

from __future__ import annotations

from ._core import (
    ASSISTANT_RESERVATION_TTL_SECONDS,
    SubscriptionRequired,
    enforcement_active,
    get_billing_period,
    require_write_access,
)
from .connections import (
    check_social_account_limit,
    paused_connection_ids,
    require_connection_active,
    suspended_connection_ids,
    suspended_connection_message,
)
from .credit_gates import check_chat_credits, check_credit_limit, credits_remaining, maybe_warn_credit_usage
from .errors import FeatureLocked, LimitExceeded
from .extra_credits import (
    acquire_credits_lock,
    settle_extra_credits,
    settle_extra_credits_for_user_id,
    settle_extra_credits_for_user_ids,
)
from .library_usage import library_used
from .limits import (
    check_direct_publishes_limit,
    check_scheduled_posts_limit,
    check_video_size,
    has_feature,
    video_size_limit,
)
from .shortfall import BudgetExceeded, CreditShortfall, PlanLimit, TrialLimit
from .storage import check_library_room, library_bytes_limit

__all__ = [
    "ASSISTANT_RESERVATION_TTL_SECONDS",
    "BudgetExceeded",
    "CreditShortfall",
    "FeatureLocked",
    "LimitExceeded",
    "PlanLimit",
    "SubscriptionRequired",
    "TrialLimit",
    "acquire_credits_lock",
    "check_chat_credits",
    "check_credit_limit",
    "check_direct_publishes_limit",
    "check_library_room",
    "check_scheduled_posts_limit",
    "check_social_account_limit",
    "check_video_size",
    "credits_remaining",
    "enforcement_active",
    "get_billing_period",
    "has_feature",
    "library_bytes_limit",
    "library_used",
    "maybe_warn_credit_usage",
    "paused_connection_ids",
    "require_connection_active",
    "require_write_access",
    "settle_extra_credits",
    "settle_extra_credits_for_user_id",
    "settle_extra_credits_for_user_ids",
    "suspended_connection_ids",
    "suspended_connection_message",
    "video_size_limit",
]
