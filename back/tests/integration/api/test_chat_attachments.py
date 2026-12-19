"""Chat photos: upload, confirm (re-encoded, no metadata, bounded), delete, purge."""

from __future__ import annotations

import io
import struct
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.services import media_quota
from app.services.chat_attachments import cleanup, registry, removal, sanitize, uploads
from app.services.task_redis import clear_task_keys, try_acquire_user_task
from tests.factories import auth_headers
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration
BUCKET = settings.r2_bucket_name


def jpeg_with_gps(size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, (200, 40, 40))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0112] = 6  # Orientation: rotate 90 CW to view
    gps = exif.get_ifd(0x8825)
    gps[2] = (50.0, 27.0, 0.0)  # GPSLatitude
    gps[1] = "N"
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif.tobytes())
    return out.getvalue()


def png_header_only(width: int, height: int) -> bytes:
    """A PNG whose header claims ``width`` x ``height`` (no pixel data worth decoding)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")


def gif(frames: int, size=(8, 8)) -> bytes:
    images = [Image.new("RGB", size, (255, 0, 0) if i % 2 else (0, 0, 255)) for i in range(frames)]
    out = io.BytesIO()
    images[0].save(out, format="GIF", save_all=True, append_images=images[1:], duration=50, loop=0,
                   comment=b"secret comment")
    return out.getvalue()


def start(client, headers, *, size=1000, mime="image/jpeg"):
    return client.post("/api/chat-attachments/upload", headers=headers, json={
        "file_name": "photo.jpg", "mime_type": mime, "file_size": size,
    })


def upload(client, db, r2, headers, body: bytes, *, mime="image/jpeg"):
    started = start(client, headers, mime=mime)
    assert started.status_code == 200, started.text
    photo_id = started.json()["attachment_id"]
    row = db.get(ChatAttachment, photo_id)
    r2.put_object(Bucket=BUCKET, Key=row.incoming_key, Body=body)
    return photo_id, row.incoming_key


def keys(r2, prefix: str) -> list[str]:
    return [o["Key"] for o in r2.list_objects_v2(Bucket=BUCKET, Prefix=prefix).get("Contents", [])]


def test_confirm_reencodes_without_exif_and_moves_out_of_incoming(client, db, user, as_user, r2):
    started = start(client, as_user)
    body = started.json()
    assert "X-Amz-Signature=" in body["upload_url"] and "X-Amz-Expires=900" in body["upload_url"]
    photo_id = body["attachment_id"]
    row = db.get(ChatAttachment, photo_id)
    assert row.incoming_key == f"chat-incoming/{user.id}/{photo_id}" and row.status == "pending"
    assert f"chat-incoming/{user.id}/{photo_id}" in body["upload_url"]
    # Not PUT yet.
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user).status_code == 410
    r2.put_object(Bucket=BUCKET, Key=row.incoming_key, Body=jpeg_with_gps())

    for _ in range(2):  # a replay answers the same photo
        confirmed = client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user)
        assert confirmed.status_code == 200, confirmed.text
    out = confirmed.json()
    db.refresh(row)
    final = row.r2_key
    assert final.startswith(f"{user.id}/library/")
    assert out["url"].endswith(final) and out["mime_type"] == "image/jpeg"
    # The orientation went into the pixels: 64x48 stands 48x64.
    assert (out["width"], out["height"]) == (48, 64)
    assert keys(r2, f"chat-incoming/{user.id}/") == []
    stored = r2.get_object(Bucket=BUCKET, Key=final)["Body"].read()
    assert out["file_size"] == len(stored)
    with Image.open(io.BytesIO(stored)) as img:
        exif = img.getexif()
        assert len(exif) == 0 and not exif.get_ifd(0x8825)
        assert "exif" not in img.info
    assert b"PhoneMaker" not in stored


def test_refusals_by_type_size_pixels_frames_and_time(client, db, user, as_user, r2, monkeypatch):
    assert start(client, as_user, mime="image/heic").json()["code"] == "chat_photo_type"
    assert start(client, as_user, mime="application/zip").status_code == 422
    too_big = start(client, as_user, size=uploads.MAX_IMAGE_SIZE + 1)
    assert too_big.status_code == 413 and too_big.json()["code"] == "chat_photo_too_large"

    def refused(body, code, mime="image/jpeg"):
        photo_id, incoming = upload(client, db, r2, as_user, body, mime=mime)
        response = client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user)
        assert response.json()["code"] == code, response.text
        # Refused and forgotten: no incoming object, no row.
        assert keys(r2, incoming) == [] and db.get(ChatAttachment, photo_id) is None
        db.expire_all()

    refused(b"not an image at all", "chat_photo_unreadable")
    refused(png_header_only(8000, 6000), "chat_photo_too_many_pixels", mime="image/png")  # 48 MP
    refused(gif(sanitize.MAX_GIF_FRAMES + 1), "chat_photo_too_many_frames", mime="image/gif")
    monkeypatch.setattr(sanitize, "MAX_GIF_PIXELS", 8 * 8 * 3)
    refused(gif(4), "chat_photo_too_many_frames", mime="image/gif")
    monkeypatch.setattr(sanitize, "PROCESS_DEADLINE_S", -1.0)
    refused(jpeg_with_gps(), "chat_photo_timeout")
    monkeypatch.setattr(sanitize, "PROCESS_DEADLINE_S", 20.0)
    # The real size is read, never the declared one: over the cap by a byte.
    monkeypatch.setattr(uploads, "MAX_IMAGE_SIZE", 1000)  # the declared size passes
    big = jpeg_with_gps((400, 300))
    assert len(big) > 1000
    refused(big, "chat_photo_too_large")


def test_gif_keeps_frames_drops_comment(client, db, as_user, r2):
    photo_id, _ = upload(client, db, r2, as_user, gif(3), mime="image/gif")
    out = client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user).json()
    assert out["mime_type"] == "image/gif"
    stored = r2.get_object(Bucket=BUCKET, Key=db.get(ChatAttachment, photo_id).r2_key)["Body"].read()
    with Image.open(io.BytesIO(stored)) as img:
        assert img.n_frames == 3 and "comment" not in img.info
    assert b"secret comment" not in stored


def test_quota_counts_chat_rows(client, db, user, as_user, r2):
    photo_id, _ = upload(client, db, r2, as_user, jpeg_with_gps())
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    used, _ = media_quota.count_upload_bytes_in_window(db, user.id, since)
    assert used == 1000  # the declared size while pending
    with patch.object(media_quota, "MAX_PENDING_UPLOADS_PER_USER", 1), \
            patch.object(media_quota.plan_limits, "enforcement_active", return_value=True):
        assert start(client, as_user).status_code == 429  # the pending chat row counts
    client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user)
    used, _ = media_quota.count_upload_bytes_in_window(db, user.id, since)
    assert used == db.get(ChatAttachment, photo_id).file_size


def test_delete_unsent_and_ownership(client, db, user, second_user, as_user, r2):
    photo_id, _ = upload(client, db, r2, as_user, jpeg_with_gps())
    client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user)
    final = db.get(ChatAttachment, photo_id).r2_key
    peer = auth_headers(second_user)
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=peer).status_code == 404
    assert client.delete(f"/api/chat-attachments/{photo_id}", headers=peer).status_code == 404
    assert client.delete(f"/api/chat-attachments/{photo_id}", headers=as_user).status_code == 204
    db.expire_all()
    # The file goes; the row stays removed (the daily quota still counts it).
    assert db.get(ChatAttachment, photo_id).status == "removed" and keys(r2, final) == [final]
    assert client.delete(f"/api/chat-attachments/{photo_id}", headers=as_user).status_code == 404


def _sent_photo(client, db, r2, user, as_user, fake_adk):
    photo_id, _ = upload(client, db, r2, as_user, jpeg_with_gps())
    client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user)
    sid = fake_adk.seed(user.id, state={"posts": []})
    row = db.get(ChatAttachment, photo_id)
    row.session_id, row.sent_at = sid, datetime.now(timezone.utc)
    db.commit()
    return photo_id, sid, row.r2_key


def test_delete_sent_photo_marks_it_removed_under_the_lease(client, db, user, as_user, r2, fake_adk, fake_redis):
    photo_id, sid, final = _sent_photo(client, db, r2, user, as_user, fake_adk)
    assert try_acquire_user_task(str(user.id), sid, "task-live")
    with patch("celery.result.AsyncResult", return_value=SimpleNamespace(status="STARTED")):
        busy = client.delete(f"/api/chat-attachments/{photo_id}", headers=as_user)
    assert busy.status_code == 409 and busy.json()["code"] == "generation_in_progress"
    assert keys(r2, final) == [final]  # nothing deleted during the turn
    clear_task_keys(str(user.id), sid, "task-live")

    assert client.delete(f"/api/chat-attachments/{photo_id}", headers=as_user).status_code == 204
    assert fake_adk.raw_state(user.id, sid)[registry.REMOVED_KEY] == [photo_id]
    db.expire_all()
    assert db.get(ChatAttachment, photo_id).status == "removed" and keys(r2, final) == [final]


def test_session_delete_purges_its_photos_only(client, db, user, as_user, r2, fake_adk, fake_redis):
    photo_id, sid, final = _sent_photo(client, db, r2, user, as_user, fake_adk)
    other_id, _ = upload(client, db, r2, as_user, jpeg_with_gps())
    client.post(f"/api/chat-attachments/{other_id}/confirm", headers=as_user)
    other_key = db.get(ChatAttachment, other_id).r2_key
    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(ChatAttachment, photo_id).status == "removed" and keys(r2, final) == [final]
    assert db.get(ChatAttachment, other_id).status == "uploaded" and keys(r2, other_key) == [other_key]


def test_user_photo_keys_cover_final_and_incoming(client, db, user, as_user, r2):
    photo_id, incoming = upload(client, db, r2, as_user, jpeg_with_gps())
    row = db.get(ChatAttachment, photo_id)
    assert set(removal.user_photo_keys(db, user.id)) == {row.r2_key, incoming}


def test_incoming_sweep_deletes_objects_older_than_an_hour_whatever_the_row(db, user, r2, monkeypatch):
    incoming = [f"chat-incoming/{user.id}/a", f"chat-incoming/{user.id}/b"]
    for key in [*incoming, f"{user.id}/chat/kept.jpg"]:
        r2.put_object(Bucket=BUCKET, Key=key, Body=b"x")
    assert cleanup.cleanup_incoming_objects(db) == 0  # none an hour old yet
    assert keys(r2, "chat-incoming/") == incoming
    monkeypatch.setattr(cleanup, "INCOMING_MAX_AGE", timedelta(minutes=-1))
    assert cleanup.cleanup_incoming_objects(db) == 2
    assert keys(r2, "chat-incoming/") == [] and keys(r2, f"{user.id}/chat/") == [f"{user.id}/chat/kept.jpg"]


def _photo_like(fmt: str, size=(800, 600)) -> bytes:
    """A noisy picture (compresses like a photo, unlike a flat colour)."""
    import random

    rnd = random.Random(7)
    img = Image.frombytes("RGB", size, bytes(rnd.getrandbits(8) for _ in range(size[0] * size[1] * 3)))
    out = io.BytesIO()
    img.save(out, format=fmt, **({"quality": 90} if fmt in ("JPEG", "WEBP") else {}))
    return out.getvalue()


@pytest.mark.parametrize("fmt, mime, ext", [
    ("JPEG", "image/jpeg", "jpg"), ("PNG", "image/png", "png"), ("WEBP", "image/webp", "webp"),
])
def test_a_photo_keeps_its_format_family_and_its_size(fmt, mime, ext):
    """A JPEG stays a JPEG (a phone photo re-encoded as PNG would grow several times)."""
    body = _photo_like(fmt)
    clean = sanitize.sanitize(body, max_bytes=8 * 1024 * 1024)
    assert (clean.mime_type, clean.extension) == (mime, ext)
    with Image.open(io.BytesIO(clean.data)) as img:
        assert img.format == fmt and len(img.getexif()) == 0
    assert len(clean.data) <= len(body) * 1.5


def _png_saves(monkeypatch) -> list:
    """The ``optimize`` flag of every PNG encode sanitize makes."""
    calls, save = [], Image.Image.save

    def spy(self, fp, format=None, **kw):
        if format == "PNG":
            calls.append(bool(kw.get("optimize")))
        return save(self, fp, format, **kw)

    monkeypatch.setattr(Image.Image, "save", spy)
    return calls


def _png(img, **kw) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", **kw)
    return out.getvalue()


def test_a_png_is_never_stored_bigger_than_its_upload(monkeypatch):
    """Library space is charged: a PNG the plain encode grows is encoded again with
    ``optimize``, the smaller kept; a palette PNG stays a palette (as RGBA it was 3x)."""
    import random

    rnd = random.Random(7)
    flat = Image.new("RGB", (600, 400), (240, 240, 240))
    for x in range(0, 600, 3):
        flat.putpixel((x, x % 400), (rnd.getrandbits(8), 0, 0))
    tight = _png(flat, optimize=True)
    palette = Image.frombytes("RGB", (300, 300), rnd.randbytes(300 * 300 * 3)).quantize(256)
    palette.info["transparency"] = 0
    for body in (tight, _png(palette), _photo_like("PNG")):
        calls = _png_saves(monkeypatch)
        clean = sanitize.sanitize(body, max_bytes=8 * 1024 * 1024)
        monkeypatch.undo()
        assert len(clean.data) <= len(body)
    assert calls == [False]  # the plain encode was no larger: no optimize pass
    with Image.open(io.BytesIO(sanitize.sanitize(_png(palette), max_bytes=8 * 1024 * 1024).data)) as img:
        assert img.mode == "P" and img.info.get("transparency") == 0

    calls = _png_saves(monkeypatch)
    sanitize.sanitize(tight, max_bytes=8 * 1024 * 1024)
    assert calls == [False, True]


def test_a_jpeg_with_exif_comes_out_a_jpeg_without_it():
    clean = sanitize.sanitize(jpeg_with_gps(), max_bytes=8 * 1024 * 1024)
    assert clean.mime_type == "image/jpeg" and clean.extension == "jpg"
    assert b"PhoneMaker" not in clean.data and (clean.width, clean.height) == (48, 64)


def test_the_key_and_mime_follow_the_bytes_not_the_declared_type(client, db, user, as_user, r2):
    """A PNG named photo.jpg and declared image/jpeg is stored as what it is."""
    photo_id, _ = upload(client, db, r2, as_user, _photo_like("PNG", size=(40, 30)))
    out = client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user).json()
    assert out["mime_type"] == "image/png" and out["url"].endswith(".png")
    assert f"{user.id}/library/" in out["url"]


def _document(client, db, r2, headers, body: bytes, *, name="brief.pdf", mime="application/pdf"):
    started = client.post("/api/chat-attachments/upload", headers=headers, json={
        "file_name": name, "mime_type": mime, "file_size": len(body)})
    assert started.status_code == 200, started.text
    doc_id = started.json()["attachment_id"]
    r2.put_object(Bucket=BUCKET, Key=db.get(ChatAttachment, doc_id).incoming_key, Body=body)
    return doc_id, client.post(f"/api/chat-attachments/{doc_id}/confirm", headers=headers)


def test_a_document_is_read_once_kept_as_is_and_its_text_shown_to_its_owner_only(
        client, db, user, second_user, as_user, r2):
    """A PDF's text is read at its confirm; the file is kept whole, outside the media library."""
    from tests.unit.services.test_chat_documents import LINE, make_pdf

    pdf = make_pdf([LINE, LINE])
    doc_id, confirmed = _document(client, db, r2, as_user, pdf)
    assert confirmed.status_code == 200, confirmed.text
    out = confirmed.json()
    assert (out["name"], out["pages"], out["mime_type"]) == ("brief.pdf", 2, "application/pdf") and out["chars"] > 100
    row = db.get(ChatAttachment, doc_id)
    db.refresh(row)
    assert row.r2_key == f"{user.id}/chat/{doc_id}.pdf" and not row.r2_key.startswith(f"{user.id}/library/")
    assert r2.get_object(Bucket=BUCKET, Key=row.r2_key)["Body"].read() == pdf
    assert keys(r2, f"chat-incoming/{user.id}/") == []

    text = client.get(f"/api/chat-attachments/{doc_id}/text", headers=as_user)
    assert text.status_code == 200 and text.json()["text"].startswith("--- Page 1 ---\n" + LINE)
    assert client.get(f"/api/chat-attachments/{doc_id}/text", headers=auth_headers(second_user)).status_code == 404

    # A document is never a library file (it was saved as "Chat photo ….jpg").
    assert client.post(f"/api/chat-attachments/{doc_id}/save-to-library", headers=as_user).status_code == 404

    assert client.delete(f"/api/chat-attachments/{doc_id}", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(ChatAttachment, doc_id).text_content is None
    assert client.get(f"/api/chat-attachments/{doc_id}/text", headers=as_user).status_code == 404


def test_chat_documents_stop_at_their_daily_bytes(client, db, as_user, r2):
    """Documents hold no library room, so a day's bytes bound them; a photo is not counted."""
    from tests.unit.services.test_chat_documents import LINE, make_pdf

    pdf = make_pdf([LINE])
    with patch.object(media_quota, "CHAT_DOCUMENT_DAILY_BYTES", len(pdf) + 10), \
            patch.object(media_quota.plan_limits, "enforcement_active", return_value=True):
        _, first = _document(client, db, r2, as_user, pdf)
        assert first.status_code == 200, first.text
        again = client.post("/api/chat-attachments/upload", headers=as_user, json={
            "file_name": "b.pdf", "mime_type": "application/pdf", "file_size": len(pdf)})
        assert again.status_code == 429 and again.json()["detail"]["code"] == "upload_bytes_daily_limit", again.text
        assert start(client, as_user).status_code == 200  # a photo still starts


def test_a_scan_or_a_long_pdf_is_refused_by_its_code(client, db, as_user, r2):
    from app.services.chat_attachments.documents import MAX_PAGES
    from tests.unit.services.test_chat_documents import LINE, make_pdf

    for pages, code in (([""] * 2, "chat_document_no_text"), ([LINE] * (MAX_PAGES + 1), "chat_document_too_many_pages")):
        _, refused = _document(client, db, r2, as_user, make_pdf(pages))
        assert refused.status_code in (413, 415, 422), refused.text
        assert refused.json()["code"] == code
    huge = client.post("/api/chat-attachments/upload", headers=as_user, json={
        "file_name": "big.pdf", "mime_type": "application/pdf", "file_size": 11 * 1024 * 1024})
    assert huge.status_code == 413 and huge.json()["code"] == "chat_document_too_large"
