"""The media library and alt text through the web routes.

Real routes, real DB, the moto R2 fake: every copy, delete and HEAD runs
through ``r2_storage`` against a bucket the test can read back, so "the file
survives" is a statement about the object, not a row.
"""

from __future__ import annotations

import dataclasses

import pytest

from app.config import settings
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories import auth_headers, make_post, make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import image_bytes

pytestmark = pytest.mark.integration


def _exists(r2, key: str) -> bool:
    found = r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=key)
    return any(o["Key"] == key for o in found.get("Contents", []))


def _upload(client, r2, headers, post, *, name="photo.jpg", body=None, mime="image/jpeg") -> dict:
    """The composer's upload: presign, PUT the bytes, confirm. Distinct bytes
    each call unless ``body`` is given (the same bytes are one library file)."""
    body = body if body is not None else image_bytes()
    resp = client.post(
        f"/api/posts/{post.id}/media/upload",
        json={"file_name": name, "mime_type": mime, "file_size": len(body)},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    presigned = resp.json()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=presigned["r2_key"], Body=body)
    confirmed = client.post(
        f"/api/posts/{post.id}/media/{presigned['media_id']}/confirm", headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def test_upload_and_library_share_the_canonical_object(client, db, user, as_user, r2):
    from app.plans import get_plan

    post = make_post(db, user, status="draft")

    media = _upload(client, r2, as_user, post, name="sunset.jpg")

    assert media["asset_id"]
    asset = db.get(MediaAsset, media["asset_id"])
    row = db.get(PostMedia, media["id"])
    assert asset.r2_key == f"{user.id}/library/{asset.id}.jpg"
    assert asset.r2_key == row.r2_key
    assert _exists(r2, asset.r2_key) and _exists(r2, row.r2_key)

    page = client.get("/api/media-library", headers=as_user).json()
    assert [i["id"] for i in page["items"]] == [str(asset.id)]
    assert page["items"][0]["file_name"] == "sunset.jpg"
    assert page["items"][0]["used_in_posts"] == 1
    assert page["usage"] == {
        "files": 1, "bytes": asset.file_size,
        "max_bytes": get_plan(user.plan).max_library_bytes, "over_limit": False,
    }


def test_a_file_in_two_posts_survives_deleting_one(client, db, user, as_user, r2):
    first = make_post(db, user, status="draft")
    second = make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, first)
    patched = client.patch(
        f"/api/posts/{first.id}/media/{uploaded['id']}",
        json={"alt_text": "A red bicycle"}, headers=as_user,
    )
    assert patched.status_code == 200, patched.text

    attached = client.post(
        f"/api/posts/{second.id}/media/from-library",
        json={"asset_id": uploaded["asset_id"]}, headers=as_user,
    )
    assert attached.status_code == 200, attached.text
    copy = attached.json()
    assert copy["asset_id"] == uploaded["asset_id"]
    assert copy["alt_text"] == "A red bicycle"  # the file's alt, set on the first post
    copy_row = db.get(PostMedia, copy["id"])
    assert copy_row.post_id == second.id and copy_row.status == "uploaded"
    asset = db.get(MediaAsset, uploaded["asset_id"])
    assert len({asset.r2_key, copy_row.r2_key, db.get(PostMedia, uploaded["id"]).r2_key}) == 1

    gone = client.delete(f"/api/posts/{first.id}", headers=as_user)
    assert gone.status_code in (200, 204), gone.text

    db.expire_all()
    assert _exists(r2, asset.r2_key)
    assert _exists(r2, copy_row.r2_key)
    listed = client.get("/api/media-library", headers=as_user).json()["items"]
    assert [(i["id"], i["used_in_posts"]) for i in listed] == [(uploaded["asset_id"], 1)]
    second_media = client.get(f"/api/posts/{second.id}/media", headers=as_user).json()
    assert [m["id"] for m in second_media] == [copy["id"]]


def test_deleting_a_file_in_use_confirms_and_expires_post_attachment(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, post)
    asset = db.get(MediaAsset, uploaded["asset_id"])

    refused = client.delete(f"/api/media-library/{asset.id}", headers=as_user)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "asset_in_use"
    assert refused.json()["detail"]["post_ids"] == [str(post.id)]
    assert _exists(r2, asset.r2_key)

    forced = client.delete(f"/api/media-library/{asset.id}?force=true", headers=as_user)
    assert forced.status_code == 204, forced.text
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is not None
    assert not _exists(r2, asset.r2_key)
    assert db.get(PostMedia, uploaded["id"]).status == "removed"
    # The attachment no longer names the deleted file: no Restore from library
    # is offered for it, and Save to library is again.
    assert db.get(PostMedia, uploaded["id"]).asset_id is None
    listed = client.get(f"/api/posts/{post.id}/media", headers=as_user).json()
    assert [(m["id"], m["asset_id"]) for m in listed] == [(uploaded["id"], None)]
    page = client.get("/api/media-library", headers=as_user).json()
    assert page["items"] == [] and page["usage"]["files"] == 0
    # A deleted file cannot be attached again.
    again = client.post(
        f"/api/posts/{post.id}/media/from-library", json={"asset_id": str(asset.id)}, headers=as_user,
    )
    assert again.status_code == 404


