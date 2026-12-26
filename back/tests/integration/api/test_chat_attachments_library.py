"""Chat photos and the library, and their lifecycle.

From the library (a sanitized copy, the caller's images only), Save to library
(room, duplicate), the cleanup's branches on backdated rows, the quota counting
deleted photos, expired vs deleted in the bubble, and account deletion's keys.
"""

from __future__ import annotations

import dataclasses
import io
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from PIL import Image

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.user import User
from app.services import media_quota
from app.services.chat_attachments import cleanup, registry
from app.services.sessions.messages import invalidate_messages_cache
from app.services.user_deletion import purge_user_data
from tests.factories import auth_headers
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.integration.api.test_chat_attachments import jpeg_with_gps, keys, upload
from tests.integration.api.test_chat_photo_turns import (  # noqa: F401  (fixtures)
    _graph_dispatch,
    clear_slot,
    dispatched,
    runner_writes_user_event,
    send,
)
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration
BUCKET = settings.r2_bucket_name


def library_file(db, r2, user, body: bytes, *, mime="image/jpeg", media_type="image") -> MediaAsset:
    asset_id = uuid4()
    ext = {"image/jpeg": "jpg", "image/png": "png", "video/mp4": "mp4"}[mime]
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=BUCKET, Key=key, Body=body)
    asset = MediaAsset(
        id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type=media_type,
        mime_type=mime, file_size=len(body), file_name=f"lib.{ext}", status="uploaded",
    )
    db.add(asset)
    db.commit()
    return asset


def confirmed_photo(client, db, r2, headers) -> str:
    photo_id, _ = upload(client, db, r2, headers, jpeg_with_gps())
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=headers).status_code == 200
    return photo_id


# ─── from the library ───────────────────────────────────────────────────────


def test_from_library_is_a_sanitized_unsent_copy(client, db, user, as_user, r2):
    asset = library_file(db, r2, user, jpeg_with_gps())
    out = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)})
    assert out.status_code == 200, out.text
    body = out.json()
    row = db.get(ChatAttachment, body["id"])
    assert row.status == "uploaded" and row.session_id is None and row.source_asset_id == asset.id
    assert row.r2_key.startswith(asset.r2_key + ".chat-safe-") and body["url"].endswith(row.r2_key)
    # Re-encoded like an upload: EXIF gone, orientation in the pixels.
    stored = r2.get_object(Bucket=BUCKET, Key=row.r2_key)["Body"].read()
    assert b"PhoneMaker" not in stored and (body["width"], body["height"]) == (48, 64)
    with Image.open(io.BytesIO(stored)) as img:
        assert len(img.getexif()) == 0
    assert keys(r2, f"chat-incoming/{user.id}/") == []
    # Deleting the gallery file also removes its private sanitized rendition.
    assert asset.r2_key in keys(r2, asset.r2_key)
    assert client.delete(f"/api/media-library/{asset.id}", headers=as_user).status_code == 204
    assert keys(r2, row.r2_key) == []


