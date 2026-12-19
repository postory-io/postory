"""Bluesky publish helpers (``app.services.bluesky.publish``).

Two ceilings Bluesky enforces at record-creation time, mitigated here so a post
never dies mid-publish: images over 1 MB are re-encoded to fit (never dropped),
and videos over the provider's cap are caught at *schedule* time by ``oversized_video_bytes``
rather than hours later inside the Celery task. ``_parse_at_uri`` is the reply-
threading primitive — a malformed parent URI must raise, not silently mis-target.
"""

from __future__ import annotations

import os
from io import BytesIO

import pytest
from PIL import Image

from app.services.bluesky.publish import (
    MAX_IMAGE_BYTES,
    MAX_VIDEO_BYTES,
    _prepare_image,
    oversized_video_bytes,
)
from app.services.bluesky.reply_parent import _parse_at_uri
from tests.factories import make_post, make_post_media, make_user


def _jpeg(width: int, height: int) -> bytes:
    """A high-entropy (non-compressible) JPEG of the given size."""
    img = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _png(width: int, height: int) -> bytes:
    img = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ── _prepare_image ─────────────────────────────────────────────────────────────


def test_prepare_image_passes_small_image_through_unchanged():
    raw = _jpeg(400, 400)
    assert len(raw) <= MAX_IMAGE_BYTES
    data, mime, w, h = _prepare_image(raw, "image/jpeg")
    assert data == raw  # untouched
    assert mime == "image/jpeg"
    assert (w, h) == (400, 400)


def test_prepare_image_recompresses_oversized_png_to_fit_as_jpeg():
    raw = _png(2000, 2000)  # ~12 MB of noise, well over the 1 MB cap
    assert len(raw) > MAX_IMAGE_BYTES
    result = _prepare_image(raw, "image/png")
    assert result is not None
    data, mime, w, h = result

    assert len(data) <= MAX_IMAGE_BYTES
    assert mime == "image/jpeg"
    # (w, h) must describe the bytes actually returned (a downscaled frame).
    with Image.open(BytesIO(data)) as reencoded:
        assert reencoded.size == (w, h)
    assert w <= 2000 and h <= 2000


def test_prepare_image_accepts_small_undecodable_bytes_as_is():
    raw = b"not really an image" * 4  # 76 bytes, under the cap
    assert _prepare_image(raw, "image/jpeg") == (raw, "image/jpeg", 0, 0)


def test_prepare_image_rejects_large_undecodable_bytes():
    # Over the cap AND undecodable ⇒ we cannot shrink it ⇒ refuse rather than post junk.
    raw = b"\xff" * (2 * 1024 * 1024)
    assert _prepare_image(raw, "image/jpeg") is None


def test_prepare_image_refuses_an_over_cap_image_past_the_send_ceiling(monkeypatch):
    from app.services import media_image_size

    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 1000)
    raw = _png(2000, 2000)
    with pytest.raises(media_image_size.TooLargeToSend):
        _prepare_image(raw, "image/png")
    small = _png(100, 100)  # under the cap: sent as it is, nothing decoded
    assert _prepare_image(small, "image/png") == (small, "image/png", 0, 0)


# ── _parse_at_uri ──────────────────────────────────────────────────────────────


def test_parse_at_uri_splits_repo_collection_rkey():
    assert _parse_at_uri("at://did:plc:xxx/app.bsky.feed.post/rkey123") == (
        "did:plc:xxx",
        "app.bsky.feed.post",
        "rkey123",
    )


@pytest.mark.parametrize("uri", ["https://bsky.app/x", "at://did:plc:only"])
def test_parse_at_uri_rejects_non_at_uri_and_truncated(uri: str):
    with pytest.raises(ValueError):
        _parse_at_uri(uri)


# ── oversized_video_bytes (pre-flight guard, needs DB) ─────────────────────────


def test_oversized_video_returns_none_when_within_limit(db):
    user = make_user(db)
    post = make_post(db, user)
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES - 1)
    assert oversized_video_bytes(db, post.id) is None


def test_oversized_video_returns_size_when_over_limit(db):
    user = make_user(db)
    post = make_post(db, user)
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES + 1)
    assert oversized_video_bytes(db, post.id) == MAX_VIDEO_BYTES + 1


def test_oversized_video_ignores_large_images(db):
    """Only videos go through Bluesky's video service; a big image is recompressed
    to fit, so it must not trip the video ceiling."""
    user = make_user(db)
    post = make_post(db, user)
    make_post_media(db, post, media_type="image", file_size=MAX_VIDEO_BYTES + 5000)
    assert oversized_video_bytes(db, post.id) is None


def test_oversized_video_returns_the_largest_offender(db):
    user = make_user(db)
    post = make_post(db, user)
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES + 10, position=0)
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES + 99, position=1)
    assert oversized_video_bytes(db, post.id) == MAX_VIDEO_BYTES + 99