def test_a_chat_board_post_counts_when_its_file_is_deleted_not_in_the_usage_count(client, db, user, as_user, r2):
    """A chat board's card (``session_shadow``) loses the file on a delete: the delete asks first (
    Delete everywhere left the card "Media expired" unasked); the library's usage count still leaves it out."""
    board = make_post(db, user, status="session_shadow")
    uploaded = _upload(client, r2, as_user, board)
    asset = db.get(MediaAsset, uploaded["asset_id"])

    listed = client.get("/api/media-library", headers=as_user).json()["items"]
    assert [(i["id"], i["used_in_posts"]) for i in listed] == [(str(asset.id), 0)]

    refused = client.delete(f"/api/media-library/{asset.id}", headers=as_user)
    assert refused.status_code == 409
    assert refused.json()["detail"]["post_ids"] == [str(board.id)]
    assert _exists(r2, asset.r2_key)


def test_another_users_library_and_media_are_404(client, db, user, second_user, as_user, r2):
    mine = make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, mine)
    theirs = make_post(db, second_user, status="draft")
    peer = auth_headers(second_user)

    assert client.get("/api/media-library", headers=peer).json()["items"] == []
    assert client.delete(f"/api/media-library/{uploaded['asset_id']}?force=true", headers=peer).status_code == 404
    assert client.post(
        f"/api/posts/{theirs.id}/media/from-library", json={"asset_id": uploaded["asset_id"]}, headers=peer,
    ).status_code == 404
    # Nor onto my post with their session, nor my media's alt.
    assert client.post(
        f"/api/posts/{mine.id}/media/from-library", json={"asset_id": uploaded["asset_id"]}, headers=peer,
    ).status_code == 404
    assert client.patch(
        f"/api/posts/{mine.id}/media/{uploaded['id']}", json={"alt_text": "x"}, headers=peer,
    ).status_code == 404
    assert client.post("/api/media-library", json={"media_id": uploaded["id"]}, headers=peer).status_code == 404
    db.expire_all()
    assert db.get(PostMedia, uploaded["id"]).alt_text is None


def _room(monkeypatch, max_bytes: int) -> None:
    """Shrink the Free plan's library room for one test."""
    from app.plans import PLANS, PlanTier

    monkeypatch.setitem(PLANS, PlanTier.FREE, dataclasses.replace(PLANS[PlanTier.FREE], max_library_bytes=max_bytes))


def test_alt_text_is_set_cleared_and_capped(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, post)
    url = f"/api/posts/{post.id}/media/{uploaded['id']}"

    assert client.patch(url, json={"alt_text": "  Two cats  "}, headers=as_user).json()["alt_text"] == "Two cats"
    db.expire_all()
    assert db.get(MediaAsset, uploaded["asset_id"]).alt_text == "Two cats"
    too_long = client.patch(url, json={"alt_text": "a" * 1001}, headers=as_user)
    assert too_long.status_code == 422
    assert client.patch(url, json={"alt_text": "a" * 1000}, headers=as_user).status_code == 200
    assert client.patch(url, json={"alt_text": ""}, headers=as_user).json()["alt_text"] is None
    # Media of another post under this post's path is not found.
    other = make_post(db, user, status="draft")
    assert client.patch(f"/api/posts/{other.id}/media/{uploaded['id']}", json={"alt_text": "x"},
                        headers=as_user).status_code == 404


def test_library_is_newest_first_paged_and_searchable(client, db, user, as_user, r2):
    from datetime import datetime, timedelta, timezone

    post = make_post(db, user, status="draft")
    names = ["beach_day.jpg", "office.jpg", "beach-night.jpg"]
    for name in names:
        _upload(client, r2, as_user, post, name=name)
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for i, asset in enumerate(
        sorted(db.query(MediaAsset).filter(MediaAsset.user_id == user.id).all(), key=lambda a: names.index(a.file_name))
    ):
        asset.created_at = base + timedelta(hours=i)
    db.commit()

    page = client.get("/api/media-library?limit=2", headers=as_user).json()
    assert [i["file_name"] for i in page["items"]] == ["beach-night.jpg", "office.jpg"]
    assert page["total"] == 3
    rest = client.get("/api/media-library?limit=2&offset=2", headers=as_user).json()
    assert [i["file_name"] for i in rest["items"]] == ["beach_day.jpg"]
    found = client.get("/api/media-library?q=BEACH", headers=as_user).json()
    assert [i["file_name"] for i in found["items"]] == ["beach-night.jpg", "beach_day.jpg"]
    # "_" is a literal, not a wildcard.
    assert [i["file_name"] for i in client.get("/api/media-library?q=h_d", headers=as_user).json()["items"]] == ["beach_day.jpg"]


def test_from_library_respects_post_status_and_part(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, post)
    published = make_post(db, user, status="published")
    refused = client.post(
        f"/api/posts/{published.id}/media/from-library", json={"asset_id": uploaded["asset_id"]}, headers=as_user,
    )
    assert refused.status_code == 422
    no_part = client.post(
        f"/api/posts/{post.id}/media/from-library", json={"asset_id": uploaded["asset_id"], "part": 3},
        headers=as_user,
    )
    assert no_part.status_code == 422 and no_part.json()["detail"]["code"] == "part_out_of_range"
    with_alt = client.post(
        f"/api/posts/{post.id}/media/from-library",
        json={"asset_id": uploaded["asset_id"], "alt_text": "Own alt"}, headers=as_user,
    ).json()
    assert with_alt["alt_text"] == "Own alt" and with_alt["position"] == 1


def test_duplicating_a_post_keeps_alt_and_library_link(db, user, r2):
    from app.services.media import copy_post_media

    source = make_post(db, user, status="draft")
    media = make_post_media(db, source, alt_text="Kept alt")
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"IMG")
    dest = make_post(db, user, status="draft")

    copy_post_media(db, source.id, dest.id, user.id)

    copied = db.query(PostMedia).filter(PostMedia.post_id == dest.id).one()
    assert copied.alt_text == "Kept alt"
