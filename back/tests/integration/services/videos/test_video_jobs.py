"""An AI video from the request to the library and its one charge.

The request's coded refusals before any provider call; the hourly and running limits;
the credit check against the shown price less every open hold; idempotency; the
submit (prompt writer, frames, job id, first poll); the poll (re-enqueue, 20-min
timeout, a failed job); the finalisation into the library and the charge
(min(actual, shown), shown with no cost); and the durable replay: a worker interrupted
right after each storage helper's own commit, after the media is confirmed and after the
charge, taken over, makes one file, one reservation and one charge — also with the
library's room for exactly one. ``generate.submit/status/download`` and the prompt
writer are stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services import media_library_uploads
from app.services.coded_http_error import CodedHTTPException
from app.services.plan_limits import CreditShortfall
from app.services.plan_limits.generation_holds import VIDEO_STALE_AFTER, generation_holds
from app.services.publish_credits import publish_credits_available
from app.services.videos import generate, jobs, pipeline, prompt_writer, store
from app.services.videos.generate import JobStatus, VideoFailure
from app.services.videos.models import DEFAULT_MODEL, VIDEO_MODELS, credits_for, price_credits
from app.services.videos.inputs import _PHOTO_ONLY_PROMPT, plain_prompt
from tests.factories import auth_headers, make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.services.test_video_container import moov_at_end

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("fake_redis")]

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
MP4 = moov_at_end(seconds=1, width=480, height=480)
COST = Decimal("0.02")


class WorkerDied(Exception):
    """A worker killed mid-step (its open transaction is lost; its commits stay)."""


@pytest.fixture()
def queue(monkeypatch):
    q = {"submit": [], "poll": []}
    monkeypatch.setattr(jobs, "enqueue_submit", lambda gid, **kw: q["submit"].append(str(gid)))
    monkeypatch.setattr(jobs, "enqueue_poll", lambda gid, countdown: q["poll"].append((str(gid), countdown)))
    return q


@pytest.fixture()
def provider(monkeypatch):
    state = {"submits": [], "status": JobStatus("completed", None, COST, None), "downloads": 0,
             "written": prompt_writer.Written("A cat stretches on a sunny desk. No text on screen.", None),
             "writer_calls": []}

    def submit(body):
        state["submits"].append(body)
        return "job-1"

    def status(job_id):
        result = state["status"]
        if isinstance(result, Exception):
            raise result
        return result

    def download(job_id, dest_path, max_bytes=None, *, url=None, client=None):
        state["downloads"] += 1
        with open(dest_path, "wb") as fh:
            fh.write(MP4)
        return len(MP4)

    def write(words, post_text=None, frames=(), **_):
        state["writer_calls"].append((words, tuple(frames)))
        return state["written"]

    monkeypatch.setattr(generate, "submit", submit)
    monkeypatch.setattr(generate, "status", status)
    monkeypatch.setattr(generate, "download", download)
    monkeypatch.setattr(prompt_writer, "write", write)
    return state


def _funded(db, credits=100):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    return user


def _ask(db, user, **over):
    args = dict(model=GROK.id, prompt="a cat on a desk", aspect="1:1", duration_s=1, resolution="480p",
                idempotency_key=uuid.uuid4())
    args.update(over)
    return jobs.request_generation(db, user, **args)


def _shown() -> int:
    return price_credits(GROK, resolution="480p", aspect="1:1", seconds=1, sound=True)


def _ledger(db, user):
    from app.models.credit_transaction import CreditTransaction

    return db.query(CreditTransaction).filter(
        CreditTransaction.user_id == user.id, CreditTransaction.kind == "video").all()


def _assets(db, user):
    return db.query(MediaAsset).filter(MediaAsset.user_id == user.id).all()


def _age_claim(db, row_id, minutes=11):
    db.query(VideoGeneration).filter(VideoGeneration.id == row_id).update(
        {"finalize_claimed_at": datetime.now(timezone.utc) - timedelta(minutes=minutes)})
    db.commit()


def _submitted(db, user, queue, provider, **over):
    row, created = _ask(db, user, **over)
    assert created and queue["submit"] == [str(row.id)]
    assert pipeline.run_submit(db, row.id) == "running"
    return db.get(VideoGeneration, row.id)


# --------------------------------------------------------------------------- request


@pytest.mark.parametrize("over, code", [
    (dict(prompt="  "), "prompt_required"),
    (dict(prompt="x" * 2001), "prompt_too_long"),
    (dict(model="no/such"), "model_unknown"),
    (dict(duration_s=40), "duration_not_supported"),
    (dict(aspect="4:3"), "aspect_not_supported"),
    (dict(resolution="4K"), "resolution_not_supported"),
    (dict(end_ref={"kind": "library", "id": str(uuid.uuid4())}), "frame_not_supported"),
    (dict(start_ref={"kind": "library", "id": str(uuid.uuid4())}), "reference_unavailable"),
    (dict(target="post"), "post_required"),
    (dict(target="chat"), "session_required"),
    (dict(target="chat", session_id="s1", folder_id=uuid.uuid4()), "chat_takes_no_post"),
    (dict(target_unplaced=True), "library_takes_no_post"),
    (dict(target="elsewhere"), "unknown_target"),
])
def test_a_refusal_is_coded_before_any_call_and_writes_nothing(db, queue, provider, over, code):
    user = _funded(db)
    with pytest.raises(HTTPException) as raised:
        _ask(db, user, **over)
    assert raised.value.status_code == 422 and raised.value.detail == {"code": code}
    assert db.query(VideoGeneration).filter(VideoGeneration.user_id == user.id).count() == 0
    assert queue["submit"] == [] and provider["submits"] == []


def test_the_same_key_answers_the_same_row_and_enqueues_once(db, queue, provider):
    user = _funded(db)
    key = uuid.uuid4()
    first, created = _ask(db, user, idempotency_key=key)
    again, created_again = _ask(db, user, idempotency_key=key)
    assert created and not created_again and again.id == first.id
    assert queue["submit"] == [str(first.id)]


def test_ten_starts_an_hour_then_rate_limited(db, queue, provider):
    user = _funded(db, credits=1000)
    for _ in range(jobs.HOURLY_LIMIT):
        db.add(VideoGeneration(user_id=user.id, model=GROK.id, aspect="1:1", duration_s=1, resolution="480p",
                               target="library", status="failed", error_code="timeout",
                               price_credits=Decimal("4"), idempotency_key=uuid.uuid4()))
    db.commit()
    with pytest.raises(CodedHTTPException) as raised:
        _ask(db, user)
    assert raised.value.status_code == 429 and raised.value.code == "rate_limited"
    assert raised.value.fields["retry_after"] > 0


def test_four_running_at_once_then_too_many_running_and_a_stale_one_frees_its_place(db, queue, provider):
    user = _funded(db, credits=1000)
    for _ in range(jobs.RUNNING_LIMIT - 1):  # 4 since variants
        _ask(db, user)
    second, _ = _ask(db, user)
    with pytest.raises(CodedHTTPException) as raised:
        _ask(db, user)
    assert raised.value.status_code == 429 and raised.value.code == "too_many_running"
    db.query(VideoGeneration).filter(VideoGeneration.id == second.id).update(
        {"created_at": datetime.now(timezone.utc) - VIDEO_STALE_AFTER - timedelta(minutes=1)})
    db.commit()
    _, created = _ask(db, user)
    assert created


def test_a_later_take_that_does_not_start_never_refuses_the_ones_running(db, queue, provider, monkeypatch):
    """Answered as a refusal, the ask was started whole again and its first take paid twice."""
    user, key = _funded(db, credits=1000), uuid.uuid4()
    ask = {"model": GROK.id, "prompt": "A cat", "aspect": "1:1", "duration_s": 3, "resolution": "480p",
           "sound": False, "target": "library"}

    def full_after_one(gid, **_):
        if queue["submit"]:
            raise ConnectionError("queue down")
        queue["submit"].append(str(gid))

    monkeypatch.setattr(jobs, "enqueue_submit", full_after_one)
    started = jobs.request_variants(db, user, 2, idempotency_key=key, **ask)
    assert [row.status for row, _ in started] == ["queued", "failed"]
    again = jobs.request_variants(db, user, 2, idempotency_key=key, **ask)
    assert [row.id for row, _ in again] == [row.id for row, _ in started]
    assert not any(created for _, created in again) and len(queue["submit"]) == 1


def test_a_row_queued_near_the_line_then_claimed_is_live_while_its_submit_runs(db, queue, provider):
    """(2): the worker's claim (``started_at``) is a step of the stale clock. A row queued
    almost 30 min and then claimed holds its price, keeps its running place, is never closed, and its offer is
    never started again while the submit runs; once the claim itself is past the line it is stale."""
    user = _funded(db, credits=1000)
    offer = uuid.uuid4()
    row, _ = _ask(db, user, offer_id=offer)
    now = datetime.now(timezone.utc)
    db.query(VideoGeneration).filter(VideoGeneration.id == row.id).update(
        {"status": "running", "created_at": now - VIDEO_STALE_AFTER - timedelta(minutes=1),
         "started_at": now - timedelta(minutes=1)})  # claimed; no submitted_at yet
    db.commit()
    db.refresh(row)
    assert jobs.open_count(db, user.id) == 1 and generation_holds(db, user.id) == row.price_credits
    assert jobs.close_stale(db, [row]) == [] and jobs.close_stale(db, user_id=user.id) == []
    again, created = _ask(db, user, offer_id=offer)
    assert not created and again.id == row.id and len(queue["submit"]) == 1

    db.query(VideoGeneration).filter(VideoGeneration.id == row.id).update(
        {"started_at": now - VIDEO_STALE_AFTER - timedelta(minutes=1)})
    db.commit()
    assert jobs.open_count(db, user.id) == 0 and generation_holds(db, user.id) == 0
    retry, created = _ask(db, user, offer_id=offer)
    assert created and retry.id != row.id
    assert jobs.close_stale(db, user_id=user.id) == [row.id]


# --------------------------------------------------------------------------- submit and poll


def test_submit_writes_the_prompt_submits_and_polls_in_15_s(db, queue, provider):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    assert row.status == "running" and row.provider_job_id == "job-1" and row.submitted_at is not None
    assert row.sent_prompt == provider["written"].prompt
    body = provider["submits"][0]
    assert (body["model"], body["duration"], body["resolution"], body["aspect_ratio"]) == (GROK.id, 1, "480p", "1:1")
    assert "frame_images" not in body
    assert queue["poll"] == [(str(row.id), pipeline.POLL_EVERY_S)]


def test_a_writer_failure_sends_the_words_as_they_are(db, queue, provider):
    provider["written"] = None
    user = _funded(db, credits=1000)
    row = _submitted(db, user, queue, provider, model=None, duration_s=None, aspect=None, resolution=None,
                     prompt="our ramen")
    assert row.sent_prompt == "our ramen"
    assert provider["submits"][0]["prompt"] == VIDEO_MODELS[DEFAULT_MODEL].prompt_lead + "our ramen"


def test_a_photo_alone_with_no_words_is_brought_to_life():
    assert plain_prompt("") == _PHOTO_ONLY_PROMPT
    assert plain_prompt("a cat jumps") == "a cat jumps"


# --------------------------------------------------------------------------- finalize and charge


def _replayed(db, user, row, provider):
    """The dead worker's claim aged past the takeover; the next poll finishes it."""
    db.rollback()
    _age_claim(db, row.id)
    assert pipeline.run_poll(db, row.id) == "succeeded"
    db.refresh(row)
    assets = _assets(db, user)
    assert [a.id for a in assets] == [row.stored_asset_id] == [row.asset_id]
    assert assets[0].status == "uploaded" and assets[0].deleted_at is None
    ledger = _ledger(db, user)
    assert len(ledger) == 1 and float(-ledger[0].amount) == float(row.credits_charged) > 0
    return row


