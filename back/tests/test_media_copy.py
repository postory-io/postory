"""Integration tests for media copy-on-duplicate.

`copy_post_media` server-side-copies each blob to a fresh key and clones the row for
a new owner/post. Two behaviours are load-bearing and pinned: a per-row `copy_object`
failure is swallowed so the rest still copy (partial copy is intentional), and
segment ids are remapped so per-part media lands on the right thread part (unmapped →
demoted to part 1). The `POST /duplicate` route is exercised end-to-end on top.

I56 pins the retention window: the clone is a new blob, so it gets a fresh 30 days
instead of inheriting the source's (possibly nearly-expired) `expires_at`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import botocore.exceptions
import pytest

from app.config import settings
from app.models.post_media import PostMedia
from app.services.media import copy_post_media
from tests.factories import make_post, make_post_media, make_thread_post, make_user
from tests.factories import auth_headers
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _put(r2, key: str) -> None:
    r2.put_object(Bucket=settings.r2_bucket_name, Key=key, Body=key.encode())


def _exists(r2, key: str) -> bool:
    try:
        r2.head_object(Bucket=settings.r2_bucket_name, Key=key)
        return True
    except botocore.exceptions.ClientError:
        return False


def _put_all(r2, rows) -> None:
    for m in rows:
        _put(r2, m.r2_key)


class _CopySpy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []


@pytest.fixture()
def copy_spy(monkeypatch, r2):
    spy = _CopySpy()
    from app.services import r2_storage as media_mod

    real = media_mod.copy_object

    def wrapper(src, dst):
        spy.calls.append((src, dst))
        return real(src, dst)

    monkeypatch.setattr(media_mod, "copy_object", wrapper)
    return spy


def _dest_rows(db, dest_post) -> list[PostMedia]:
    return db.query(PostMedia).filter(PostMedia.post_id == dest_post.id).order_by(PostMedia.position).all()


# --------------------------------------------------------------------------- #
# copy_post_media directly
# --------------------------------------------------------------------------- #
def test_copy_mints_fresh_ids_and_keys(client, db, user, copy_spy, r2):
    """Each source row yields a new row with a fresh id and a dest-scoped key,
    and one `copy_object` per row lands the blob at the new key."""
    src = make_post(db, user, status="draft")
    src_media = [make_post_media(db, src, status="uploaded", position=i) for i in range(3)]
    _put_all(r2, src_media)
    dest = make_post(db, user, status="draft")

    copy_post_media(db, src.id, dest.id, user.id)

    dest_rows = _dest_rows(db, dest)
    assert len(dest_rows) == 3
    src_ids = {m.id for m in src_media}
    for m in dest_rows:
        assert m.id not in src_ids
        assert m.r2_key.startswith(f"{user.id}/library/")
        assert _exists(r2, m.r2_key)
    assert len(copy_spy.calls) == 3


def test_copy_rewrites_owner_and_post(client, db, user, second_user, copy_spy, r2):
    """Copying to another owner rewrites `user_id` + `post_id` on every clone —
    the copy must never leave a row pointing at the source tenant."""
    src = make_post(db, user, status="draft")
    src_media = [make_post_media(db, src, status="uploaded", position=i) for i in range(2)]
    _put_all(r2, src_media)
    dest = make_post(db, second_user, status="draft")

    copy_post_media(db, src.id, dest.id, second_user.id)

    for m in _dest_rows(db, dest):
        assert m.user_id == second_user.id
        assert m.post_id == dest.id


def test_copy_maps_segment_ids_to_destination_parts(client, db, user, copy_spy, r2):
    """part-1 media (segment_id NULL) stays on part 1; segment media is remapped
    to the destination's corresponding segment via `segment_id_map`."""
    src = make_thread_post(db, user, parts=("one", "two"))
    src_seg = src.segments[0]
    part1 = make_post_media(db, src, status="uploaded", segment_id=None, position=0)
    part2 = make_post_media(db, src, status="uploaded", segment_id=src_seg.id, position=1)
    _put_all(r2, [part1, part2])
    dest = make_thread_post(db, user, parts=("one", "two"))
    dest_seg = dest.segments[0]

    copy_post_media(db, src.id, dest.id, user.id, {src_seg.id: dest_seg.id})

    dest_rows = _dest_rows(db, dest)
    by_seg = {m.segment_id for m in dest_rows}
    assert None in by_seg
    assert dest_seg.id in by_seg


def test_copy_demotes_unmapped_segment_to_part_one(client, db, user, copy_spy, r2):
    """A source segment absent from the map is demoted to part 1 (segment_id
    NULL), not raised on — the copy degrades gracefully."""
    src = make_thread_post(db, user, parts=("one", "two"))
    src_seg = src.segments[0]
    seg_media = make_post_media(db, src, status="uploaded", segment_id=src_seg.id, position=0)
    _put(r2, seg_media.r2_key)
    dest = make_post(db, user, status="draft")

    copy_post_media(db, src.id, dest.id, user.id, {})

    dest_rows = _dest_rows(db, dest)
    assert len(dest_rows) == 1
    assert dest_rows[0].segment_id is None