def test_delete_from_chat_keeps_the_library_file_and_everywhere_deletes_it(client, db, user, as_user, r2, monkeypatch):
    """"Delete from chat" leaves the file in Media; "Delete everywhere" takes it from Media too — a
    file posts use answers 409 ``asset_in_use`` before anything is removed, and goes with ``force``."""
    from app.services import media_library

    asset = library_file(db, r2, user, jpeg_with_gps())
    attach = lambda: client.post(  # noqa: E731
        "/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()["id"]
    kept = attach()
    assert client.delete(f"/api/chat-attachments/{kept}", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is None and db.get(ChatAttachment, kept).status == "removed"

    in_use = attach()
    real = media_library._posts_using
    monkeypatch.setattr(media_library, "_posts_using", lambda s, ids, **_: {asset.id: [str(uuid4())]})
    refused = client.delete(f"/api/chat-attachments/{in_use}?everywhere=true", headers=as_user)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "asset_in_use", refused.text
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is None and db.get(ChatAttachment, in_use).status != "removed"
    assert client.delete(f"/api/chat-attachments/{in_use}?everywhere=true&force=true", headers=as_user).status_code == 204
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is not None and db.get(ChatAttachment, in_use).status == "removed"
    monkeypatch.setattr(media_library, "_posts_using", real)


def test_delete_everywhere_preview_names_what_the_library_preview_names(client, db, user, second_user, as_user, r2):
    """The chat's "Delete everywhere" confirm reads the same impact as the Media library's delete
    confirm, by chat photo id; another user's photo and an unknown id add nothing."""
    asset = library_file(db, r2, user, jpeg_with_gps())
    photo = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()["id"]
    own = confirmed_photo(client, db, r2, as_user)
    preview = client.post("/api/chat-attachments/delete/preview", headers=as_user,
                          json={"attachment_ids": [photo, own, str(uuid4())]})
    assert preview.status_code == 200, preview.text
    shown = [str(db.get(ChatAttachment, one).source_asset_id) for one in (photo, own)]
    assert shown[0] == str(asset.id)
    library = client.post("/api/media-library/delete/preview", headers=as_user, json={"asset_ids": shown})
    assert preview.json() == library.json() and preview.json()["files"] == len(set(shown))
    other = client.post("/api/chat-attachments/delete/preview", headers=auth_headers(second_user),
                        json={"attachment_ids": [photo]})
    assert other.status_code == 200 and other.json()["files"] == 0 and other.json()["bytes"] == 0


def test_delete_everywhere_takes_only_the_callers_file(client, db, user, second_user, as_user, r2):
    asset = library_file(db, r2, user, jpeg_with_gps())
    photo = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()["id"]
    other = client.delete(f"/api/chat-attachments/{photo}?everywhere=true&force=true", headers=auth_headers(second_user))
    assert other.status_code == 404
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is None


def test_from_library_again_reuses_the_rendition_at_once(client, db, user, as_user, r2, monkeypatch):
    """The second attach of one image is a row on the stored rendition — no
    read, copy, re-encode or upload — and counts no upload quota."""
    from app.services import r2_storage
    from app.services.chat_attachments import library as chat_library

    asset = library_file(db, r2, user, jpeg_with_gps())
    first = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    used_before, _ = media_quota.count_upload_bytes_in_window(db, user.id, since)

    def no_storage(*_args, **_kwargs):
        raise AssertionError("a reused rendition touches no storage")

    for name in ("read_range", "upload_bytes", "copy_object", "head_object", "object_sha256"):
        monkeypatch.setattr(r2_storage, name, no_storage)
    monkeypatch.setattr(chat_library, "check_upload_quota", no_storage)
    again = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)})
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["id"] != first["id"] and body["url"] == first["url"]
    assert (body["width"], body["height"], body["file_size"]) == (first["width"], first["height"], first["file_size"])
    row = db.get(ChatAttachment, body["id"])
    assert row.status == "uploaded" and row.source_asset_id == asset.id and row.incoming_key == ""
    assert media_quota.count_upload_bytes_in_window(db, user.id, since)[0] == used_before
    # Removing one unsent copy leaves the shared rendition for the other.
    assert client.delete(f"/api/chat-attachments/{body['id']}", headers=as_user).status_code == 204
    assert keys(r2, row.r2_key) == [row.r2_key]


def test_from_library_clean_original_is_used_as_is(client, db, user, as_user, r2):
    """An image whose re-encode is its own bytes needs no rendition: the row is the original."""
    from app.services.chat_attachments.sanitize import sanitize

    clean = sanitize(jpeg_with_gps(), max_bytes=8 * 1024 * 1024).data
    asset = library_file(db, r2, user, clean)
    out = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)})
    assert out.status_code == 200, out.text
    row = db.get(ChatAttachment, out.json()["id"])
    assert row.r2_key == asset.r2_key and keys(r2, asset.r2_key) == [asset.r2_key]
    assert keys(r2, f"{user.id}/chat/") == [] and keys(r2, f"chat-incoming/{user.id}/") == []


def test_from_library_takes_only_the_callers_live_media(client, db, user, second_user, as_user, r2):
    theirs = library_file(db, r2, second_user, jpeg_with_gps())
    assert client.post(
        "/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(theirs.id)},
    ).status_code == 404
    # A file labelled an image that is not one is refused at the re-encode, and nothing is kept.
    fake = library_file(db, r2, user, b"not an image")
    refused = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(fake.id)})
    assert refused.status_code == 422 and refused.json()["code"] == "chat_photo_unreadable"
    assert db.query(ChatAttachment).filter(ChatAttachment.user_id == user.id).count() == 0
    assert keys(r2, f"chat-incoming/{user.id}/") == [] and keys(r2, f"{user.id}/chat/") == []
    gone = library_file(db, r2, user, jpeg_with_gps())
    gone.deleted_at = datetime.now(timezone.utc)
    db.commit()
    assert client.post(
        "/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(gone.id)},
    ).status_code == 404


