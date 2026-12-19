"""Integration tests for the two-phase confirm step.

`POST /api/posts/{post_id}/media/{media_id}/confirm` is the `pending → uploaded`
transition: it HEADs R2, and only on a hit stamps `uploaded_at` + a 30-day
`expires_at`. The state machine (410 on miss, 422 on re-confirm, tz-aware stamps,
`expires_at` derived from `uploaded_at`) is what a proxy-upload rewrite must
preserve, so it is pinned here. Split out of `test_media_api.py` for the 500-line cap.

I23 pins the size re-validation: `head_object`'s `ContentLength` is compared to the
declared `file_size`, so a client cannot declare 1 byte for a huge video and confirm
it past the plan cap after the fact.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.post_media import PostMedia
from tests.factories import make_post, make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import DAMAGED_GIF, image_bytes

pytestmark = pytest.mark.integration


def _confirm_url(post_id, media_id) -> str:
    return f"/api/posts/{post_id}/media/{media_id}/confirm"


def _put(r2, key: str, body: bytes | None = None) -> None:
    """Make the object actually exist in the fake bucket so head_object hits."""
    body = body if body is not None else image_bytes()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=key, Body=body)


def test_confirm_flips_to_uploaded_with_tzaware_30day_expiry(client, db, user, as_user, r2):
    """On an R2 hit the row becomes `uploaded` with tz-aware stamps and
    exactly a 30-day window. Naive datetimes would silently break the GC comparison."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending")
    _put(r2, media.r2_key)

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code == 200, resp.text
    db.refresh(media)
    now = datetime.now(timezone.utc)
    assert media.status == "uploaded"
    # tz-aware columns re-add tzinfo on refresh, so these only pin the column type.
    assert media.uploaded_at.tzinfo is not None
    assert media.expires_at.tzinfo is not None
    # Production actually controls the stamped *value*: uploaded_at must be ~now,
    # and expires_at derived as exactly now + 30 days. A wrong/fixed clock trips this.
    assert timedelta(0) <= now - media.uploaded_at < timedelta(minutes=5)
    assert media.expires_at - media.uploaded_at == timedelta(days=30)


def test_confirm_when_object_missing_is_410_and_row_stays_pending(client, db, user, as_user, r2):
    """No object in R2 → 410, and the row is NOT corrupted — it stays `pending`
    so the client can retry the PUT."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending")  # nothing put to R2
    # A failed confirm rolls its request back (media_upload_events.attempt_row);
    # commit the arrange as a real request would find it.
    db.commit()

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code == 410
    # Presigned minutes ago, so the link still works: the file was never PUT.
    assert resp.json()["code"] == "upload_not_found"
    db.refresh(media)
    assert media.status == "pending"
    assert media.uploaded_at is None


def test_confirm_twice_is_422_and_does_not_reextend_expiry(client, db, user, as_user, r2):
    """Confirm is idempotent-safe — a second call 422s and never re-stamps
    `expires_at`, so replaying the request can't extend a blob's retention."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending")
    _put(r2, media.r2_key)

    first = client.post(_confirm_url(post.id, media.id), headers=as_user)
    assert first.status_code == 200
    db.refresh(media)
    original_expiry = media.expires_at

    second = client.post(_confirm_url(post.id, media.id), headers=as_user)
    assert second.status_code == 422
    assert "not in pending state" in second.json()["detail"]
    db.refresh(media)
    assert media.expires_at == original_expiry


def test_confirm_another_users_media_is_404_and_never_heads(client, db, user, second_user, as_user, r2):
    """Confirm is user-scoped — a peer's media id → 404 with the row untouched.
    The 404 lands before the HEAD, so a foreign object is never even probed."""
    peer_post = make_post(db, second_user, status="draft")
    peer_media = make_post_media(db, peer_post, status="pending")
    _put(r2, peer_media.r2_key)
    db.commit()  # the refused request rolls back; see I19

    resp = client.post(_confirm_url(peer_post.id, peer_media.id), headers=as_user)

    assert resp.status_code == 404
    db.refresh(peer_media)
    assert peer_media.status == "pending"
    assert peer_media.uploaded_at is None


def test_confirm_unknown_media_is_404(client, db, user, as_user, r2):
    """A random media id → 404."""
    post = make_post(db, user, status="draft")
    resp = client.post(_confirm_url(post.id, uuid.uuid4()), headers=as_user)
    assert resp.status_code == 404


def test_confirm_rejects_object_larger_than_declared_size(client, db, user, as_user, r2, monkeypatch):
    """A free-plan video presigned with file_size=1 but actually 900 MB in R2
    must be rejected at confirm and its blob dropped (413 on a size lie, 429 when the
    real size busts the plan's video cap)."""
    post = make_post(db, user, status="draft")
    media = make_post_media(
        db, post, status="pending", media_type="video", mime_type="video/mp4", file_size=1
    )
    _put(r2, media.r2_key)
    db.commit()  # the refused request rolls back; see I19
    # R2 reports the true (huge) size the client under-declared.
    monkeypatch.setattr(
        "app.services.media.head_object",
        lambda key, bucket=None: {"ContentLength": 900_000_000},
    )

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code in (413, 429)
    db.refresh(media)
    assert media.status != "uploaded"


def _png(width: int, height: int) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return out.getvalue()


def test_confirm_sets_an_images_displayed_size(client, db, user, as_user, r2):
    """An upload's image row carries its width and height from confirm,
    so a card lays it out by its shape at first paint (no measure, no layout jump)."""
    body = _png(30, 40)
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending", mime_type="image/png", file_size=len(body))
    _put(r2, media.r2_key, body)

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code == 200, resp.text
    db.refresh(media)
    assert (media.width, media.height) == (30, 40)
    assert (resp.json()["width"], resp.json()["height"]) == (30, 40)


def _exists(r2, key: str) -> bool:
    found = r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=key)
    return any(o["Key"] == key for o in found.get("Contents", []))


def test_confirm_refuses_a_damaged_image_and_drops_its_object(client, db, user, as_user, r2):
    """Bytes that open as no image are refused at confirm with a
    coded 422, the object deleted and the row never uploaded — not a broken
    attachment that fails at the network later."""
    post = make_post(db, user, status="draft")
    media = make_post_media(
        db, post, status="pending", mime_type="image/gif", file_size=len(DAMAGED_GIF),
    )
    _put(r2, media.r2_key, DAMAGED_GIF)
    db.commit()  # the refused request rolls back

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "unreadable_image"
    assert resp.json()["detail"] == "This image file is damaged or not a real image. Try exporting it again."
    db.refresh(media)
    assert media.status == "pending" and media.asset_id is None
    assert not _exists(r2, media.r2_key)


@pytest.mark.parametrize("media_type, mime_type", [("image", "image/jpeg"), ("video", "video/mp4")])
def test_confirm_refuses_an_empty_file_of_any_type(client, db, user, as_user, r2, media_type, mime_type):
    """A 0-byte object is no file to post — the library's own
    ``empty_file`` refusal, the object deleted, the row never uploaded."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending", media_type=media_type, mime_type=mime_type, file_size=1000)
    _put(r2, media.r2_key, b"")
    db.commit()  # the refused request rolls back

    resp = client.post(_confirm_url(post.id, media.id), headers=as_user)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == "Uploaded file is empty"
    db.refresh(media)
    assert media.status == "pending" and media.asset_id is None
    assert not _exists(r2, media.r2_key)
