"""Nightly retention enforcement for personal data.

The privacy policy promises technical logs are "retained for up to 90 days …
automatically purged on a rolling basis", but until now the only scheduled
cleanup in the whole beat schedule was the DB backup pruner: every IP hash,
visitor id, scraped report and provider event grew without bound for the life of
the deployment.

Deliberately narrow. What this job does NOT do, and why:

- **No sweep of ``events`` / ``agent_requests`` / ``email_deliveries`` /
  ``profile_audit_runs``.** Those rows belong to LIVE
  accounts and are the product — a blanket age sweep would silently destroy a
  paying user's chat history and audit history. The one ``sessions`` rule that
  does touch a live account (``purge_empty_stale_sessions``) is scoped to rows
  with **no events at all**, i.e. chats that were opened and never used.
- **No DELETE from ``stripe_events``.** It is the webhook idempotency ledger and
  the dunning evidence store. Its payloads are redacted in place instead.
"""

import logging
from datetime import datetime, timedelta, timezone

from celery import shared_task
from sqlalchemy import text

from app.database import SessionLocal
from app.services import edition_data

logger = logging.getLogger(__name__)

# The window the published policy commits to for technical logs.
RETENTION_DAYS = 90

# How long an *empty* chat session is kept. Only sessions that were
# created and then never used at all are in scope — see
# ``purge_empty_stale_sessions`` for the three conditions. 7 days is far beyond
# the 15-minute Redis busy TTL an active run holds, so this can never race a
# conversation in progress; a shorter window would buy nothing, because the real
# control on growth is the per-user cap on the create route.
EMPTY_SESSION_DAYS = 7

# Ceiling on rows removed per nightly pass, so a first run against a long-neglected
# table cannot hold a delete transaction open over the whole thing. The backlog
# drains over consecutive nights.
EMPTY_SESSION_BATCH = 5000
ASSISTANT_EDIT_DAYS = 7
# Held modal text is deleted after at most 7 days (privacy policy), but the sweep
# fires once a day (beat "enforce-retention"): a row just short of the cutoff waits
# a day for the next run. So each run clears all older than 7 days minus one run.
ASSISTANT_EDIT_SWEEP_INTERVAL = timedelta(days=1)
ASSISTANT_EDIT_BATCH = 5000
ASSISTANT_EDIT_MAX_BATCHES = 20
# Content-free Studio metadata (deletion tombstones, edit-log rows whatever their
# content_state) is a technical/diagnostic log: RETENTION_DAYS like the rest.
STUDIO_METADATA_BATCH = 5000
STUDIO_METADATA_MAX_BATCHES = 20
EDIT_LOG_STATES = ("held", "none", "expired", "deleted")  # = ck_assistant_edit_logs_content_state

# ADK's app_name — kept as a literal so this module doesn't import the agent
# stack (and its litellm/ADK dependency tree) into celery-beat. Cross-checked by
# tests against app.services.adk_session.APP_NAME.
ADK_APP_NAME = "postory"


def _cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)


def expire_assistant_edit_content(db, cutoff: datetime, batch: int = ASSISTANT_EDIT_BATCH) -> int:
    """Clear seven-day modal evidence in bounded batches; retain metadata."""
    result = db.execute(
        text("""
            WITH aged AS (
              SELECT request_id FROM assistant_edit_logs
              WHERE content_state = 'held' AND created_at <= :cutoff
              ORDER BY created_at, request_id LIMIT :batch FOR UPDATE SKIP LOCKED
            )
            UPDATE assistant_edit_logs AS logs SET
              instruction = NULL, selected_text = NULL, post_before = NULL,
              reply = NULL, post_after = NULL, content_state = 'expired'
            FROM aged WHERE logs.request_id = aged.request_id
        """),
        {"cutoff": cutoff, "batch": batch},
    )
    return result.rowcount


def assistant_edit_cutoff(now: datetime) -> datetime:
    return now - timedelta(days=ASSISTANT_EDIT_DAYS) + ASSISTANT_EDIT_SWEEP_INTERVAL


def purge_studio_deletions(db, cutoff: datetime, batch: int = STUDIO_METADATA_BATCH) -> int:
    """Delete deletion tombstones past the retention window (ix_studio_deletions_deleted_at)."""
    return db.execute(text("""
        WITH doomed AS MATERIALIZED (SELECT id FROM studio_deletions
          WHERE deleted_at < :cutoff LIMIT :batch FOR UPDATE SKIP LOCKED)
        DELETE FROM studio_deletions AS gone USING doomed WHERE gone.id = doomed.id
    """), {"cutoff": cutoff, "batch": batch}).rowcount


