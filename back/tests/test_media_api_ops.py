"""Integration tests for list / delete / reorder media.

These are the read + mutate verbs on an existing carousel. Two things are pinned
that a refactor most easily breaks: `get_post_media` serves `removed` rows (dead
URLs, but the contract callers rely on) and every verb is tenant-scoped with the
paired "no R2 object was touched" assertion — a 404 that still deleted the blob is
worse than a 200. Split out of `test_media_api.py` for the 500-line cap.
"""

from __future__ import annotations

import uuid

import botocore.exceptions
import pytest

from app.config import settings
from app.models.post_media import PostMedia
from tests.factories import make_post, make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _media_url(post_id) -> str:
    return f"/api/posts/{post_id}/media"


def _put(r2, key: str) -> None:
    r2.put_object(Bucket=settings.r2_bucket_name, Key=key, Body=b"x")


def _exists(r2, key: str) -> bool:
    try:
        r2.head_object(Bucket=settings.r2_bucket_name, Key=key)
        return True
    except botocore.exceptions.ClientError:
        return False


# --------------------------------------------------------------------------- #
# GET list
# --------------------------------------------------------------------------- #
def test_list_excludes_pending_includes_removed_ordered_by_position(client, db, user, as_user, r2):
    """The list hides `pending` uploads-in-flight but SERVES `removed` rows
    (dead public_urls), ordered by position — a future "hide removed" is a decision."""
    post = make_post(db, user, status="draft")
    make_post_media(db, post, status="pending", position=3)
    make_post_media(db, post, status="uploaded", position=2)
    make_post_media(db, post, status="uploaded", position=0)
    make_post_media(db, post, status="removed", position=1)

    resp = client.get(_media_url(post.id), headers=as_user)

    assert resp.status_code == 200
    body = resp.json()
    assert [m["position"] for m in body] == [0, 1, 2]
    assert {m["status"] for m in body} == {"uploaded", "removed"}


def test_list_on_another_users_post_is_404(client, db, user, second_user, as_user, r2):
    """The route ownership check 404s on a peer's post before serving any rows."""
    peer_post = make_post(db, second_user, status="draft")
    make_post_media(db, peer_post, status="uploaded")
    resp = client.get(_media_url(peer_post.id), headers=as_user)
    assert resp.status_code == 404


# --------------------------------------------------------------------------- #
# DELETE single
# --------------------------------------------------------------------------- #
def test_delete_removes_blob_and_row(client, db, user, as_user, r2):
    """Deleting an uploaded item removes exactly its blob and its row."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="uploaded")
    _put(r2, media.r2_key)

    resp = client.delete(f"{_media_url(post.id)}/{media.id}", headers=as_user)

    assert resp.status_code == 204
    assert not _exists(r2, media.r2_key)
    assert db.query(PostMedia).filter(PostMedia.id == media.id).first() is None


def test_delete_another_users_media_is_404_and_leaves_blob(client, db, user, second_user, as_user, r2):
    """A peer's media id → 404 with the blob and row intact. Proves the delete
    never fired for a foreign row (a 404-that-still-deleted would be the worst case)."""
    peer_post = make_post(db, second_user, status="draft")
    peer_media = make_post_media(db, peer_post, status="uploaded")
    _put(r2, peer_media.r2_key)

    resp = client.delete(f"{_media_url(peer_post.id)}/{peer_media.id}", headers=as_user)

    assert resp.status_code == 404
    assert _exists(r2, peer_media.r2_key)
    assert db.query(PostMedia).filter(PostMedia.id == peer_media.id).first() is not None


def test_delete_without_token_is_401(client, db, user, r2):
    """No Bearer → 401."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="uploaded")
    resp = client.delete(f"{_media_url(post.id)}/{media.id}")
    assert resp.status_code == 401


