"""X media-entity preflight: the branch *ordering*, which is user-visible in the error copy.

The plain counts and mixes are in ``test_publish_media_preflight.py``.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.bluesky.publish import MAX_VIDEO_BYTES
from app.services.publish_media_preflight import _part_label, validate_x_media_items


def _img(mime: str = "image/png") -> SimpleNamespace:
    return SimpleNamespace(media_type="image", mime_type=mime)


def _gif() -> SimpleNamespace:
    return SimpleNamespace(media_type="image", mime_type="image/gif")


def _video(mime: str = "video/mp4") -> SimpleNamespace:
    return SimpleNamespace(media_type="video", mime_type=mime)


def _reject(items, suffix: str = "") -> str:
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items(items, suffix)
    assert exc.value.status_code == 400
    return exc.value.detail


def test_single_video_ok():
    validate_x_media_items([_video()])


def test_gif_mime_on_video_type_counts_as_video():
    """media_type wins over mime: an ``image/gif`` uploaded as a video is a video,
    so one is fine and two trip the video cap (not the GIF rule)."""
    validate_x_media_items([_video(mime="image/gif")])
    assert "at most 1 video" in _reject([_video(mime="image/gif"), _video(mime="image/gif")])


# ─── rejection: branch ordering is user-visible ──────────────────────────────


def test_gif_plus_video_reports_gif_rule_not_mixed_media():
    """The GIF branch is checked before the mixed-media branch; the user sees the
    GIF message, not 'not mixed media'."""
    detail = _reject([_gif(), _video()])
    assert "up to 20 images, 1 GIF, or 1 video" in detail
    assert "not mixed media" not in detail


def test_twenty_images_plus_gif_reports_gif_rule():
    """20 images + 1 GIF: the GIF branch raises, not the ``image_count > 20`` branch
    (image_count is 20 here), so the message names the GIF, not the image cap."""
    detail = _reject([*[_img()] * 20, _gif()])
    assert "up to 20 images, 1 GIF, or 1 video" in detail
    assert "at most 20 images" not in detail


# ─── _part_label ─────────────────────────────────────────────────────────────


def test_part_label_empty_for_non_thread():
    assert _part_label(SimpleNamespace(is_thread=False), 0) == ""


def test_part_label_is_one_based_for_thread():
    assert _part_label(SimpleNamespace(is_thread=True), 2) == " in thread part 3"


# ─── shared constant ─────────────────────────────────────────────────────────


def test_max_video_bytes_is_the_lexicons_300mb():
    """Bluesky's cap is the lexicon's 300,000,000 bytes (``app.bsky.embed.video``);
    the copy the user reads rounds it down to whole binary MB."""
    from app.services.networks.base import size_label

    assert MAX_VIDEO_BYTES == 300_000_000
    assert size_label(MAX_VIDEO_BYTES) == "286 MB"