def purge_assistant_edit_logs(db, cutoff: datetime, batch: int = STUDIO_METADATA_BATCH) -> int:
    """Delete edit-log rows past the retention window, in any content_state.

    ANY over every allowed state lets ix_assistant_edit_logs_state_created serve the scan.
    """
    return db.execute(text("""
        WITH doomed AS MATERIALIZED (SELECT request_id FROM assistant_edit_logs
          WHERE content_state = ANY(:states) AND created_at < :cutoff LIMIT :batch FOR UPDATE SKIP LOCKED)
        DELETE FROM assistant_edit_logs AS logs USING doomed WHERE logs.request_id = doomed.request_id
    """), {"states": list(EDIT_LOG_STATES), "cutoff": cutoff, "batch": batch}).rowcount


def clear_post_generation_requests(db, cutoff: datetime, batch: int = STUDIO_METADATA_BATCH) -> int:
    """Clear what an AI app or the API asked for (the user's words) past the retention window;
    the row stays: its charge, its receipts and its idempotency key (by the payload's hash)."""
    return db.execute(text("""
        WITH aged AS MATERIALIZED (SELECT id FROM post_generations
          WHERE created_at < :cutoff AND request <> '{}'::jsonb LIMIT :batch FOR UPDATE SKIP LOCKED)
        UPDATE post_generations AS gen SET request = '{}'::jsonb FROM aged WHERE gen.id = aged.id
    """), {"cutoff": cutoff, "batch": batch}).rowcount


def _drain(db, sweep, cutoff: datetime, *, batch: int, max_batches: int, kind: str,
           backlog_kind: str | None = None) -> int:
    """Run ``sweep`` in committed batches until a short one; log, never raise.

    Each batch is its own transaction, so a failure keeps what earlier batches
    did and costs no other rule. A cap reached on a full batch means rows may
    remain eligible: logged as ``backlog_kind`` (default ``<kind>_backlog``), counts only.
    """
    total = 0
    try:
        for _ in range(max_batches):
            done = sweep(db, cutoff, batch)
            db.commit()
            total += done
            if done < batch:
                return total
        logger.error("Retention sweep %s hit its batch cap; rows may remain eligible", kind,
                     extra={"failure_kind": backlog_kind or f"{kind}_backlog", "rows": total, "batches": max_batches})
    except Exception:
        db.rollback()
        logger.error("Retention sweep %s failed; retrying next night", kind,
                     exc_info=True, extra={"failure_kind": kind, "rows": total})
    return total


def _studio_sweeps(db, cutoff: datetime) -> dict[str, int]:
    edits = dict(batch=ASSISTANT_EDIT_BATCH, max_batches=ASSISTANT_EDIT_MAX_BATCHES)
    meta = dict(batch=STUDIO_METADATA_BATCH, max_batches=STUDIO_METADATA_MAX_BATCHES)
    edit_cutoff = assistant_edit_cutoff(datetime.now(timezone.utc))
    return {
        "assistant_edit_content_expired": _drain(
            db, expire_assistant_edit_content, edit_cutoff,
            kind="retention_assistant_edit_content",
            backlog_kind="retention_assistant_edit_backlog", **edits),
        "assistant_edit_logs_deleted": _drain(
            db, purge_assistant_edit_logs, cutoff, kind="retention_assistant_edit_logs", **meta),
        "studio_deletions_deleted": _drain(
            db, purge_studio_deletions, cutoff, kind="retention_studio_deletions", **meta),
        "post_generation_requests_cleared": _drain(
            db, clear_post_generation_requests, cutoff, kind="retention_post_generation_requests", **meta),
    }


def reconcile_orphaned_adk_rows(db) -> int:
    """Delete ADK chat rows whose owner no longer exists.

    Self-healing backstop for an erasure whose ADK cleanup failed after the
    account row was already committed away — including purges that failed
    before the retry task existed. ADK owns these tables (no Alembic migration
    covers them), and ``user_id`` there is varchar, so the join must cast
    ``users.id`` to text.
    """
    exists = db.execute(text("SELECT to_regclass('public.events')")).scalar()
    if not exists:
        # ADK has not created its tables in this database yet (fresh env, tests).
        return 0
    deleted = 0
    # events references sessions, so it has to go first.
    for table in ("events", "sessions", "user_states"):
        result = db.execute(
            text(
                f"DELETE FROM {table} t "
                "WHERE t.app_name = :app_name "
                "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id::text = t.user_id)"
            ),
            {"app_name": ADK_APP_NAME},
        )
        deleted += result.rowcount or 0
    return deleted


