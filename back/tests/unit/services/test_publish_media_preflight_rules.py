"""X media-entity preflight rules — the gate that stops the publisher sending an
attachment set X would reject and silently truncate.

``validate_x_media_items`` reads only ``.media_type`` and ``.mime_type``, so every
branch (and the branch *ordering*, which is user-visible in the error copy) is
driven with ``SimpleNamespace`` and no database. Covers.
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


# ─── acceptance ──────────────────────────────────────────────────────────────


def test_empty_media_is_allowed():
    """A text-only post reaches the publisher — no attachments, no rule."""
    validate_x_media_items([])


@pytest.mark.parametrize("n", [1, 4, 5, 20])
def test_up_to_twenty_images_ok(n):
    """X accepts up to 20 images as one entity."""
    validate_x_media_items([_img() for _ in range(n)])


def test_single_video_ok():
    validate_x_media_items([_video()])


def test_lone_gif_is_legal():
    """A single GIF is a valid X entity; the GIF branch must not fire on it."""
    validate_x_media_items([_gif()])


def test_gif_mime_on_video_type_counts_as_video():
    """media_type wins over mime: an ``image/gif`` uploaded as a video is a video,
    so one is fine and two trip the video cap (not the GIF rule)."""
    validate_x_media_items([_video(mime="image/gif")])
    assert "at most 1 video" in _reject([_video(mime="image/gif"), _video(mime="image/gif")])


# ─── rejection: counts ───────────────────────────────────────────────────────


def test_twenty_one_images_rejected():
    assert "at most 20 images" in _reject([_img() for _ in range(21)])


def test_two_videos_rejected():
    assert "at most 1 video" in _reject([_video(), _video()])


def test_image_plus_video_is_mixed_media():
    assert "not mixed media" in _reject([_img(), _video()])


def test_two_gifs_rejected():
    assert "up to 20 images, 1 GIF, or 1 video" in _reject([_gif(), _gif()])


def test_gif_plus_image_rejected():
    assert "up to 20 images, 1 GIF, or 1 video" in _reject([_gif(), _img()])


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


def test_suffix_is_appended_verbatim():
    """The per-part suffix is concatenated onto the detail unchanged, so the user
    is told which thread part failed."""
    detail = _reject([_img() for _ in range(21)], suffix=" in thread part 3")
    assert detail == "X supports at most 20 images in thread part 3"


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