def test_delete_ignores_path_post_id(client, db, user, as_user, r2):
    """Delete is keyed on (user, media_id) — a mismatched path post_id still
    succeeds. Pinned so the ignored path param is an explicit contract, not luck."""
    post_a = make_post(db, user, status="draft")
    post_b = make_post(db, user, status="draft")
    media = make_post_media(db, post_a, status="uploaded")

    resp = client.delete(f"{_media_url(post_b.id)}/{media.id}", headers=as_user)

    assert resp.status_code == 204
    assert db.query(PostMedia).filter(PostMedia.id == media.id).first() is None


# --------------------------------------------------------------------------- #
# PUT reorder
# --------------------------------------------------------------------------- #
def test_reorder_renumbers_to_list_order(client, db, user, as_user, r2):
    """Positions become each id's index in the request order; response is by
    position, so a reversed request yields the reversed carousel."""
    post = make_post(db, user, status="draft")
    m0 = make_post_media(db, post, status="uploaded", position=0)
    m1 = make_post_media(db, post, status="uploaded", position=1)
    m2 = make_post_media(db, post, status="uploaded", position=2)

    resp = client.put(
        f"{_media_url(post.id)}/reorder",
        json={"media_ids": [str(m2.id), str(m1.id), str(m0.id)]},
        headers=as_user,
    )

    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()] == [str(m2.id), str(m1.id), str(m0.id)]
    for m, pos in ((m2, 0), (m1, 1), (m0, 2)):
        db.refresh(m)
        assert m.position == pos


def test_reorder_ignores_foreign_media_ids(client, db, user, as_user, r2):
    """A foreign media id in the list is skipped (not in the post's map); its
    own position is untouched and own rows renumber by their list index."""
    post = make_post(db, user, status="draft")
    m0 = make_post_media(db, post, status="uploaded", position=0)
    m1 = make_post_media(db, post, status="uploaded", position=1)
    other_post = make_post(db, user, status="draft")
    foreign = make_post_media(db, other_post, status="uploaded", position=7)

    resp = client.put(
        f"{_media_url(post.id)}/reorder",
        json={"media_ids": [str(m1.id), str(foreign.id), str(m0.id)]},
        headers=as_user,
    )

    assert resp.status_code == 200
    db.refresh(m1)
    db.refresh(m0)
    db.refresh(foreign)
    assert m1.position == 0  # index 0
    assert m0.position == 2  # index 2 (foreign at index 1 was skipped)
    assert foreign.position == 7  # untouched


def test_reorder_on_another_users_post_is_404(client, db, user, second_user, as_user, r2):
    """Reorder is post-owner scoped — a peer's post → 404 and no renumber."""
    peer_post = make_post(db, second_user, status="draft")
    peer_media = make_post_media(db, peer_post, status="uploaded", position=5)

    resp = client.put(
        f"{_media_url(peer_post.id)}/reorder",
        json={"media_ids": [str(peer_media.id)]},
        headers=as_user,
    )

    assert resp.status_code == 404
    db.refresh(peer_media)
    assert peer_media.position == 5


def test_reorder_updates_pending_row_but_hides_it_from_response(client, db, user, as_user, r2):
    """The reorder query spans `pending|uploaded`, so a pending row's position
    IS updated — yet it stays out of the response, which serves non-pending only."""
    post = make_post(db, user, status="draft")
    uploaded = make_post_media(db, post, status="uploaded", position=0)
    pending = make_post_media(db, post, status="pending", position=5)

    resp = client.put(
        f"{_media_url(post.id)}/reorder",
        json={"media_ids": [str(uploaded.id), str(pending.id)]},
        headers=as_user,
    )

    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()] == [str(uploaded.id)]
    db.refresh(pending)
    assert pending.position == 1


def test_reorder_with_empty_list_is_noop(client, db, user, as_user, r2):
    """An empty list changes nothing and still returns all non-pending rows."""
    post = make_post(db, user, status="draft")
    rows = [make_post_media(db, post, status="uploaded", position=i) for i in range(3)]

    resp = client.put(
        f"{_media_url(post.id)}/reorder", json={"media_ids": []}, headers=as_user
    )

    assert resp.status_code == 200
    assert len(resp.json()) == 3
    for i, m in enumerate(rows):
        db.refresh(m)
        assert m.position == i