def purge_empty_stale_sessions(db) -> int:
    """Delete chat sessions that were created and then never used.

    Creating a session is one unauthenticated-feeling click and writes a row that
    nothing ever removed, so the table only grew. What this reclaims is narrow on
    purpose — a sweep that deleted a chat someone is mid-conversation in would be
    far worse than the growth it fixes — so a row must satisfy **all three**:

    * **No events.** ``events`` is the transcript *and* the state-change log:
      every message, and every inline edit made through ``update_session_state``,
      appends one. Zero events means nothing was ever said or configured.
    * **No ``last_message``.** Belt-and-braces on the same fact, read straight
      from the state blob. ``->>`` works on both ``json`` and ``jsonb``, so this
      does not depend on which of the two ADK's schema version chose.
    * **Untouched for a week**, by both ``create_time`` and ``update_time``.

    ADK owns these tables (no Alembic migration covers them), so this is raw SQL
    against whatever ADK created, guarded by ``to_regclass`` like
    ``reconcile_orphaned_adk_rows`` above — and it names only columns that
    ``adk_session.list_sessions_paginated`` already relies on, so it makes no new
    assumption about the v0/v1 schema.
    """
    if not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        # ADK has not created its tables in this database yet (fresh env, tests).
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=EMPTY_SESSION_DAYS)
    # This statement must never wait on a lock, and the first version of it did.
    # A `sessions` row locked by an in-flight transaction blocked the DELETE
    # indefinitely — observed for 1h53m in a test run — which in production would
    # stall the nightly pass, and the Celery worker running it, for as long as the
    # other transaction stayed open. Two independent guards, because the cost of
    # blocking here is unbounded and the cost of skipping a row is one night:
    #
    #   * FOR UPDATE SKIP LOCKED drops a contended row from *this* pass. The row
    #     is empty and already a week stale, so tomorrow's pass takes it.
    #   * lock_timeout is the backstop for acquiring those locks at all. SET LOCAL
    #     is transaction-scoped and this runs in its own transaction (see
    #     `enforce_retention`), so it cannot leak onto the other rules.
    #
    # No FK cleanup needed: the NOT EXISTS is what makes these rows deletable in
    # the first place, so by definition no `events` row references them.
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    result = db.execute(
        text(
            "DELETE FROM sessions WHERE ctid IN ("
            "  SELECT s.ctid FROM sessions s"
            "  WHERE s.app_name = :app_name"
            "    AND s.create_time < :cutoff"
            "    AND s.update_time < :cutoff"
            "    AND s.state->>'last_message' IS NULL"
            "    AND NOT EXISTS ("
            "      SELECT 1 FROM events e"
            "      WHERE e.app_name = s.app_name"
            "        AND e.user_id = s.user_id"
            "        AND e.session_id = s.id"
            "    )"
            "  LIMIT :limit"
            "  FOR UPDATE SKIP LOCKED"
            ")"
        ),
        {"app_name": ADK_APP_NAME, "cutoff": cutoff, "limit": EMPTY_SESSION_BATCH},
    )
    return result.rowcount or 0


# Ceiling on audit rows removed per nightly pass, same reasoning as
# EMPTY_SESSION_BATCH: the first run after a long gap must not hold one delete
# transaction open over the whole table.
MCP_AUDIT_BATCH = 5000
MCP_CALL_LOG_MAX_BATCHES = 50


def purge_mcp_audit_events(db, cutoff: datetime) -> int:
    """Delete MCP audit rows past their retention window.

    Retention is 180 days, not the 90 of this module's RETENTION_DAYS: this is
    a security record of what an AI agent did to an account, deliberately kept
    longer than a technical log. The number lives in
    ``app/mcp/audit.py`` beside the writer.
    """
    from app.models.mcp_oauth import McpAuditEvent

    ids = [
        row_id
        for (row_id,) in db.query(McpAuditEvent.id)
        .filter(McpAuditEvent.created_at < cutoff)
        .limit(MCP_AUDIT_BATCH)
        .all()
    ]
    if not ids:
        return 0
    return (
        db.query(McpAuditEvent)
        .filter(McpAuditEvent.id.in_(ids))
        .delete(synchronize_session=False)
    )


def purge_mcp_call_logs(db, cutoff: datetime) -> int:
    """Delete MCP call-log rows (tool-call CONTENT) past their 30 days.

    The privacy policy promises this window; the number lives in
    ``app/mcp/call_log.py`` beside the writer. Batched like the audit sweep.
    """
    from app.models.mcp_oauth import McpCallLog

    ids = [
        row_id
        for (row_id,) in db.query(McpCallLog.id)
        .filter(McpCallLog.created_at < cutoff)
        .limit(MCP_AUDIT_BATCH)
        .all()
    ]
    if not ids:
        return 0
    return (
        db.query(McpCallLog)
        .filter(McpCallLog.id.in_(ids))
        .delete(synchronize_session=False)
    )


