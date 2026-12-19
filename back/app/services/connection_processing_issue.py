"""The one writer of ``SocialConnection.processing_error`` and its code.

``processing_error`` is English text the back still reads (the analyzer's
freshness warning, ``run_failure.connection_refresh_failure``'s log message),
so it stays.
``processing_error_code`` is what a user sees: the front maps each code to a
localised message (``front/src/components/connectors/processingIssue.ts``) and
never prints the text. Several warnings shown together join their codes with a
comma, in the order their texts are joined.

A code is a contract with the front: add one here and there in the same change;
never rename one (old rows keep it). ``INTERNAL`` is any unexpected exception —
its text is diagnostic and is never shown to a user.
"""

from typing import Any, NamedTuple, Optional

# Any platform (the front names the connection's platform).
INTERNAL = "internal"
ANALYSIS_INTERRUPTED = "analysis_interrupted"

# X — the connect-time / refresh posts walk (x_connector).
X_USER_UNAVAILABLE = "x_user_unavailable"
X_USER_UNAVAILABLE_STALE = "x_user_unavailable_stale"
X_POSTS_FETCH_FAILED_EMPTY = "x_posts_fetch_failed_empty"
X_POSTS_FETCH_FAILED_STALE = "x_posts_fetch_failed_stale"
X_POSTS_PARTIAL_USER_UNAVAILABLE = "x_posts_partial_user_unavailable"
X_POSTS_PARTIAL = "x_posts_partial"
X_REPLIES_STALE = "x_replies_stale"

# Threads (connectors/background_analysis).
THREADS_TOKEN_EXPIRED = "threads_token_expired"
THREADS_FOLLOWERS_STALE = "threads_followers_stale"
THREADS_POSTS_FETCH_FAILED_EMPTY = "threads_posts_fetch_failed_empty"
THREADS_POSTS_FETCH_FAILED_STALE = "threads_posts_fetch_failed_stale"
THREADS_POST_INSIGHTS_PARTIAL = "threads_post_insights_partial"
THREADS_REPLY_METRICS_PARTIAL = "threads_reply_metrics_partial"
THREADS_REPLIES_PARTIAL = "threads_replies_partial"
THREADS_REPLIES_FAILED = "threads_replies_failed"

# Bluesky (bluesky/analysis).
BLUESKY_POSTS_FETCH_FAILED = "bluesky_posts_fetch_failed"
BLUESKY_POSTS_PARTIAL = "bluesky_posts_partial"
BLUESKY_PROFILE_STALE = "bluesky_profile_stale"

# The archive connect run (x_data) — any archive platform; the front fills in
# the platform's name. USER_UNAVAILABLE / TOKEN_EXPIRED / FETCH_FAILED are
# ``"connect_" + platform_run.failure_words``'s code (x_data/execute.py).
CONNECT_CANCELLED = "connect_cancelled"
CONNECT_FAILED = "connect_failed"
CONNECT_USER_UNAVAILABLE = "connect_user_unavailable"
CONNECT_ACCOUNT_SUSPENDED = "connect_account_suspended"  # x_data/never_posted.py
CONNECT_TOKEN_EXPIRED = "connect_token_expired"
CONNECT_FETCH_FAILED = "connect_fetch_failed"
CONNECT_STREAMS_FAILED = "connect_streams_failed"
CONNECT_AT_CAPACITY = "connect_at_capacity"
CONNECT_PLAN_LIMIT = "connect_plan_limit"
CONNECT_START_FAILED = "connect_start_failed"
CONNECT_IMPORT_RUNNING = "connect_import_running"


class Issue(NamedTuple):
    code: str
    text: str


def issue_values(*issues: Optional[Issue]) -> dict[str, Optional[str]]:
    """Column values for ``issues`` (``None`` entries skipped) — for bulk updates."""
    present = [i for i in issues if i]
    return {
        "processing_error": " ".join(i.text for i in present) or None,
        "processing_error_code": ",".join(i.code for i in present) or None,
    }


def set_issue(connection: Any, *issues: Optional[Issue]) -> None:
    """Write ``issues`` to the row; none present clears both columns."""
    for column, value in issue_values(*issues).items():
        setattr(connection, column, value)


def clear_issue(connection: Any) -> None:
    set_issue(connection)


def set_internal(connection: Any, exc: BaseException) -> None:
    """An unexpected exception: its text is kept for diagnosis, never shown."""
    set_issue(connection, Issue(INTERNAL, str(exc)[:500]))
