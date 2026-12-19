"""Edit from Media: a made file's preview carries what made it — the
settings, the model it is made with now and every input, each still there or gone — and the Media
page's Generate image lands in the library (``POST /api/images/generate`` with ``target: "library"``)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_folder import MediaFolder
from app.models.video_generation import VideoGeneration
from app.services.images import jobs as image_jobs
from app.services.images.models import IMAGE_MODELS
from tests.factories import make_credit_purchase, make_post
from tests.integration.api.test_media_library_filters import _asset
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration
LIBRARY = "/api/media-library"
NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


def _chat_photo(db, user, *, expired=False, mime="image/jpeg"):
    row = ChatAttachment(
        id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/chat/{uuid.uuid4()}.jpg", incoming_key=f"chat-incoming/{user.id}/{uuid.uuid4()}",
        public_url="https://cdn/chat",
        mime_type=mime, file_size=100, status="uploaded",
        expires_at=datetime.now(timezone.utc) + (timedelta(days=-1) if expired else timedelta(days=10)),
    )
    db.add(row)
    db.flush()
    return row


def _video(db, user, asset, **over):
    row = VideoGeneration(
        id=uuid.uuid4(), user_id=user.id, status="succeeded", model="google/veo-3.1-fast", prompt="A cat jumps",
        sent_prompt="One shot: a cat jumps", aspect="9:16", duration_s=4, resolution="720p", sound=True,
        target="library", price_credits=Decimal("30"), idempotency_key=uuid.uuid4(),
        asset_id=asset.id, **over,
    )
    db.add(row)
    db.flush()
    return row


def test_a_made_videos_detail_carries_its_settings_and_inputs(client, db, user, second_user, as_user):
    made = _asset(db, user, "made.mp4", media_type="video", source="ai")
    start = _asset(db, user, "start.jpg", minutes=1)
    gone = _chat_photo(db, user, expired=True)
    clip = _asset(db, user, "clip.mp4", minutes=2, media_type="video")
    clip.duration_seconds = 6.5
    theirs = _asset(db, second_user, "theirs.mp4", media_type="video")
    _video(db, user, made, start_ref={"kind": "library", "id": str(start.id)},
           end_ref={"kind": "chat_photo", "id": str(gone.id)},
           reference_videos=[{"kind": "library", "id": str(clip.id), "seconds": 6.5},
                             {"kind": "library", "id": str(theirs.id), "seconds": 3}])
    db.commit()

    ai = client.get(f"{LIBRARY}/{made.id}", headers=as_user).json()["ai"]
    assert ai["kind"] == "video" and ai["model_name"] == "Veo 3.1 Fast"
    # A retired model's clip is edited on the model that stands in for it; its own name stays.
    assert ai["current_model_id"] == "x-ai/grok-imagine-video-1.5-lite"
    assert "template_id" not in ai
    assert (ai["aspect"], ai["duration_s"], ai["resolution"], ai["sound"]) == ("9:16", 4, "720p", True)
    assert ai["prompt"] == "A cat jumps" and ai["sent_prompt"] == "One shot: a cat jumps"
    inputs = {(i["role"], i["id"]): i for i in ai["inputs"]}
    first = inputs[("start", str(start.id))]
    assert first["available"] and first["url"] == start.public_url and first["asset_id"] == str(start.id)
    end = inputs[("end", str(gone.id))]
    assert not end["available"] and end["url"] is None  # expired: shown as gone
    ref = inputs[("reference", str(clip.id))]
    assert ref["available"] and ref["media_type"] == "video" and ref["seconds"] == 6.5
    other = inputs[("reference", str(theirs.id))]
    assert not other["available"] and other["url"] is None  # never another user's file


def test_a_made_images_detail_carries_its_input_photos(client, db, user, as_user):
    made = _asset(db, user, "made.jpg", source="ai")
    photo = _chat_photo(db, user)
    db.add(ImageGeneration(
        id=uuid.uuid4(), user_id=user.id, prompt="Make it blue", model=NANO.id, aspect="4:5", resolution="1K",
        status="succeeded", price_credits=Decimal("6"), idempotency_key=uuid.uuid4(), asset_id=made.id,
        references=[{"kind": "chat_photo", "id": str(photo.id)}],
    ))
    db.commit()
    ai = client.get(f"{LIBRARY}/{made.id}", headers=as_user).json()["ai"]
    assert ai["kind"] == "image" and ai["current_model_id"] == NANO.id and ai["aspect"] == "4:5"
    assert [(i["role"], i["kind"], i["available"]) for i in ai["inputs"]] == [("photo", "chat_photo", True)]


def test_generate_image_into_the_library(client, db, user, as_user, store, monkeypatch):  # noqa: F811
    enqueued: list[str] = []
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: enqueued.append(gid))
    monkeypatch.setattr("app.services.images.generate.call_provider", lambda *a, **kw: __import__(
        "app.services.images.generate", fromlist=["ProviderImage"]).ProviderImage(
        data=encoded("PNG", (64, 64)), cost_usd=Decimal("0.0391")))
    monkeypatch.setattr("app.services.images.references.read_jpeg", lambda source: encoded("JPEG", (64, 64)))
    make_credit_purchase(db, user, credits=100)
    folder = MediaFolder(id=uuid.uuid4(), user_id=user.id, name="Edits")
    db.add(folder)
    base = _chat_photo(db, user)  # the web route takes a library file as its chat photo (chatPhotoFromLibrary)
    db.commit()
    body = {"target": "library", "folder_id": str(folder.id), "prompt": "make it blue", "model": NANO.id,
            "aspect": "1:1", "idempotency_key": str(uuid.uuid4()), "references": [{"kind": "chat_photo", "id": str(base.id)}],
            "source": "media_edit"}
    started = client.post("/api/images/generate", headers=as_user, json=body)
    assert started.status_code == 202, started.text
    gid = started.json()["id"]
    row = db.get(ImageGeneration, uuid.UUID(gid))
    assert row.to_library and row.folder_id == folder.id and row.post_id is None and enqueued == [gid]

    image_jobs.run_generation(db, row.id)
    done = client.get(f"/api/images/generations/{gid}", headers=as_user).json()
    assert done["status"] == "succeeded" and done["media"] is None, done["error_code"]
    assert done["asset_id"] and done["asset_url"]

    post = make_post(db, user)
    db.commit()
    mixed = client.post("/api/images/generate", headers=as_user,
                        json={**body, "post_id": str(post.id), "idempotency_key": str(uuid.uuid4())})
    assert mixed.status_code == 422 and mixed.json()["detail"]["code"] in {"library_takes_no_post", "folder_takes_library"}
    no_post = client.post("/api/images/generate", headers=as_user, json={
        "prompt": "a lime", "model": NANO.id, "aspect": "1:1", "idempotency_key": str(uuid.uuid4())})
    assert no_post.status_code == 422 and no_post.json()["detail"] == {"code": "post_required"}