def test_copy_partial_failure_skips_only_that_row(client, db, user, monkeypatch, caplog, r2):
    """`copy_object` failing on row 2 of 3 leaves rows 1 and 3 copied, row 2
    absent, no exception escaping — partial copy is the designed behaviour."""
    src = make_post(db, user, status="draft")
    src_media = [make_post_media(db, src, status="uploaded", position=i) for i in range(3)]
    _put_all(r2, src_media)
    dest = make_post(db, user, status="draft")

    from app.services import r2_storage as media_mod

    real = media_mod.copy_object
    calls = {"n": 0}

    def flaky(src_key, dst_key):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("R2 copy blip")
        return real(src_key, dst_key)

    monkeypatch.setattr(media_mod, "copy_object", flaky)

    with caplog.at_level("ERROR"):
        copy_post_media(db, src.id, dest.id, user.id)

    assert len(_dest_rows(db, dest)) == 2
    assert sum("Failed to copy media" in r.message for r in caplog.records) == 1


def test_copy_skips_pending_source_rows(client, db, user, copy_spy, r2):
    """Only non-pending source rows are copied — `get_post_media` excludes
    pending, so an in-flight upload is not duplicated."""
    src = make_post(db, user, status="draft")
    pending = make_post_media(db, src, status="pending", position=0)
    uploaded = make_post_media(db, src, status="uploaded", position=1)
    _put(r2, uploaded.r2_key)
    dest = make_post(db, user, status="draft")

    copy_post_media(db, src.id, dest.id, user.id)

    assert len(_dest_rows(db, dest)) == 1
    assert len(copy_spy.calls) == 1


def test_copy_refreshes_retention_window(client, db, user, copy_spy, r2):
    """A duplicate of media that expires in 1 h should get ~now + 30 days, not the
    source's imminent expiry."""
    now = datetime.now(timezone.utc)
    src = make_post(db, user, status="draft")
    media = make_post_media(
        db, src, status="uploaded", uploaded_at=now - timedelta(days=6, hours=23),
        expires_at=now + timedelta(hours=1),
    )
    _put(r2, media.r2_key)
    dest = make_post(db, user, status="draft")

    copy_post_media(db, src.id, dest.id, user.id)

    clone = _dest_rows(db, dest)[0]
    assert clone.expires_at > now + timedelta(days=29)


# --------------------------------------------------------------------------- #
# POST /api/posts/{id}/duplicate end-to-end
# --------------------------------------------------------------------------- #
def test_duplicate_route_clones_thread_media(client, db, user, as_user, copy_spy, r2):
    """Duplicating a 2-part thread with one image each yields a new draft whose
    two parts each carry a media row on distinct, caller-owned keys."""
    src = make_thread_post(db, user, parts=("one", "two"))
    src_seg = src.segments[0]
    part1 = make_post_media(db, src, status="uploaded", segment_id=None, position=0)
    part2 = make_post_media(db, src, status="uploaded", segment_id=src_seg.id, position=1)
    _put_all(r2, [part1, part2])

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=as_user)

    assert resp.status_code == 201, resp.text
    new_post_id = uuid.UUID(resp.json()["id"])
    new_rows = db.query(PostMedia).filter(PostMedia.post_id == new_post_id).all()
    assert len(new_rows) == 2
    src_keys = {part1.r2_key, part2.r2_key}
    for m in new_rows:
        assert m.user_id == user.id
        assert m.r2_key not in src_keys
        assert m.r2_key.startswith(f"{user.id}/library/")
    assert len(copy_spy.calls) == 2


def test_duplicate_another_users_post_is_404_and_copies_nothing(client, db, user, second_user, as_user, copy_spy, r2):
    """Duplicating a peer's post → 404 before any blob is copied."""
    peer = make_post(db, second_user, status="draft")
    make_post_media(db, peer, status="uploaded")

    resp = client.post(f"/api/posts/{peer.id}/duplicate", headers=as_user)

    assert resp.status_code == 404
    assert copy_spy.calls == []


def test_duplicate_route_saves_nothing_when_storage_fails_a_copy(client, db, user, as_user, monkeypatch, r2):
    """The Duplicate copies every stored file or saves nothing —
    a storage failure is a retryable 503 ``storage_unavailable``, no half draft left
    (``copy_post_media(whole=True)``; the bare copy above still skips a failed row)."""
    from app.models.post import Post
    from app.services import r2_storage as media_mod

    src = make_post(db, user, status="draft")
    _put_all(r2, [make_post_media(db, src, status="uploaded", position=i) for i in range(2)])
    real, calls = media_mod.copy_object, {"n": 0}

    def flaky(src_key, dst_key):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("R2 copy blip")
        return real(src_key, dst_key)

    monkeypatch.setattr(media_mod, "copy_object", flaky)

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=as_user)

    assert resp.status_code == 503, resp.text
    assert "storage_unavailable" in resp.text
    db.expire_all()
    assert db.query(Post).filter(Post.source_post_id == src.id).count() == 0
