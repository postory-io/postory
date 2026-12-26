"""Every ``app.tasks.*`` Celery task is either idempotent-and-exercised, or explicitly
allowlisted as non-idempotent — and a NEW task must opt into exactly one of those.

THE ALLOWLIST IS THE DELIVERABLE.
================================
``celery_app.tasks`` is enumerated at collection time. Each ``app.tasks.*`` name must
appear in exactly one of:

* ``RUN_SET`` — no-argument periodic/beat tasks that are safe to invoke twice against an
  isolated, empty test database. We actually run them (``reap_stale_* → no stale rows =
  no-op``; ``scan_* → no tasks``; the email scanners → no users), snapshot every row
  count + every queued sub-task, run AGAIN, and assert ZERO new side effects.
* ``NON_IDEMPOTENT`` — tasks that cannot be safely run twice here: they need an argument
  we don't have, publish/charge/message for real, or reach a live third party
  (a payment provider / R2 / a paid data API / an LLM). Each carries a one-line reason.

``test_every_task_is_classified`` fails the moment a task exists that is in neither set,
so a future task is forced to opt in (RUN_SET) or opt out (NON_IDEMPOTENT) on purpose —
it can never silently ship unclassified.

Isolation note: integration tests point every ``SessionLocal`` at the per-test rollback
transaction (see ``tests/fixtures/guards.py``), so tasks that open their own session
join the same empty database and leave nothing behind.
"""

from __future__ import annotations

import pytest

# Importing the package registers every model on ``Base.metadata`` so the row-count
# snapshot below covers the whole schema, not just the handful a test happens to import.
import app.models  # noqa: F401
from app.celery_app import celery_app
from app.database import Base
from app import edition
from app.edition_parts import NOT_RUN

# The hosted edition's own tasks are classified beside this file, and joined here.
if edition.CLOUD:
    from tests.integration.tasks.task_idempotency_cloud import (
        CLOUD_NON_IDEMPOTENT, CLOUD_RUN_SET, CLOUD_UNSWEPT, CLOUD_UNSWEPT_PREFIXES,
    )
else:
    CLOUD_RUN_SET: tuple[str, ...] = ()
    CLOUD_NON_IDEMPOTENT: dict[str, str] = {}
    CLOUD_UNSWEPT: tuple[str, ...] = ()
    CLOUD_UNSWEPT_PREFIXES: tuple[str, ...] = ()

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# Classification.
# --------------------------------------------------------------------------- #
# No-argument tasks we actually invoke twice. Every one is a global scan/reaper that
# short-circuits to a no-op on an empty database, so "run it twice, expect no new side
# effects" is a real assertion about the code path, not a tautology dodged by seeding.
RUN_SET: tuple[str, ...] = CLOUD_RUN_SET + (
    # The link to Postory Cloud: an indexed look for links whose turn came; an empty DB has none.
    "app.tasks.cloud_sync.sync_due",
    "app.tasks.connection_reaper.reap_stale_connection_analyses",
    # A pure sweep bounded by a cutoff + WHERE clause: on an empty DB there is no
    # media row to expire and no pending upload to reclaim, so the second pass is
    # a real no-op rather than one dodged by not seeding.
    "app.tasks.media_cleanup.cleanup_media",
    "app.tasks.publisher.reap_stale_publish_tasks",
    "app.tasks.publisher.continue_part_chains",
    "app.tasks.reminder_notifications.scan_reminder_overdue",
    # One copy per occurrence: the origin row lock, the cursor and the unique
    # (repeat_source_id, repeat_occurrence_at) index; an empty DB has no series.
    "app.tasks.repeat_posts.spawn_repeat_posts",
    # Auto-plug: one indexed due-run claim (FOR UPDATE SKIP LOCKED, a lease
    # token) and a turn per run; an empty DB has no runs, so both pass claim nothing.
    "app.tasks.auto_plug.check_auto_plugs",
    # Feeds and webhooks: each beat entry is one indexed due-row select
    # plus one enqueue per row (poll_feeds: due sources; sweep_webhooks: due
    # pending deliveries, then a cutoff-bounded purge). An empty DB has neither,
    # so both passes enqueue and delete nothing.
    "app.tasks.feeds.poll_feeds",
    # One indexed select of drafting rows past REAP_AFTER, each finished under the
    # item's row lock and save idempotency key; an empty DB has none.
    "app.tasks.feeds.reap_lost_feed_drafts",
    "app.tasks.webhooks.sweep_webhooks",
    # Deletes/redacts rows past their retention window. Every rule is bounded by a
    # cutoff and a WHERE clause, and the ADK reap short-circuits on
    # `to_regclass('public.events') IS NULL`, so on an empty DB it is a real no-op
    # rather than one dodged by not seeding. Running it twice is exactly the
    # property that matters for a destructive nightly sweep.
    "app.tasks.retention.enforce_retention",
    # The MCP half of the same contract: three cutoff-bounded DELETEs (unconsented
    # DCR clients, dead refresh rows, audit rows past 180 days), no arguments, so
    # on an empty DB both passes are real no-ops.
    "app.tasks.retention.purge_mcp_junk",
    "app.tasks.scheduler.check_due_posts",
    # Lands X data runs nobody is working any more, settling the pages they had
    # already fetched. Bounded by a status + heartbeat WHERE clause, so on an
    # empty DB there is nothing stale and the second pass is a real no-op.
    "app.tasks.x_import.reap_stale_x_data_runs",
    # One bell + one email per dead-token episode. Every branch is bounded by a
    # token_status/user-status WHERE clause, and the bell upsert plus the
    # campaign's accepted-send event key deduplicate independently — on an empty
    # DB there is no connection to notify, so the second pass is a real no-op.
    "app.tasks.connection_auth_alerts.send_connection_auth_alerts",
    # The daily YouTube data sweep: one select of YouTube
    # connections, then a per-channel refresh/clear/remove; an empty DB has no
    # channel, so both passes call Google for nothing and change nothing.
    "app.tasks.youtube_data.sweep_youtube_data",
    # The grant probe between two sweeps: the same over no channel.
    "app.tasks.youtube_data.probe_youtube_grants",
)