# ─── into the library ───────────────────────────────────────────────────────


def _room(monkeypatch, max_bytes: int) -> None:
    from app.plans import PLANS, PlanTier

    monkeypatch.setitem(PLANS, PlanTier.FREE, dataclasses.replace(PLANS[PlanTier.FREE], max_library_bytes=max_bytes))


def test_save_to_library_copies_once_then_answers_duplicate(client, db, user, second_user, as_user, r2):
    photo_id = confirmed_photo(client, db, r2, as_user)
    row = db.get(ChatAttachment, photo_id)
    first = client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=as_user)
    assert first.status_code == 200, first.text
    saved = first.json()
    asset = db.get(MediaAsset, saved["id"])
    assert saved["duplicate"] is True and saved["media_type"] == "image" and saved["file_size"] == row.file_size
    assert asset.r2_key.startswith(f"{user.id}/library/") and asset.file_name.startswith("Chat photo ")
    assert keys(r2, asset.r2_key) == [asset.r2_key] and keys(r2, row.r2_key) == [row.r2_key]

    again = client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=as_user).json()
    assert again["duplicate"] is True and again["id"] == saved["id"]
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 1
    # Not theirs: 404.
    peer = auth_headers(second_user)
    assert client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=peer).status_code == 404


def test_a_temporary_photo_is_no_library_file_until_saved(client, db, user, as_user, r2):
    """A video's still attached to the message."""
    photo_id, _ = upload(client, db, r2, as_user, jpeg_with_gps())
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm?temporary=true", headers=as_user).status_code == 200
    assert db.get(ChatAttachment, photo_id).source_asset_id is None
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 0
    saved = client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=as_user).json()
    assert saved["duplicate"] is False and db.get(MediaAsset, saved["id"]).keep_in_library


# ─── lifecycle ──────────────────────────────────────────────────────────────


def _backdate(db, photo_id, **fields) -> None:
    db.query(ChatAttachment).filter(ChatAttachment.id == photo_id).update(fields, synchronize_session=False)
    db.commit()
    db.expire_all()


def test_cleanup_branches_on_backdated_rows(client, db, user, as_user, r2):
    now = datetime.now(timezone.utc)
    # Pending over an hour: its incoming object and its row go.
    pending_id, pending_incoming = upload(client, db, r2, as_user, jpeg_with_gps())
    _backdate(db, pending_id, created_at=now - timedelta(hours=2))
    fresh_pending, fresh_incoming = upload(client, db, r2, as_user, jpeg_with_gps())
    # Unsent over a day: its file goes, the row stays removed.
    unsent = confirmed_photo(client, db, r2, as_user)
    _backdate(db, unsent, created_at=now - timedelta(hours=25))
    young_unsent = confirmed_photo(client, db, r2, as_user)
    # Sent and past its 30 days: the same.
    expired = confirmed_photo(client, db, r2, as_user)
    _backdate(db, expired, session_id="s-1", sent_at=now - timedelta(days=31), expires_at=now - timedelta(days=1))
    live = confirmed_photo(client, db, r2, as_user)
    _backdate(db, live, session_id="s-1", sent_at=now - timedelta(days=40), created_at=now - timedelta(days=40),
              expires_at=now + timedelta(days=1))
    # An old removed row past the quota window and the grace is pruned; a young one stays.
    old_removed = confirmed_photo(client, db, r2, as_user)
    client.delete(f"/api/chat-attachments/{old_removed}", headers=as_user)
    _backdate(db, old_removed, created_at=now - timedelta(days=32))
    finals = {pid: db.get(ChatAttachment, pid).r2_key for pid in (unsent, young_unsent, expired, live)}

    done = cleanup.cleanup_chat_photos(db)
    assert done == {"pending": 1, "unsent": 1, "expired": 0, "pruned": 1}
    db.expire_all()
    assert db.get(ChatAttachment, pending_id) is None and keys(r2, pending_incoming) == []
    assert db.get(ChatAttachment, fresh_pending).status == "pending" and keys(r2, fresh_incoming) == [fresh_incoming]
    assert db.get(ChatAttachment, unsent).status == "removed"
    for kept in (expired, young_unsent, live):
        assert db.get(ChatAttachment, kept).status == "uploaded" and keys(r2, finals[kept]) == [finals[kept]]
    assert db.get(ChatAttachment, old_removed) is None
    # A second pass finds nothing.
    assert cleanup.cleanup_chat_photos(db) == {"pending": 0, "unsent": 0, "expired": 0, "pruned": 0}


