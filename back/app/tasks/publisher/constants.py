"""The publisher's knobs, shared by both publish paths, the failure handlers and
the reaper.

Split out of the old single-file ``app/tasks/publisher.py`` so no module in this
package has to import a sibling just to read a constant.
"""

import logging

# Publish now (``publish_post_task``): the user is waiting on the answer, so a
# short loop, and the direct reaper's cutoff is derived from it.
MAX_RETRIES = 2
RETRY_DELAYS = [60, 300]  # 1min, 5min

# A scheduled post nobody is watching rides out a platform outage instead of
# failing six minutes in: attempts at +1, +6, +21 and +51 min (X's media upload
# answered 503 for longer than the short loop on 12-07). The row shows
# "Next retry" and stays cancellable while it waits (``is_waiting_for_retry``);
# the longest wait stays well under Redis's 1 h visibility timeout, or a waiting
# delivery could be handed out twice.
SCHEDULED_RETRY_DELAYS = [60, 300, 900, 1800]
SCHEDULED_MAX_RETRIES = len(SCHEDULED_RETRY_DELAYS)

# Where a user who can't pay for a delivery has to go. Same destination
# usage_limit_warning uses, so "buy credits" means one page everywhere.
CREDITS_CTA_PATH = "/settings/billing?buy=credits"
CREDITS_EXHAUSTED_ERROR = (
    "Not enough credits to publish. Buy credits, then publish this post again."
)
CREDITS_CTA_LABEL = "Buy credits"
#: The same for an account that cannot buy credits: a trial, or no plan.
PLAN_CTA_PATH = "/settings/billing"
PLAN_NEEDED_ERROR = "This post needs a plan. Start one in Billing, then publish it again."
PLAN_CTA_LABEL = "See plans"
#: The same for a trial, whose own posts on X ran out: the link opens the window that starts its plan.
TRIAL_CTA_PATH = "/settings/billing?buy=credits"
TRIAL_CTA_LABEL = "Start my plan now"

# Bound how long a single publish may run so a hung connector HTTP call can't pin
# a worker child indefinitely (and, for direct publishes, strand the PublishTask
# meter row). The soft limit raises SoftTimeLimitExceeded inside the task so the
# outcome is still recorded/cleaned up; the hard limit is a kill backstop.
PUBLISH_SOFT_TIME_LIMIT = 120  # seconds
PUBLISH_HARD_TIME_LIMIT = 150  # seconds

# Every module in this package logs under the package name, never ``__name__``.
# Two readers match it EXACTLY, not by prefix:
#   * ``AnalyticsErrorHandler.WARNING_WHITELIST`` — a terminal platform rejection is
#     logged at WARNING on purpose (it is a user outcome, not a backend fault),
#     and only this exact logger name forwards WARNING to product analytics;
#   * the retry tests, which filter caplog on ``record.name == "app.tasks.publisher"``.
# A per-module ``getLogger(__name__)`` would silently break both.
PUBLISHER_LOGGER = "app.tasks.publisher"


def get_logger() -> logging.Logger:
    """The one publisher logger — see ``PUBLISHER_LOGGER`` for why it is fixed."""
    return logging.getLogger(PUBLISHER_LOGGER)
