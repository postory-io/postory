"""Generation telemetry describes the origin and stored bytes without private content."""

import uuid
from unittest.mock import MagicMock, Mock

import pytest

from app.models.image_generation import ImageGeneration
from app.services import analytics


def test_metadata_lookup_failure_cannot_fail_a_success(monkeypatch):
    db = MagicMock()
    db.get.side_effect = RuntimeError("metadata unavailable")
    monkeypatch.setattr("sqlalchemy.orm.object_session", lambda row: db)
    row = ImageGeneration(id=uuid.uuid4(), asset_id=uuid.uuid4())
    assert analytics.generation_output_properties(row) == {}
    db.rollback.assert_not_called()


def test_unmapped_legacy_object_cannot_break_tracking():
    assert analytics.generation_output_properties(object()) == {}


@pytest.mark.db
def test_failed_metadata_query_preserves_pending_work_and_the_transaction(db, monkeypatch):
    from sqlalchemy import text

    pending = ImageGeneration(id=uuid.uuid4(), asset_id=uuid.uuid4())
    db.add(pending)

    def failed_get(*args, **kwargs):
        db.connection().execute(text("SELECT * FROM generation_telemetry_missing_table"))

    monkeypatch.setattr(db, "get", failed_get)
    assert analytics.generation_output_properties(pending) == {}
    assert pending in db.new
    with db.no_autoflush:
        assert db.scalar(text("SELECT 1")) == 1


def test_old_image_with_unknown_provider_model_retains_requested_model(monkeypatch):
    from app.services.images import jobs

    capture = Mock()
    monkeypatch.setattr(analytics, "capture", capture)
    row = ImageGeneration(id=uuid.uuid4(), status="succeeded", model="requested/image", aspect="1:1")
    jobs.capture_generated(row, source=None)
    props = capture.call_args.kwargs["properties"]
    assert props["model"] is None and props["actual_model"] is None
    assert props["requested_model"] == "requested/image"


@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_only_successfully_stored_generations_get_a_success_event(monkeypatch, kind, status):
    from app.models.video_generation import VideoGeneration
    from app.services.images import jobs
    from app.services.videos import pipeline

    capture = Mock()
    monkeypatch.setattr(analytics, "capture", capture)
    if kind == "image":
        jobs.capture_generated(ImageGeneration(id=uuid.uuid4(), status=status), source="media")
    else:
        pipeline.capture_generated(VideoGeneration(id=uuid.uuid4(), status=status))
    capture.assert_not_called()