# Tasks that must NOT be run twice (or at all) in this harness, each with why.
NON_IDEMPOTENT: dict[str, str] = {
    **CLOUD_NON_IDEMPOTENT,
    "app.tasks.cloud_sync.sync_one": "needs a user id; exchanges changes with Postory Cloud",
    "app.tasks.copy_ping.ping": (
        "posts this copy's weekly ping to Postory Cloud; tests/integration/tasks/test_copy_ping.py runs it twice"
    ),
    "app.tasks.mcp_emails.send_first_agent_publish_email": (
        "needs a user id; sends the one-time first-agent-publish email"
    ),
    # Its Redis is the test db 15, but shared by every test process and never
    # flushed, so the empty-DB no-op premise does not hold for it.
    "app.tasks.agent_orphan_sweep.sweep_orphaned_turns": (
        "scans the shared Redis chat slots (task:user:*), can restore reservations "
        "from the broker's unacked set and calls control.inspect on live workers, "
        "and its status check can queue an orphan rescue"
    ),
    "app.tasks.rescue_orphaned_agent_task": (
        "needs a session/user/task id and the dead run's Redis rescue hold; it "
        "flushes queued edits and saves partial drafts (no model call), and a "
        "second run finds the hold released and returns"
    ),
    "app.tasks.x_import.run_x_import_task": (
        "needs a run_id + live timeline fetchers and an embeddings provider; "
        "crawls up to ~100 pages and embeds thousands of texts over minutes"
    ),
    "app.tasks.x_import.refresh_threads_media_task": (
        "needs a connection_id and calls the live Threads Graph API per stale row"
    ),
    "app.tasks.bluesky_tokens.refresh_bluesky_tokens": (
        "reaches the live Bluesky auth server, and its refresh tokens are "
        "single-use — a second run would spend the rotated token"
    ),
    "app.tasks.media_audio.read_audio_facts": (
        "needs a media or asset id; downloads the audio from live R2 (a second run "
        "finds the length stored and writes nothing new)"
    ),
    "app.tasks.media_faststart.faststart_video": (
        "needs a media id; downloads the video from live R2 and re-uploads it "
        "remuxed (a second run finds the moov already first and is a no-op)"
    ),
    "app.tasks.publisher.publish_post_task": (
        "needs user/post/platform args; publishes to a live platform (double-post risk)"
    ),
    "app.tasks.feeds.poll_feed": (
        "needs a source id; fetches the feed URL over the network and enqueues its drafting"
    ),
    "app.tasks.feeds.draft_feed": (
        "needs a source id; starts a Studio turn (a model call) for the next new item"
    ),
    "app.tasks.feeds.finish_feed_entry": (
        "needs an entry id; saves the turn's post and enqueues the next item"
    ),
    "app.tasks.generation_media.fetch_and_start": (
        "needs a claimed generation; fetches the caller's links, stores to live R2 and starts a paid turn "
        "(a duplicate enqueue is made safe by post_generations.renew: one job takes a claim)"
    ),
    "app.tasks.images.generate_image": (
        "needs a generation id; calls a paid image model and stores to live R2 "
        "(a duplicate enqueue is made safe by the queued -> running claim)"
    ),
    "app.tasks.videos.submit_video": (
        "needs a generation id; calls the prompt writer and submits a paid video job "
        "(a duplicate enqueue is made safe by the queued -> running claim)"
    ),
    "app.tasks.video_notes.read_video_note": (
        "needs a claimed library video and reads it with a live model; a second run finds its claim gone"
    ),
    "app.tasks.videos.poll_video": (
        "needs a generation id; reads a live provider job, stores to live R2 and charges "
        "(a duplicate is made safe by the finalize claim and the reserved ids)"
    ),
    "app.tasks.webhooks.deliver_webhook": (
        "needs a delivery id; POSTs a signed event to the user's endpoint "
        "(a duplicate enqueue is made safe by the delivery claim, not by this harness)"
    ),
    "app.tasks.publisher.publish_scheduled_post": (
        "needs a scheduled_post_id; publishes to a live platform (double-post risk)"
    ),
    "app.tasks.user_purge.retry_adk_session_purge": (
        "needs a user_id; erasure retry that refuses to run while the users row exists"
    ),
    "app.tasks.user_purge.retry_user_media_purge": (
        "needs a user_id; deletes R2 objects, and refuses to run while the users row exists"
    ),
    "app.tasks.token_refresh.sweep_tokens_and_profiles": (
        "rotates live Threads/LinkedIn refresh tokens against the real auth "
        "servers, and takes a process-global Redis claim whose second run would "
        "be skipped rather than proven idempotent"
    ),
    "app.tasks.telegram_send.send_telegram_notification": (
        "needs notification args; sends a Telegram message"
    ),
    "app.tasks.connector_revoke.revoke_connection_task": (
        "needs a sealed connection snapshot; calls the provider's live token "
        "revoke endpoint, retried with backoff until it goes through"
    ),
    "app.tasks.tool_connector_revoke.revoke_tool_grant": (
        "needs a sealed connector grant; calls the user's MCP server's token revoke endpoint"
    ),
    "app.tasks.youtube_data.repeat_chat_forget": (
        "needs a sealed channel snapshot; test_youtube_chats runs it twice"
    ),
}


