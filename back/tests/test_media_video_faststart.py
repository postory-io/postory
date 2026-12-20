"""A confirmed video gets its facts read and, if needed, fast-start.

Through the real confirm route and the moto fake of R2: the moov is read by
range, the facts land on the row and in the response, a moov-at-end file is
queued for the remux, and the remux rewrites the object with moov before mdat.
"""

import pytest

from app.config import settings
from app.services import media_video
from tests.factories import make_post, make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.unit.services.test_video_container import (
    already_faststart,
    box,
    moov_at_end,
    top_level,
)

pytestmark = pytest.mark.integration


def _video_row(db, user, data: bytes, r2, *, mime="video/quicktime"):
    post = make_post(db, user, status="draft")
    media = make_post_media(
        db, post, status="pending", media_type="video", mime_type=mime, file_size=len(data)
    )
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=data)
    return post, media


def _object(r2, key: str) -> bytes:
    return r2.get_object(Bucket=settings.r2_bucket_name, Key=key)["Body"].read()


def test_confirm_reads_the_facts_and_queues_a_moov_at_end_video(
    client, db, user, as_user, r2, monkeypatch
):
    queued = []
    monkeypatch.setattr(media_video, "queue_faststart", queued.append)
    post, media = _video_row(db, user, moov_at_end(seconds=360, width=1280, fps=30), r2)

    resp = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["duration_seconds"] == pytest.approx(360)
    assert (body["width"], body["height"]) == (1280, 720)
    assert body["frame_rate"] == pytest.approx(30)
    db.refresh(media)
    assert media.duration_seconds == pytest.approx(360)
    assert queued == [media.id]


def test_confirm_does_not_queue_an_already_faststart_video(client, db, user, as_user, r2, monkeypatch):
    queued = []
    monkeypatch.setattr(media_video, "queue_faststart", queued.append)
    post, media = _video_row(db, user, already_faststart(), r2, mime="video/mp4")

    resp = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert resp.status_code == 200, resp.text
    assert resp.json()["duration_seconds"] == pytest.approx(10)
    assert queued == []


def test_a_file_that_holds_no_movie_is_refused_and_dropped(client, db, user, as_user, r2, monkeypatch):
    # Text named .mp4 became a post's video and failed at the network.
    queued = []
    monkeypatch.setattr(media_video, "queue_faststart", queued.append)
    post, media = _video_row(db, user, b"not a movie at all" * 4, r2)
    db.commit()  # the refused request rolls back

    resp = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "unreadable_video"
    assert resp.json()["detail"] == "This video file is damaged or not a real video. Try exporting it again."
    db.refresh(media)
    assert media.status == "pending" and media.asset_id is None
    assert "Contents" not in r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=media.r2_key)
    assert queued == []


@pytest.mark.parametrize("broken", ["odd moov", "storage"])
def test_a_movie_we_cannot_read_still_confirms(client, db, user, as_user, r2, monkeypatch, broken):
    # Our limits and a storage error are no damage: the file is kept, its facts unknown.
    queued = []
    monkeypatch.setattr(media_video, "queue_faststart", queued.append)
    data = box(b"ftyp", b"qt  ") + box(b"moov", box(b"cmov", bytes(8)))
    post, media = _video_row(db, user, data, r2)
    if broken == "storage":
        def down(*_a, **_k):
            raise RuntimeError("storage is down")

        monkeypatch.setattr(media_video.r2_storage, "read_range", down)

    resp = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert resp.status_code == 200, resp.text
    assert resp.json()["duration_seconds"] is None
    assert resp.json()["status"] == "uploaded"
    assert queued == []


def test_the_remux_rewrites_the_object_with_moov_before_mdat(db, user, r2):
    original = moov_at_end()
    _, media = _video_row(db, user, original, r2)
    media.status = "uploaded"
    db.commit()

    assert media_video.make_faststart(db, media.id) is True

    stored = _object(r2, media.r2_key)
    assert top_level(stored) == [b"ftyp", b"wide", b"moov", b"mdat"]
    assert len(stored) == len(original)


def test_the_remux_leaves_an_already_faststart_object_unchanged(db, user, r2):
    original = already_faststart()
    _, media = _video_row(db, user, original, r2, mime="video/mp4")
    media.status = "uploaded"
    db.commit()

    assert media_video.make_faststart(db, media.id) is False
    assert _object(r2, media.r2_key) == original


def test_the_remux_survives_parts_arriving_out_of_order(db, user, r2, monkeypatch):
    # Past 8 MB boto writes each part as it arrives: the cursor ends after the
    # last one finished, not at the end of the file (Threads).
    original = moov_at_end()
    _, media = _video_row(db, user, original, r2)
    media.status = "uploaded"
    db.commit()
    half = len(original) // 2

    def tail_first(key, fileobj, bucket=None):
        data = _object(r2, key)
        fileobj.seek(half)
        fileobj.write(data[half:])
        fileobj.seek(0)
        fileobj.write(data[:half])

    monkeypatch.setattr(media_video.r2_storage, "download_fileobj", tail_first)

    assert media_video.make_faststart(db, media.id) is True
    assert top_level(_object(r2, media.r2_key)) == [b"ftyp", b"wide", b"moov", b"mdat"]


def test_before_a_send_a_stored_moov_at_end_video_is_made_fast_start(db, user, r2, monkeypatch):
    # A file the upload's remux left as uploaded (a lost queue, the
    # >8 MB bug) is fixed when a send that needs it reads it — once.
    original = moov_at_end()
    _, media = _video_row(db, user, original, r2)
    media.status = "uploaded"
    db.commit()

    assert media_video.ensure_faststart(media.id, media.r2_key) is True
    assert top_level(_object(r2, media.r2_key)) == [b"ftyp", b"wide", b"moov", b"mdat"]

    downloads = []
    monkeypatch.setattr(media_video.r2_storage, "download_fileobj", lambda *a, **k: downloads.append(a))
    assert media_video.ensure_faststart(media.id, media.r2_key) is False
    assert downloads == []  # already fast-start: a few ranged reads, no download


def test_before_a_send_an_unreadable_object_goes_as_it_is(db, user, r2):
    _, media = _video_row(db, user, b"not a video at all", r2)
    media.status = "uploaded"
    db.commit()

    assert media_video.ensure_faststart(media.id, media.r2_key) is False
    assert media_video.ensure_faststart(media.id, "no/such/key.mp4") is False
