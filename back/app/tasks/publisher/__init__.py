"""Publishing a post — the two Celery paths and the rows behind them.

Split out of a single 1,394-line module (the 500-line cap in).
The seams:

* ``constants``  — retry policy, time limits, credits copy, the fixed logger name
* ``credits``    — paying for one delivery (charge after, refuse before)
* ``parts``      — what text/media goes out, and where a resumed chain restarts
* ``outcomes``   — reporting a terminal outcome to analytics and to the user
* ``settlement`` — what a landed delivery does to the post and its meter row
* ``failures``   — classify / record / notify / retry, for both paths side by side
* ``scheduled``  — ``publish_scheduled_post``
* ``direct``     — ``publish_post_task``
* ``direct_setup`` — claiming a direct execution and loading its meter row
* ``reply_gate`` — the reply floor both paths check at send time
* ``reaper``     — ``reap_stale_publish_tasks``
* ``chain``      — waiting between parts: the cursor, the lease, the stop
* ``continuation`` — ``continue_part_chains``, the scanner of waiting chains

Celery routes by dotted task NAME, and every task name is declared explicitly on
the ``@shared_task`` decorators, so they are unchanged by the split; importing
this package registers them all, exactly as importing the old module did.

This facade re-exports what the rest of the app imports from
``app.tasks.publisher``. It deliberately does NOT re-export
``capture_post_published`` or ``reconcile_post_scheduled_status``: a stale
``monkeypatch.setattr(publisher, ...)`` against a re-export would bind a copy
nothing calls and silence nothing, so those are patched where they live
(``publisher.outcomes`` / ``publisher.scheduled``) and a stale patch fails loudly.
"""

from .continuation import continue_part_chains
from .constants import (
    CREDITS_CTA_LABEL,
    CREDITS_CTA_PATH,
    CREDITS_EXHAUSTED_ERROR,
    MAX_RETRIES,
    PUBLISH_HARD_TIME_LIMIT,
    PUBLISH_SOFT_TIME_LIMIT,
    RETRY_DELAYS,
)
from .direct import publish_post_task
from .outcomes import notify_scheduled_failure
from .reaper import STUCK_PUBLISH_TASK_SECONDS, reap_stale_publish_tasks
from .scheduled import publish_scheduled_post
from .settlement import (
    _finalize_publish_batch,
    archive_post_if_settled,
    is_waiting_for_retry,
)

__all__ = [
    # Celery tasks — names frozen, see the module docstring.
    "publish_scheduled_post",
    "publish_post_task",
    "reap_stale_publish_tasks",
    "continue_part_chains",
    # Helpers other modules and the tests import from here.
    "archive_post_if_settled",
    "is_waiting_for_retry",
    "notify_scheduled_failure",
    "_finalize_publish_batch",
    # Knobs.
    "MAX_RETRIES",
    "RETRY_DELAYS",
    "CREDITS_CTA_PATH",
    "CREDITS_CTA_LABEL",
    "CREDITS_EXHAUSTED_ERROR",
    "PUBLISH_SOFT_TIME_LIMIT",
    "PUBLISH_HARD_TIME_LIMIT",
    "STUCK_PUBLISH_TASK_SECONDS",
]
