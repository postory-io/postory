"""``processing_error`` always travels with a stable code.

The front localises ``processing_error_code`` and never prints the English
text, so a writer that sets the text without the code shows the user a generic
message — and one that clears the text but not the code shows a stale warning.
"""

import re
from pathlib import Path
from types import SimpleNamespace

from app.edition import source_files, source_path
from app.services import connection_processing_issue as pi
from app.services.connection_processing_issue import (
    Issue,
    clear_issue,
    issue_values,
    set_internal,
    set_issue,
)

APP = Path(__file__).resolve().parents[3] / "app"

# Every code the back can write. The front maps each one in
# front/src/components/connectors/processingIssue.ts (and en/uk catalogues):
# a code added here is added there in the same change, and never renamed.
KNOWN_CODES = {
    "internal", "analysis_interrupted",
    "x_user_unavailable", "x_user_unavailable_stale",
    "x_posts_fetch_failed_empty", "x_posts_fetch_failed_stale",
    "x_posts_partial_user_unavailable", "x_posts_partial", "x_replies_stale",
    "threads_token_expired", "threads_followers_stale",
    "threads_posts_fetch_failed_empty", "threads_posts_fetch_failed_stale",
    "threads_post_insights_partial", "threads_reply_metrics_partial",
    "threads_replies_partial", "threads_replies_failed",
    "bluesky_posts_fetch_failed", "bluesky_posts_partial", "bluesky_profile_stale",
    "connect_cancelled", "connect_failed", "connect_user_unavailable",
    "connect_token_expired", "connect_fetch_failed", "connect_streams_failed",
    "connect_at_capacity", "connect_plan_limit", "connect_start_failed",
    "connect_import_running", "connect_account_suspended",
}


def _row(**kw):
    return SimpleNamespace(processing_error="old", processing_error_code="old", **kw)


def test_the_module_declares_exactly_the_known_codes():
    declared = {
        v for k, v in vars(pi).items() if k.isupper() and isinstance(v, str)
    }
    assert declared == KNOWN_CODES


def test_several_issues_join_text_and_codes_in_the_same_order():
    row = _row()
    set_issue(row, Issue("a", "First."), None, Issue("b", "Second."))
    assert row.processing_error == "First. Second."
    assert row.processing_error_code == "a,b"


def test_no_issue_clears_both_columns():
    row = _row()
    set_issue(row, None)
    assert (row.processing_error, row.processing_error_code) == (None, None)
    row = _row()
    clear_issue(row)
    assert (row.processing_error, row.processing_error_code) == (None, None)
    assert issue_values() == {"processing_error": None, "processing_error_code": None}


def test_an_unexpected_exception_is_internal_and_its_text_capped():
    row = _row()
    set_internal(row, RuntimeError("x" * 900))
    assert row.processing_error_code == pi.INTERNAL
    assert row.processing_error == "x" * 500


def test_every_connect_failure_words_code_is_a_known_connect_code():
    """x_data/execute.py writes ``"connect_" + failure_words``'s code."""
    from app.services.x_connector_posts import USER_UNAVAILABLE
    from app.services.x_data.pages_platform import TOKEN_EXPIRED

    for code in (USER_UNAVAILABLE, TOKEN_EXPIRED, "fetch_failed"):
        assert f"connect_{code}" in KNOWN_CODES
    source = (APP / "services/x_data/platform_run.py").read_text()
    assert '"fetch_failed", unreachable_message' in source, "failure_words' third code moved"


def test_no_writer_sets_processing_error_without_its_code():
    """Only the helper module assigns ``.processing_error``; constructors may
    pass ``processing_error=None`` (the code column defaults to NULL)."""
    offenders = []
    for path in source_files():
        if path.name == "connection_processing_issue.py":
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            attribute = re.search(r"\.processing_error\s*=(?!=)", line)
            # A dict key (a bulk ``update``); a payment provider's own "processing_error" is a decline code.
            key = re.search(r"[\"']processing_error[\"']\s*:", line) and (
                "stripe_service" not in path.parts
            )
            kwarg = re.search(r"\bprocessing_error=(?!None\b)(?!\w+\.processing_error\b)", line)
            if attribute or key or kwarg:
                offenders.append(f"{source_path(path)}:{n}: {line.strip()}")
    assert offenders == []