@shared_task(name="app.tasks.retention.purge_mcp_junk", ignore_result=True)
def purge_mcp_junk() -> dict[str, int]:
    """Nightly sweep of the MCP surface's own junk.

    Four unrelated growths, one task because they share a schedule and a
    failure mode (all four are idempotent and none of them touch a live
    connection):

    - DCR client rows nobody ever consented to. ``/register`` is
      unauthenticated, so this is the table a scanner can grow; the middleware
      caps the rate, this removes what got through.
    - refresh-token rows that are revoked or expired past their window. A
      revoked row has to survive long enough for replay detection to see it,
      which is why the window is 30 days rather than immediate.
    - audit rows past 180 days, call-log rows (content) past 30; the same for
      tool connectors' events and calls (``services/tool_connectors/logs``).

    Kept out of ``enforce_retention`` on purpose: that task's rules are the
    ones the published 90-day privacy policy rests on, and a failure in this
    housekeeping must not roll them back.
    """
    from app.mcp.audit import AUDIT_RETENTION_DAYS
    from app.mcp.call_log import CALL_LOG_RETENTION_DAYS
    from app.mcp import oauth_store

    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        # The call log's 30 days are a privacy-policy promise: batches until it is clear, each its own
        # transaction, capped so a first run after a long gap cannot run all night.
        call_logs_deleted = 0
        for _ in range(MCP_CALL_LOG_MAX_BATCHES):
            deleted = purge_mcp_call_logs(db, now - timedelta(days=CALL_LOG_RETENTION_DAYS))
            db.commit()
            call_logs_deleted += deleted
            if deleted < MCP_AUDIT_BATCH:
                break
        stats = {
            "mcp_clients_deleted": oauth_store.purge_stale_clients(),
            "mcp_refresh_tokens_deleted": oauth_store.purge_dead_refresh_tokens(),
            "mcp_audit_events_deleted": purge_mcp_audit_events(
                db, now - timedelta(days=AUDIT_RETENTION_DAYS)
            ),
            "mcp_call_logs_deleted": call_logs_deleted,
        }
        from app.services.tool_connectors import logs as tool_connector_logs

        stats |= tool_connector_logs.purge(db, now)
        db.commit()
        logger.info("MCP junk purge complete: %s", stats)
        return stats
    except Exception:
        db.rollback()
        logger.error(
            "MCP junk purge failed",
            exc_info=True,
            extra={"failure_kind": "retention_mcp_junk"},
        )
        raise
    finally:
        db.close()


@shared_task(name="app.tasks.retention.enforce_retention", ignore_result=True)
def enforce_retention() -> dict[str, int]:
    """Run every retention rule once. Returns per-rule row counts."""
    cutoff = _cutoff()
    db = SessionLocal()
    try:
        # Studio sweeps first, each in its own batched transactions that log
        # rather than raise: a failing compliance rule below must not leave modal
        # text past its 7 days, and a failing sweep must not cost those rules.
        stats = _studio_sweeps(db, cutoff)
        stats |= edition_data.enforce_retention(db, cutoff)
        stats["adk_orphans_deleted"] = reconcile_orphaned_adk_rows(db)
        db.commit()

        # The session sweep gets its own transaction, deliberately. The three rules
        # above are the compliance ones — the published 90-day policy rests on
        # them — while this one is housekeeping against a table users are actively
        # writing to, so it is the only rule here that can meet lock contention.
        # Sharing a transaction would let a lock problem in the cheap rule roll
        # back the expensive ones. Its failure is logged (Product analytics picks up
        # logger.error) and reported as a count of 0 rather than re-raised, so a
        # contended night costs one sweep, not the whole run.
        try:
            stats["empty_sessions_deleted"] = purge_empty_stale_sessions(db)
            db.commit()
        except Exception:
            db.rollback()
            stats["empty_sessions_deleted"] = 0
            logger.error(
                "Empty-session sweep failed; other retention rules already committed",
                exc_info=True,
                extra={"failure_kind": "retention_empty_sessions"},
            )

        logger.info("Retention enforcement complete: %s", stats)
        return stats
    except Exception:
        db.rollback()
        logger.error(
            "Retention enforcement failed",
            exc_info=True,
            extra={"failure_kind": "retention_enforcement"},
        )
        raise
    finally:
        db.close()
