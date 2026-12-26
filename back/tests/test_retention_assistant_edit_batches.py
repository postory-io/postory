"""The seven-day content sweep drains bounded batches without losing commits."""

import logging
from datetime import datetime, timedelta, timezone

import pytest

from app.services import edition_data
from app.tasks import retention


class FakeDB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


@pytest.fixture()
def sweep(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(retention, "SessionLocal", lambda: db)
    for name in (
        "reconcile_orphaned_adk_rows",
        "purge_empty_stale_sessions", "purge_assistant_edit_logs", "purge_studio_deletions",
        "clear_post_generation_requests",
    ):
        monkeypatch.setattr(retention, name, lambda *_args: 0)
    for name in ("purge_email_provider_events", "redact_stripe_event_payloads", "purge_expired_trial_channels"):
        monkeypatch.setattr(edition_data, name, lambda *_args: 0, raising=False)  # the cloud edition's
    return db


def test_multiple_batches_commit_until_short_batch(sweep, monkeypatch):
    calls = iter((5000, 5000, 120))
    monkeypatch.setattr(retention, "expire_assistant_edit_content", lambda *_args: next(calls))
    stats = retention.enforce_retention.run()
    assert stats["assistant_edit_content_expired"] == 10_120
    assert sweep.commits == 8  # three edit batches, three metadata purges, compliance, empty-session
    assert sweep.rollbacks == 0 and sweep.closed


def test_second_batch_failure_keeps_first_committed_total(sweep, monkeypatch):
    calls = iter((5000, RuntimeError("second batch failed")))

    def expire(*_args):
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(retention, "expire_assistant_edit_content", expire)
    stats = retention.enforce_retention.run()
    assert stats["assistant_edit_content_expired"] == 5000
    assert sweep.commits == 6 and sweep.rollbacks == 1 and sweep.closed


def test_edit_sweep_stops_at_twenty_batches(sweep, monkeypatch, caplog):
    calls = []

    def expire(*_args):
        calls.append(1)
        return retention.ASSISTANT_EDIT_BATCH

    monkeypatch.setattr(retention, "expire_assistant_edit_content", expire)
    stats = retention.enforce_retention.run()
    assert len(calls) == retention.ASSISTANT_EDIT_MAX_BATCHES == 20
    assert stats["assistant_edit_content_expired"] == 100_000
    assert sweep.commits == 25 and sweep.closed
    backlog = [r for r in caplog.records if getattr(r, "failure_kind", "") == "retention_assistant_edit_backlog"]
    assert len(backlog) == 1 and backlog[0].levelno == logging.ERROR
    assert backlog[0].rows == 100_000 and backlog[0].batches == 20


def test_short_last_batch_logs_no_backlog(sweep, monkeypatch, caplog):
    monkeypatch.setattr(retention, "expire_assistant_edit_content", lambda *_args: 7)
    retention.enforce_retention.run()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_metadata_purges_are_bounded_and_use_ninety_day_cutoff(sweep, monkeypatch, caplog):
    cutoffs = {}

    def purge(name):
        def run(_db, cutoff, batch):
            cutoffs.setdefault(name, []).append(cutoff)
            return batch
        return run

    monkeypatch.setattr(retention, "purge_studio_deletions", purge("deletions"))
    monkeypatch.setattr(retention, "purge_assistant_edit_logs", purge("logs"))
    monkeypatch.setattr(retention, "expire_assistant_edit_content", purge("content"))
    stats = retention.enforce_retention.run()
    cap, batch = retention.STUDIO_METADATA_MAX_BATCHES, retention.STUDIO_METADATA_BATCH
    assert len(cutoffs["deletions"]) == len(cutoffs["logs"]) == cap
    assert stats["studio_deletions_deleted"] == stats["assistant_edit_logs_deleted"] == cap * batch
    now = datetime.now(timezone.utc)
    assert abs(now - timedelta(days=retention.RETENTION_DAYS) - cutoffs["deletions"][0]) < timedelta(minutes=1)
    assert abs(now - timedelta(days=6) - cutoffs["content"][0]) < timedelta(minutes=1)
    kinds = {getattr(r, "failure_kind", None) for r in caplog.records}
    assert {"retention_studio_deletions_backlog", "retention_assistant_edit_logs_backlog"} <= kinds
