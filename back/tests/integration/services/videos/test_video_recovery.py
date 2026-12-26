"""Lost countdowns, bounded read-side failure, and late completion without a second submit."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models.video_generation import VideoGeneration
from app.services.plan_limits.generation_holds import generation_holds
from app.services.videos import generate, jobs, pipeline, recovery
from app.services.videos.generate import JobStatus, VideoFailure
from tests.integration.services.videos.test_video_jobs import (
    _ask, _assets, _funded, _ledger, _submitted, provider, queue, r2,  # noqa: F401
)
from tests.support.fakes.redis import fake_redis  # noqa: F401

#: Seconds past the storage grace of a made clip, and the absolute line of an open row.
PAST_GRACE = pipeline.POLL_DEADLINE.total_seconds() + 1
STALE = pipeline.VIDEO_STALE_AFTER.total_seconds()

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("fake_redis")]


def age(db, row, seconds):
    row.submitted_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    db.commit()
    db.refresh(row)


def test_read_recovers_a_lost_countdown_in_30_seconds_without_another_submit(db, queue, provider, fake_redis):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    age(db, row, 31)
    polls = len(queue["poll"])
    jobs.get_generation(db, user.id, row.id)
    jobs.get_generation(db, user.id, row.id)
    assert queue["poll"][polls:] == [(str(row.id), 0)]
    assert len(provider["submits"]) == 1

    provider["status"] = JobStatus("in_progress", None, None, None)
    assert pipeline.run_poll(db, row.id) == "pending"
    healthy_polls = len(queue["poll"])
    jobs.get_generation(db, user.id, row.id)
    assert len(queue["poll"]) == healthy_polls  # worker renewed the shared heartbeat
    fake_redis.delete(f"video:recover:{row.id}")  # lost worker's heartbeat expires
    assert pipeline.revive(db, row)
    assert len(queue["poll"]) == healthy_polls + 1


@pytest.mark.parametrize("claimed_ago", [6, 11])
def test_a_claimed_job_still_being_prepared_stays_open_past_five_minutes(db, queue, provider, claimed_ago):
    user = _funded(db)
    row, _ = _ask(db, user)
    row.status = "running"
    row.created_at = datetime.now(timezone.utc) - timedelta(minutes=20)  # it waited in the queue first
    row.started_at = datetime.now(timezone.utc) - timedelta(minutes=claimed_ago)
    db.commit()
    read = jobs.get_generation(db, user.id, row.id)
    assert (read.status, read.error_code) == ("running", None)
    assert generation_holds(db, user.id) == read.price_credits
    assert not provider["submits"] and len(queue["submit"]) == 1 and not queue["poll"]


@pytest.mark.parametrize("stage, minutes", [("queued", 6), ("running", 12)])
def test_job_without_provider_id_times_out_never_resubmitted(db, queue, provider, stage, minutes):
    user = _funded(db)
    row, _ = _ask(db, user)
    row.status = stage
    row.created_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    row.started_at = row.created_at if stage == "running" else None
    db.commit()
    read = jobs.get_generation(db, user.id, row.id)
    assert (read.status, read.error_code, read.credits_charged) == ("failed", "timeout", 0)
    assert not provider["submits"] and len(queue["submit"]) == 1 and not queue["poll"]


def test_a_clip_keeps_room_past_its_fitted_run_and_a_living_finalizer_is_left_alone(db, queue, provider):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    row.model, row.duration_s, row.resolution = "x-ai/grok-imagine-video-1.5-lite", 8, "480p"
    assert recovery.poll_deadline(row).total_seconds() == 300  # 4 x its short fit, never under 5 minutes
    row.model, row.resolution = "bytedance/seedance-2.6", "720p"
    assert recovery.poll_deadline(row).total_seconds() == 3300  # its own wait: a long 1080p clip runs past 20 minutes
    row.status = "finalizing"
    row.submitted_at = datetime.now(timezone.utc) - timedelta(minutes=15)
    row.finalize_claimed_at = datetime.now(timezone.utc) - timedelta(seconds=200)
    db.commit()
    polls = len(queue["poll"])
    assert jobs.get_generation(db, user.id, row.id).status == "finalizing"
    assert len(queue["poll"]) == polls


def test_duplicate_poll_ends_without_growing_a_second_chain(db, queue, provider, monkeypatch):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    gid = row.id

    def status(job_id):
        assert pipeline.run_poll(db, gid) == "skipped"
        return JobStatus("in_progress", None, None, None)

    monkeypatch.setattr(generate, "status", status)
    polls = len(queue["poll"])
    assert pipeline.run_poll(db, gid) == "pending"
    assert len(queue["poll"]) == polls + 1


def test_absolute_deadline_cannot_close_a_finalizer_reclaimed_after_the_read_snapshot(db, queue, provider):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    age(db, row, 1860)
    row.status = "finalizing"
    row.finalize_claimed_at = datetime.now(timezone.utc)  # a fresh worker won before the UPDATE
    db.commit()
    values = pipeline._values(row)
    assert not recovery.timeout_running(db, row.id, values, status="finalizing")
    db.refresh(row)
    assert row.status == "finalizing" and row.error_code is None