def _dies_after(monkeypatch, module, name):
    real = getattr(module, name)

    def wrapper(*args, **kwargs):
        monkeypatch.setattr(module, name, real)  # once: the replay runs the real one
        real(*args, **kwargs)
        raise WorkerDied(name)

    monkeypatch.setattr(module, name, wrapper)


def test_a_store_error_that_may_pass_is_polled_again_and_reuses_its_reservation(db, queue, provider, r2,
                                                                                monkeypatch):
    from app.services import r2_storage

    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    real = r2_storage.upload_fileobj
    monkeypatch.setattr(r2_storage, "upload_fileobj", lambda *a, **k: (_ for _ in ()).throw(OSError("r2 down")))
    assert pipeline.run_poll(db, row.id) == "pending"
    db.refresh(row)
    assert row.status == "running" and row.finalize_claimed_at is None and row.stored_asset_id
    monkeypatch.setattr(r2_storage, "upload_fileobj", real)
    assert pipeline.run_poll(db, row.id) == "succeeded"
    assert [a.id for a in _assets(db, user)] == [row.stored_asset_id]


def test_a_read_revives_a_dead_finalisation(db, queue, provider, r2):
    user = _funded(db)
    row = _submitted(db, user, queue, provider)
    db.query(VideoGeneration).filter(VideoGeneration.id == row.id).update(
        {"status": "finalizing", "finalize_claimed_at": datetime.now(timezone.utc) - timedelta(minutes=11)})
    db.commit()
    polls = len(queue["poll"])
    jobs.get_generation(db, user.id, row.id)
    assert queue["poll"][polls:] == [(str(row.id), 0)]


# --------------------------------------------------------------------------- routes


