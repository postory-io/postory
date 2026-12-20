"""Standalone library uploads reserve quota, never create a post, and feed the picker."""

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.services import media, media_quota
from tests.factories import auth_headers, make_post
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.images import DAMAGED_GIF, image_bytes, jpeg_with_big_xmp
from tests.unit.services.test_video_container import already_faststart

pytestmark = pytest.mark.integration


def start(client, headers, *, size=3, mime="image/jpeg", name="library.jpg"):
    return client.post("/api/media-library/upload", headers=headers, json={
        "file_name": name, "mime_type": mime, "file_size": size,
    })


def put(r2, db, asset_id, body=b"IMG"):
    asset = db.get(MediaAsset, asset_id)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=asset.r2_key, Body=body)
    return asset.r2_key


def test_direct_upload_without_a_post_then_attach_and_confirm_replay(client, db, user, as_user, r2):
    before = db.query(Post).filter(Post.user_id == user.id).count()
    body = image_bytes()
    started = start(client, as_user, size=len(body))
    assert started.status_code == 200, started.text
    asset_id = started.json()["asset_id"]
    assert "X-Amz-Signature=" in started.json()["upload_url"]
    assert client.get("/api/media-library", headers=as_user).json()["items"] == []
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    assert client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user).status_code == 410
    put(r2, db, asset_id, body)
    for _ in range(2):
        confirmed = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["used_in_posts"] == 0
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    page = client.get("/api/media-library?q=LIBRARY", headers=as_user).json()
    assert [item["id"] for item in page["items"]] == [asset_id]
    assert page["usage"]["files"] == 1 and page["usage"]["bytes"] == len(body)
    # A lost confirm response followed by the client's cancellation is harmless.
    assert client.delete(f"/api/media-library/{asset_id}?pending_only=true", headers=as_user).status_code == 204
    post = make_post(db, user, status="draft")
    attached = client.post(f"/api/posts/{post.id}/media/from-library", headers=as_user, json={"asset_id": asset_id})
    assert attached.status_code == 200, attached.text
    assert attached.json()["asset_id"] == asset_id


def test_direct_upload_ownership_and_type_size_validation(client, db, user, second_user, as_user, r2):
    assert start(client, as_user, size=0).status_code == 422
    assert start(client, as_user, mime="application/pdf").status_code == 422
    assert start(client, as_user, size=media.MAX_IMAGE_SIZE + 1).status_code == 413
    asset_id = start(client, as_user).json()["asset_id"]
    peer = auth_headers(second_user)
    assert client.post(f"/api/media-library/{asset_id}/confirm", headers=peer).status_code == 404
    assert client.delete(f"/api/media-library/{asset_id}?pending_only=true", headers=peer).status_code == 404
    key = put(r2, db, asset_id, b"LARGER THAN DECLARED")
    assert client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user).status_code == 413
    assert not r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=key).get("Contents")
    assert client.get("/api/media-library", headers=as_user).json()["items"] == []


def test_pending_is_swept_and_direct_uploads_count_in_rolling_quota(client, db, user, as_user, r2):
    asset_id = start(client, as_user).json()["asset_id"]
    put(r2, db, asset_id)
    used, _ = media_quota.count_upload_bytes_in_window(db, user.id, datetime.now(timezone.utc) - timedelta(days=1))
    assert used == 3
    asset = db.get(MediaAsset, asset_id)
    asset.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert media.cleanup_pending_uploads(db) == 1
    assert db.get(MediaAsset, asset_id) is None
    assert client.get("/api/media-library", headers=as_user).json()["usage"]["files"] == 0


def _exists(r2, key: str) -> bool:
    return bool(r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=key).get("Contents"))


def test_a_damaged_image_is_refused_at_confirm_and_its_object_dropped(client, db, user, as_user, r2):
    """Bytes that open as no image are refused with a coded 422 and
    deleted from storage; the file never lists as uploaded."""
    asset_id = start(client, as_user, size=len(DAMAGED_GIF), mime="image/gif", name="broken.gif").json()["asset_id"]
    key = put(r2, db, asset_id, DAMAGED_GIF)

    refused = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "unreadable_image"
    assert refused.json()["detail"] == "This image file is damaged or not a real image. Try exporting it again."
    assert not _exists(r2, key)
    db.expire_all()
    assert db.get(MediaAsset, asset_id).status == "pending"
    assert client.get("/api/media-library", headers=as_user).json()["items"] == []


def test_a_file_that_holds_no_movie_is_refused_at_confirm_and_its_object_dropped(client, db, user, as_user, r2):
    """Text named .mp4 is refused with a coded 422 and deleted from
    storage, as a damaged image is; a real video confirms with its facts."""
    text = b"plain text, no film"
    asset_id = start(client, as_user, size=len(text), mime="video/mp4", name="clip.mp4").json()["asset_id"]
    key = put(r2, db, asset_id, text)

    refused = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "unreadable_video"
    assert not _exists(r2, key)
    db.expire_all()
    assert db.get(MediaAsset, asset_id).status == "pending"
    assert client.get("/api/media-library", headers=as_user).json()["items"] == []

    film = already_faststart()
    asset_id = start(client, as_user, size=len(film), mime="video/mp4", name="clip.mp4").json()["asset_id"]
    put(r2, db, asset_id, film)
    kept = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)
    assert kept.status_code == 200, kept.text
    assert (kept.json()["width"], kept.json()["height"]) == (1280, 720)


def test_a_jpeg_whose_size_lies_past_the_head_confirms_with_its_size(client, db, user, as_user, r2):
    """A valid JPEG whose SOF sits past the 256 KB head (a big XMP segment) is
    read whole and kept with its width and height, never refused."""
    body = jpeg_with_big_xmp((48, 32))
    asset_id = start(client, as_user, size=len(body)).json()["asset_id"]
    put(r2, db, asset_id, body)

    confirmed = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)

    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["width"], confirmed.json()["height"]) == (48, 32)
