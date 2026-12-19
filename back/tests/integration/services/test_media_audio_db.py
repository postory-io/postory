"""Audio files through the real routes, the database and the moto fake of R2:
a Media-page upload and a composer upload are audio and get
their length on the worker, the library file owns that length (an attachment
made before the task ends gets it too, and an attach copies it fresh), the
library's byte save, and the preflight judging audio once per part."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import update

from app.config import settings
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import media_audio
from tests.factories import make_post, make_post_media
from tests.factories.connections import make_connection
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.unit.services.test_media_audio import mp3_bytes, wav_bytes

pytestmark = pytest.mark.integration


@pytest.fixture()
def queued(monkeypatch):
    """The length reads queued, by (kind, id), instead of a broker."""
    calls: list[tuple[str, str]] = []

    class Task:
        @staticmethod
        def delay(kind, row_id):
            calls.append((kind, row_id))

    monkeypatch.setattr("app.tasks.media_audio.read_audio_facts", Task)
    return calls


def _library_upload(client, as_user, r2, db, data: bytes, name="show.mp3", mime="audio/mpeg") -> dict:
    started = client.post("/api/media-library/upload", headers=as_user, json={
        "file_name": name, "mime_type": mime, "file_size": len(data),
    })
    assert started.status_code == 200, started.text
    asset = db.get(MediaAsset, started.json()["asset_id"])
    r2.put_object(Bucket=settings.r2_bucket_name, Key=asset.r2_key, Body=data)
    confirmed = client.post(f"/api/media-library/{asset.id}/confirm", headers=as_user)
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def test_a_media_page_mp3_is_audio_and_gets_its_length_on_the_worker(client, db, user, as_user, r2, queued):
    body = _library_upload(client, as_user, r2, db, mp3_bytes(frames=80))
    assert body["media_type"] == "audio" and body["duration_seconds"] is None
    assert queued == [("asset", body["id"])]

    seconds = media_audio.store_audio_facts(db, "asset", uuid.UUID(body["id"]))

    assert seconds == pytest.approx(2.09, abs=0.02)
    listed = client.get("/api/media-library?type=audio", headers=as_user).json()["items"]
    assert [(item["id"], item["duration_seconds"]) for item in listed] == [(body["id"], seconds)]


def test_a_library_upload_over_50_mb_is_refused(client, as_user):
    refused = client.post("/api/media-library/upload", headers=as_user, json={
        "file_name": "long.wav", "mime_type": "audio/wav", "file_size": 50 * 1024 * 1024 + 1,
    })
    assert refused.status_code == 413 and refused.json()["detail"] == "File too large. Max 50MB for audio"


def test_a_composer_audio_writes_its_length_on_its_library_file_and_row(client, db, user, as_user, r2, queued):
    data = wav_bytes(seconds=3.0)
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending", media_type="audio", mime_type="audio/wav",
                            file_size=len(data), file_name="voice.wav")
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=data)

    confirmed = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert confirmed.status_code == 200, confirmed.text
    assert queued == [("media", str(media.id))]
    db.expire_all()
    asset_id = db.get(PostMedia, media.id).asset_id
    assert asset_id is not None
    assert media_audio.store_audio_facts(db, "media", media.id) == pytest.approx(3.0)
    db.expire_all()
    assert db.get(PostMedia, media.id).duration_seconds == pytest.approx(3.0)
    assert db.get(MediaAsset, asset_id).duration_seconds == pytest.approx(3.0)


def test_an_attachment_made_before_the_task_ends_gets_the_length(client, db, user, as_user, r2, queued):
    asset = _library_upload(client, as_user, r2, db, wav_bytes(seconds=1.5), name="jingle.wav", mime="audio/wav")
    post = make_post(db, user, status="draft")
    attached = client.post(f"/api/posts/{post.id}/media/from-library", headers=as_user,
                           json={"asset_id": asset["id"]})
    assert attached.status_code == 200, attached.text
    assert attached.json()["duration_seconds"] is None  # the task has not run yet

    media_audio.store_audio_facts(db, "asset", uuid.UUID(asset["id"]))

    db.expire_all()
    assert db.get(PostMedia, uuid.UUID(attached.json()["id"])).duration_seconds == pytest.approx(1.5)


def test_an_attach_copies_the_length_stored_after_the_caller_loaded_the_file(db, user, r2, queued):
    """Deterministic: the file is preloaded with no length, the task's write lands
    (as its own commit would), and the attach still copies the stored value."""
    from app.services.media_library_attach import attach_from_library

    asset = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/a.mp3", public_url="",
                       media_type="audio", mime_type="audio/mpeg", file_size=100, file_name="a.mp3",
                       status="uploaded", keep_in_library=True, source="upload")
    db.add(asset)
    db.commit()
    preloaded = db.get(MediaAsset, asset.id)
    assert preloaded.duration_seconds is None
    db.execute(update(MediaAsset).where(MediaAsset.id == asset.id).values(duration_seconds=12.5)
               .execution_options(synchronize_session=False))
    assert preloaded.duration_seconds is None  # the caller's copy is stale

    post = make_post(db, user, status="draft")
    row = attach_from_library(db, user, post.id, asset.id)

    assert row.duration_seconds == pytest.approx(12.5)


def test_a_file_gone_before_the_task_runs_is_left_alone(db, user, r2, queued):
    assert media_audio.store_audio_facts(db, "asset", uuid.uuid4()) is None
    assert media_audio.store_audio_facts(db, "media", uuid.uuid4()) is None


def test_the_library_saves_bytes_the_server_holds(db, user, r2):
    import io

    from app.services.media_library_uploads import save_file

    db.commit()  # save_file commits and rolls back the caller's session
    data = mp3_bytes(frames=40)
    asset, duplicate = save_file(db, user, data, file_name="Speech take 1.mp3", mime_type="audio/mpeg",
                                 source="connector")
    assert not duplicate
    assert (asset.media_type, asset.source, asset.keep_in_library, asset.status) == ("audio", "connector", True,
                                                                                    "uploaded")
    assert asset.file_name == "Speech take 1.mp3" and asset.duration_seconds == pytest.approx(1.045, abs=0.01)
    assert asset.content_etag == hashlib.md5(data, usedforsecurity=False).hexdigest()
    stored = r2.get_object(Bucket=settings.r2_bucket_name, Key=asset.r2_key)["Body"].read()
    assert stored == data

    again, duplicate = save_file(db, user, io.BytesIO(data), file_name="copy.mp3", mime_type="audio/mpeg",
                                 source="connector")
    assert duplicate and again.id == asset.id


def test_the_preflight_judges_audio_once_and_first(db, user):
    from app.services.publish_media_preflight import collect_media_issues

    post = make_post(db, user, status="draft")
    make_post_media(db, post, status="uploaded", media_type="audio", mime_type="audio/mpeg", file_name="a.mp3")
    connections = [make_connection(db, user, platform=name) for name in ("x", "linkedin", "mastodon", "telegram")]

    issues = collect_media_issues(db, post, connections)

    assert [(issue.code, issue.fields["platform"]) for issue in issues] == [
        ("audio_not_supported", "x"), ("audio_not_supported", "linkedin")]
    assert issues[0].message == "X does not take audio files. Audio goes to: Mastodon, Telegram."


def test_a_spooled_audio_body_gets_its_length_though_the_upload_closes_it(db, user, r2, monkeypatch, caplog):
    """boto's upload_fileobj closes the file it sent: the length is read before the PUT."""
    import logging
    import tempfile

    from app.services import r2_storage
    from app.services.media_library_uploads import save_file

    sent = r2_storage.upload_fileobj

    def upload_then_close(key, body, mime):
        sent(key, body, mime)
        body.close()

    monkeypatch.setattr(r2_storage, "upload_fileobj", upload_then_close)
    db.commit()
    data = mp3_bytes(frames=40)
    body = tempfile.SpooledTemporaryFile(max_size=16)  # rolled to disk, as a fetched file is
    body.write(data)
    with caplog.at_level(logging.INFO, logger="app.services.media_audio"):
        asset, duplicate = save_file(db, user, body, file_name="Spooled.mp3", mime_type="audio/mpeg",
                                     source="connector")
    assert not duplicate and asset.duration_seconds == pytest.approx(1.045, abs=0.01)
    assert "Audio facts not read" not in caplog.text