def _runs_here(name: str) -> bool:
    """Not a task of a module this edition never runs (the cloud runs no copy's link to it)."""
    return not any(name.startswith(module + ".") for module in NOT_RUN)


def _discovered_tasks() -> list[str]:
    return sorted(
        name
        for name in celery_app.tasks
        if name.startswith("app.tasks.")
        and not name.startswith(CLOUD_UNSWEPT_PREFIXES)
        and name not in CLOUD_UNSWEPT
    )


# --------------------------------------------------------------------------- #
# The sweep — this is what forces a new task to opt in or out.
# --------------------------------------------------------------------------- #
def test_run_set_and_allowlist_are_disjoint():
    overlap = set(RUN_SET) & set(NON_IDEMPOTENT)
    assert not overlap, f"tasks in BOTH RUN_SET and NON_IDEMPOTENT: {sorted(overlap)}"


def test_every_task_is_classified():
    """The gate: a new app.tasks.* task must be added to RUN_SET or NON_IDEMPOTENT."""
    classified = set(RUN_SET) | set(NON_IDEMPOTENT)
    unclassified = [n for n in _discovered_tasks() if n not in classified]
    assert not unclassified, (
        "New Celery task(s) are neither run nor allowlisted — add each to RUN_SET "
        "(if it is a no-arg task safe to run twice on an empty DB) or to "
        f"NON_IDEMPOTENT with a one-line reason: {unclassified}"
    )


# --------------------------------------------------------------------------- #
# Side-effect snapshotting.
# --------------------------------------------------------------------------- #
def _row_counts(db) -> dict[str, int]:
    """Count every row in every mapped table, read through the test transaction so
    savepoint-committed writes from a task's own SessionLocal are visible."""
    from sqlalchemy import func, select

    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        counts[table.name] = db.execute(select(func.count()).select_from(table)).scalar()
    return counts


@pytest.fixture()
def sent_tasks(monkeypatch):
    """Capture (and swallow) any sub-task dispatch instead of hitting the broker.

    Beat tasks like ``run_audit_auto_runs`` fan out via
    ``SubTask.delay()`` → ``celery_app.send_task``. On an empty DB none fire, but
    patching the seam both keeps the test off the real broker and gives us a second
    side-effect channel to assert stays empty across the re-run.
    """
    captured: list[tuple] = []

    def _record(name, args=None, kwargs=None, **opts):
        captured.append((name, args, kwargs))
        return None

    monkeypatch.setattr(celery_app, "send_task", _record)
    return captured


def _snapshot(db, sent_tasks) -> tuple[dict[str, int], int]:
    return (_row_counts(db), len(sent_tasks))


