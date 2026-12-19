"""`validate_x_media_items` — X's per-entity media rule, in isolation.

X's API accepts one Post entity of EITHER up to 20 images, OR exactly one GIF,
OR exactly one video — never a mix. Postory validates this before any durable
publish/schedule row exists so a batch stays all-or-nothing and no connector
silently drops an attachment mid-publish. These are the pure cases: items are
``SimpleNamespace`` stand-ins for ``PostMedia``, so no DB or connector is involved
and the exact rejection message (which the FE surfaces verbatim) is pinned.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.publish_media_preflight import (
    collect_x_media_issues,
    validate_x_media_items,
)


def _img(mime: str = "image/jpeg") -> SimpleNamespace:
    return SimpleNamespace(media_type="image", mime_type=mime, file_size=1_000)


def _video() -> SimpleNamespace:
    return SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=1_000)


def _gif() -> SimpleNamespace:
    # A GIF is stored as an image row whose mime marks it a GIF; the rule keys off
    # ``mime_type == "image/gif"`` regardless of the media_type label.
    return SimpleNamespace(media_type="image", mime_type="image/gif", file_size=1_000)


def test_twenty_images_pass(
) -> None:
    """The upper bound for images is inclusive — 20 must not raise."""
    validate_x_media_items([_img()] * 20)


def test_twenty_one_images_rejected(
) -> None:
    """A 21st image breaches X's 20-image entity cap."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_img()] * 21)
    assert exc.value.status_code == 400
    assert exc.value.detail == "X supports at most 20 images"


def test_two_videos_rejected(
) -> None:
    """X accepts at most one video per Post; two is invalid."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_video(), _video()])
    assert exc.value.status_code == 400
    assert exc.value.detail == "X supports at most 1 video"


def test_image_and_video_rejected_as_mixed(
) -> None:
    """Image+video is not one X entity — the mixed-media message must fire."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_img(), _video()])
    assert exc.value.status_code == 400
    assert exc.value.detail == (
        "X supports up to 20 images, 1 GIF, or 1 video, not mixed media"
    )


def test_two_gifs_rejected(
) -> None:
    """Only one GIF may ride in a Post entity."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_gif(), _gif()])
    assert exc.value.status_code == 400
    assert exc.value.detail == "X supports up to 20 images, 1 GIF, or 1 video"


def test_gif_and_image_rejected(
) -> None:
    """A GIF cannot be combined with any other attachment, even one image."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_gif(), _img()])
    assert exc.value.status_code == 400
    assert exc.value.detail == "X supports up to 20 images, 1 GIF, or 1 video"


def test_single_gif_passes(
) -> None:
    """One GIF alone is a valid entity — it must not be swept up by the combine rule."""
    validate_x_media_items([_gif()])


def test_thread_suffix_appears_in_message(
) -> None:
    """The part suffix is threaded verbatim into the rejection so the user knows
    which thread part failed."""
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items([_img()] * 21, suffix=" in thread part 2")
    assert exc.value.detail == "X supports at most 20 images in thread part 2"


def test_empty_list_passes(
) -> None:
    """No media is trivially valid — an empty part must never raise."""
    validate_x_media_items([])


# --- collect-then-raise ------------------------------------------
# ``validate_x_media_items`` is now a thin wrapper over ``collect_x_media_issues``:
# same checks, same order, so the raise above is still the FIRST problem with its
# detail byte for byte. These two cases pin the collector half.


def test_collector_reports_every_broken_rule() -> None:
    """Two videos beside two images breaks two rules; the wrapper raises the first."""
    items = [_video(), _video(), _img(), _img()]
    issues = collect_x_media_issues(items)
    assert [(i.field, i.code) for i in issues] == [
        ("media", "too_many_videos"),
        ("media", "mixed_media"),
    ]
    with pytest.raises(HTTPException) as exc:
        validate_x_media_items(items)
    assert exc.value.detail == issues[0].message == "X supports at most 1 video"


def test_collector_addresses_the_part_it_was_given() -> None:
    """``field`` is the draft-shape path so an agent can fix the right part."""
    issues = collect_x_media_issues(
        [_img()] * 21, " in thread part 2", field="media.parts[1]"
    )
    assert [(i.field, i.code) for i in issues] == [
        ("media.parts[1]", "too_many_images")
    ]
    assert issues[0].message == "X supports at most 20 images in thread part 2"
    assert issues[0].to_dict() == {
        "field": "media.parts[1]",
        "code": "too_many_images",
        "message": "X supports at most 20 images in thread part 2",
    }

