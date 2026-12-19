"""`validate_publish_media` — the DB-backed, per-platform, per-part guard.

This is the gate that runs before any durable publish/schedule row is created, so
a batch stays all-or-nothing and a connector can never silently drop an
attachment. It reads the post's ``uploaded`` media, splits it into thread parts
(part 1 = ``segment_id IS NULL``, parts 2..N by segment), and applies each target
platform's own rule. The cases below pin the branches the pure X test can't reach:
media status filtering, the Threads ghost / LinkedIn / Bluesky rules, per-part
(not per-post) limits, and the all-targets-validated contract.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.services.bluesky.publish import MAX_VIDEO_BYTES
from app.services.networks.base import size_label
from app.services.publish_media_preflight import validate_publish_media
from tests.factories import (
    make_bluesky_connection,
    make_linkedin_connection,
    make_post,
    make_post_media,
    make_thread_post,
    make_x_connection,
    make_threads_connection,
)

pytestmark = pytest.mark.db


def test_zero_media_returns_for_every_platform(db, user):
    """No attachments means nothing to validate — every platform passes at once."""
    post = make_post(db, user)
    connections = [
        make_x_connection(db, user),
        make_threads_connection(db, user),
        make_linkedin_connection(db, user),
        make_bluesky_connection(db, user),
    ]
    validate_publish_media(db, post, connections)  # must not raise


def test_pending_media_is_ignored(db, user):
    """Only ``uploaded`` rows are publishable; a set that would be X-invalid if
    uploaded must pass while still pending, or a mid-upload draft can't be sent."""
    post = make_post(db, user)
    for i in range(5):
        make_post_media(db, post, media_type="image", position=i, status="pending")
    conn = make_x_connection(db, user)
    validate_publish_media(db, post, [conn])  # must not raise


def test_threads_ghost_with_media_rejected(db, user):
    """A Threads ghost (silent) post is text-only — attaching media is invalid."""
    conn = make_threads_connection(db, user)
    post = make_post(
        db, user, per_connection_settings={str(conn.id): {"is_ghost": True}}
    )
    make_post_media(db, post, media_type="image")
    with pytest.raises(HTTPException) as exc:
        validate_publish_media(db, post, [conn])
    assert exc.value.status_code == 400
    assert exc.value.detail == "Threads ghost posts are text-only"


def test_threads_non_ghost_has_no_count_limit(db, user):
    """Threads (non-ghost) imposes no per-post count ceiling here — eight images pass."""
    conn = make_threads_connection(db, user)
    post = make_post(db, user)
    for i in range(8):
        make_post_media(db, post, media_type="image", position=i)
    validate_publish_media(db, post, [conn])  # must not raise


def test_linkedin_takes_up_to_20_images_or_one_video_never_mixed(db, user):
    """LinkedIn: 2–20 images go out as one multiImage post; a 21st image, a
    second video or a video beside images is refused (``networks/linkedin``)."""
    conn = make_linkedin_connection(db, user)
    post = make_post(db, user)
    for i in range(20):
        make_post_media(db, post, media_type="image", position=i)
    validate_publish_media(db, post, [conn])  # 20 images pass
    make_post_media(db, post, media_type="image", position=20)
    with pytest.raises(HTTPException) as exc:
        validate_publish_media(db, post, [conn])
    assert exc.value.status_code == 400
    assert exc.value.detail == "LinkedIn supports up to 20 images or 1 video, not mixed media"
    mixed = make_post(db, user)
    make_post_media(db, mixed, media_type="image", position=0)
    make_post_media(db, mixed, media_type="video", position=1)
    with pytest.raises(HTTPException):
        validate_publish_media(db, mixed, [conn])


def test_x_limits_are_per_thread_part_not_per_post(db, user):
    """Limits apply per thread part: 4 images on part 1 AND 1 video on part 2 is
    fine even though the post as a whole mixes image+video and holds 5 items."""
    post = make_thread_post(db, user, parts=["p1", "p2"])
    seg = post.segments[0]
    for i in range(4):
        make_post_media(db, post, media_type="image", position=i)  # part 1
    make_post_media(db, post, media_type="video", segment_id=seg.id, position=4)  # part 2
    conn = make_x_connection(db, user)
    validate_publish_media(db, post, [conn])  # must not raise


def test_x_over_limit_names_the_thread_part(db, user):
    """A second part one image over X's limit is rejected with the part named, so the
    user knows which part to trim."""
    post = make_thread_post(db, user, parts=["p1", "p2"])
    seg = post.segments[0]
    for i in range(21):
        make_post_media(db, post, media_type="image", segment_id=seg.id, position=i)
    conn = make_x_connection(db, user)
    with pytest.raises(HTTPException) as exc:
        validate_publish_media(db, post, [conn])
    assert exc.value.status_code == 400
    assert exc.value.detail.endswith(" in thread part 2")


def test_bluesky_oversized_video_rejected(db, user):
    """Bluesky rejects a video over its size ceiling with the deselect hint."""
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user)
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES + 1)
    with pytest.raises(HTTPException) as exc:
        validate_publish_media(db, post, [conn])
    assert exc.value.status_code == 400
    assert size_label(MAX_VIDEO_BYTES) in exc.value.detail
    assert "deselect" in exc.value.detail


def test_all_targets_validated_not_just_the_first(db, user):
    """A set valid for X but not Bluesky must still raise — the batch is
    all-or-nothing, so EVERY target is validated, not only the first."""
    x_conn = make_x_connection(db, user)
    bsky_conn = make_bluesky_connection(db, user)
    post = make_post(db, user)
    # A lone oversized video: fine for X (no size rule here), too big for Bluesky.
    make_post_media(db, post, media_type="video", file_size=MAX_VIDEO_BYTES + 1)
    with pytest.raises(HTTPException) as exc:
        validate_publish_media(db, post, [x_conn, bsky_conn])
    assert exc.value.status_code == 400
    assert size_label(MAX_VIDEO_BYTES) in exc.value.detail