def test_media_cleanup_task_runs_the_chat_sweep(db, user, r2, monkeypatch):
    from app.tasks import media_cleanup

    ran = []
    monkeypatch.setattr(cleanup, "cleanup_chat_photos", lambda _db: ran.append(True))
    media_cleanup.cleanup_media()
    assert ran == [True]


def test_deleted_and_expired_photos_still_count_in_the_daily_quota(
    client, db, user, as_user, r2, fake_adk, fake_redis, dispatched,
):
    """Deleting a photo or its chat never refills the allowance; and the bubble keeps the
    expired one as a plate while it drops the deleted one."""
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    first, second = confirmed_photo(client, db, r2, as_user), confirmed_photo(client, db, r2, as_user)
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    used_before, _ = media_quota.count_upload_bytes_in_window(db, user.id, since)
    assert send(client, sid, as_user, attachment_ids=[first, second]).status_code == 200
    runner_writes_user_event(fake_adk, user.id, sid, "")
    clear_slot(user, sid)  # the turn ended

    # Photo 2 deleted by the user; photo 1 past its 30 days (row and chat state agree, as bind wrote them).
    assert client.delete(f"/api/chat-attachments/{second}", headers=as_user).status_code == 204
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    old = past - timedelta(days=32)
    _backdate(db, first, sent_at=old, expires_at=past)
    photo = db.get(ChatAttachment, first)
    db.get(MediaAsset, photo.source_asset_id).last_used_at = old
    db.commit()
    state = fake_adk.raw_state(user.id, sid)
    state[registry.REGISTRY_KEY][0]["expires_at"] = past.isoformat()
    final_first = db.get(ChatAttachment, first).r2_key
    from app.services.media_retention import sweep_gallery
    assert sweep_gallery(db, datetime.now(timezone.utc)) == 1
    db.expire_all()
    assert {db.get(ChatAttachment, pid).status for pid in (first, second)} == {"removed"}
    assert keys(r2, final_first) == []

    used_after, _ = media_quota.count_upload_bytes_in_window(db, user.id, since)
    assert used_after == used_before > 0

    invalidate_messages_cache(sid)
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert [(a["n"], a["url"], a["expired"]) for a in bubble["attachments"]] == [(1, None, True)]


def test_account_deletion_takes_every_chat_key(client, db, user, as_user, r2):
    kept = confirmed_photo(client, db, r2, as_user)
    removed = confirmed_photo(client, db, r2, as_user)
    client.delete(f"/api/chat-attachments/{removed}", headers=as_user)
    _, pending_incoming = upload(client, db, r2, as_user, jpeg_with_gps())
    # A replayed PUT with no row left: only the prefix names it.
    stray = f"chat-incoming/{user.id}/{uuid4()}"
    r2.put_object(Bucket=BUCKET, Key=stray, Body=b"x")
    final = db.get(ChatAttachment, kept).r2_key
    assert keys(r2, final) == [final] and pending_incoming in keys(r2, f"chat-incoming/{user.id}/")

    purge_user_data(db, db.get(User, user.id))
    assert keys(r2, f"{user.id}/") == [] and keys(r2, f"chat-incoming/{user.id}/") == []
    assert db.query(ChatAttachment).filter(ChatAttachment.user_id == user.id).count() == 0


def test_video_references_detach_and_purge_with_valid_s3_keys(client, db, user, as_user, r2):
    asset = library_file(db, r2, user, b"clip", mime="video/mp4", media_type="video")
    key = asset.r2_key

    def pick():
        response = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)})
        assert response.status_code == 200, response.text
        return response.json()["id"]

    first = pick()
    assert db.get(ChatAttachment, first).incoming_key == ""
    assert client.delete(f"/api/chat-attachments/{first}", headers=as_user).status_code == 204
    assert keys(r2, key) == [key]
    pick()
    from app.services import r2_storage
    from app.services.chat_attachments.removal import user_photo_keys

    assert "" not in user_photo_keys(db, user.id)
    # Moto runs the real botocore serialization/validation hooks on delete_objects.
    assert r2_storage.delete_objects(["", "already-absent"]) == []
    purge_user_data(db, user)
    assert keys(r2, key) == []


