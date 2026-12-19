"""A composer file is born on its thread part, never read as part 1 meanwhile.

The web upload and the library attach name the part: a saved part by its segment
id (on it at once), a part only the composer has by ``unplaced`` (on no part until
a save lists it). Every part reader skips an unplaced row; ``apply_thread_parts``
places it; one never saved is swept after ``UNPLACED_TTL``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.media_asset import MediaAsset, MediaObjectRetirement
from app.models.post_media import PostMedia
from app.schemas.post import PartInput
from app.services.media_cleanup import UNPLACED_TTL, cleanup_unplaced_media
from app.services.media_library_attach import attach_from_library
from app.services.posts.parts import apply_thread_parts
from app.services.publish_media_preflight import media_by_part, uploaded_post_media
from app.services.threads_util import get_thread_parts_media
from tests.factories import make_post, make_post_media, make_post_segment
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _upload(client, as_user, post_id, **placement):
    body = {"file_name": "p.jpg", "mime_type": "image/jpeg", "file_size": 1024, **placement}
    resp = client.post(f"/api/posts/{post_id}/media/upload", json=body, headers=as_user)
    assert resp.status_code == 200, resp.text
    return uuid.UUID(resp.json()["media_id"])


def _thread(db, user):
    post = make_post(db, user, content="p1", status="scheduled", is_thread=True)
    seg = make_post_segment(db, post, content="p2", position=1)
    first = make_post_media(db, post, r2_key="k-part1", position=0)
    return post, seg, first


def test_upload_to_a_saved_part_lands_on_it_at_once(client, db, user, as_user, r2):
    post, seg, _first = _thread(db, user)

    media_id = _upload(client, as_user, post.id, segment_id=str(seg.id))

    row = db.get(PostMedia, media_id)
    assert (row.segment_id, row.unplaced) == (seg.id, False)


def test_upload_to_an_unsaved_part_is_on_no_part(client, db, user, as_user, r2):
    post, seg, first = _thread(db, user)

    media_id = _upload(client, as_user, post.id, unplaced=True)
    row = db.get(PostMedia, media_id)
    assert (row.segment_id, row.unplaced) == (None, True)
    row.status = "uploaded"  # as confirm leaves it
    db.flush()
    db.expire_all()

    # Every part reader: the publisher's set, its per-part grouping, the thread
    # parts it sends, the API's part 1.
    assert media_id not in {m.id for m in uploaded_post_media(db, post)}
    assert [[m.id for m in part] for part in media_by_part(post, [first, row])] == [[first.id], []]
    assert [ids for _text, ids in get_thread_parts_media(db, post)] == [[first.id], []]
    body = client.get(f"/api/posts/{post.id}", headers=as_user).json()
    assert [m["id"] for m in body["media"]] == [str(first.id)]
    assert body["segments"][0]["media"] == []


def test_a_segment_not_of_this_post_is_unplaced_never_part_one(client, db, user, as_user, r2):
    post, _seg, _first = _thread(db, user)
    other = make_post(db, user, content="o", status="draft", is_thread=True)
    foreign = make_post_segment(db, other, content="o2", position=1)

    media_id = _upload(client, as_user, post.id, segment_id=str(foreign.id))

    row = db.get(PostMedia, media_id)
    assert (row.post_id, row.segment_id, row.unplaced) == (post.id, None, True)


def test_no_placement_is_part_one_as_before(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")

    row = db.get(PostMedia, _upload(client, as_user, post.id))

    assert (row.segment_id, row.unplaced) == (None, False)


def test_the_save_places_an_unplaced_row_on_its_new_part(db, user):
    post, seg, first = _thread(db, user)
    loose = make_post_media(db, post, r2_key="k-new", position=1, unplaced=True)
    left = make_post_media(db, post, r2_key="k-left", position=2, unplaced=True)

    apply_thread_parts(db, post, [
        PartInput(content="p1", media_ids=[first.id]),
        PartInput(id=seg.id, content="p2", media_ids=[]),
        PartInput(content="p3", media_ids=[loose.id]),
    ], user.id)
    db.commit()
    db.expire_all()

    new_seg = max(post.segments, key=lambda s: s.position)
    assert (loose.segment_id, loose.unplaced) == (new_seg.id, False)
    assert (left.segment_id, left.unplaced) == (None, True)  # listed nowhere: still on no part
    assert [m.id for m in post.media] == [first.id]


def test_library_attach_takes_the_composer_placement(db, user):
    post, seg, _first = _thread(db, user)
    asset = MediaAsset(
        id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/{uuid.uuid4()}.jpg",
        public_url="https://cdn/x", media_type="image", mime_type="image/jpeg", file_size=10,
        file_name="x.jpg", status="uploaded", source="upload",
    )
    db.add(asset)
    db.flush()

    on_saved = attach_from_library(db, user, post.id, asset.id, segment_id=seg.id)
    loose = attach_from_library(db, user, post.id, asset.id, unplaced=True)
    plain = attach_from_library(db, user, post.id, asset.id)

    assert (on_saved.segment_id, on_saved.unplaced) == (seg.id, False)
    assert (loose.segment_id, loose.unplaced) == (None, True)
    assert (plain.segment_id, plain.unplaced) == (None, False)


def test_sweep_drops_only_stale_unplaced_rows_and_retires_their_keys(db, user):
    post, _seg, first = _thread(db, user)
    old = datetime.now(timezone.utc) - UNPLACED_TTL - timedelta(minutes=5)
    stale = make_post_media(db, post, r2_key="k-stale", position=1, unplaced=True, created_at=old)
    fresh = make_post_media(db, post, r2_key="k-fresh", position=2, unplaced=True)
    placed_old = make_post_media(db, post, r2_key="k-placed", position=3, created_at=old)
    stale_id, fresh_id, placed_id = stale.id, fresh.id, placed_old.id

    assert cleanup_unplaced_media(db) == 1

    db.expire_all()
    assert db.get(PostMedia, stale_id) is None
    assert db.get(PostMedia, fresh_id) is not None
    assert db.get(PostMedia, placed_id) is not None
    assert db.get(PostMedia, first.id) is not None
    # Queued, never deleted here: the retirement deletes it only once nothing holds the key.
    assert db.get(MediaObjectRetirement, "k-stale") is not None
