"""What fills the media library and what leaves it (media library plan, stage 1).

Real routes, real DB, the moto R2 fake (its ETag is the bytes' MD5, as R2's is
for a single-part upload): images only on their own, never the same bytes
twice, deletes that never mark a file gone while its object stays, the alt
rule, the post count, and fast-start for every library video put on a post.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services import media_video, r2_storage
from tests.factories import auth_headers, make_post, make_post_media
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import image_bytes
from tests.unit.services.test_video_container import already_faststart, moov_at_end

pytestmark = pytest.mark.integration


def _exists(r2, key: str) -> bool:
    found = r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=key)
    return any(o["Key"] == key for o in found.get("Contents", []))


def _upload(client, r2, headers, post, *, body=None, name="photo.jpg", mime="image/jpeg") -> dict:
    """The composer's upload: presign, PUT, confirm."""
    body = body if body is not None else image_bytes()
    resp = client.post(
        f"/api/posts/{post.id}/media/upload",
        json={"file_name": name, "mime_type": mime, "file_size": len(body)}, headers=headers,
    )
    assert resp.status_code == 200, resp.text
    presigned = resp.json()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=presigned["r2_key"], Body=body)
    confirmed = client.post(f"/api/posts/{post.id}/media/{presigned['media_id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _direct(client, r2, db, headers, body: bytes, name="direct.jpg", *, folder_id=None) -> str:
    """A direct library upload, PUT but not yet confirmed: its asset id."""
    started = client.post("/api/media-library/upload", headers=headers, json={
        "file_name": name, "mime_type": "image/jpeg", "file_size": len(body), "folder_id": folder_id,
    })
    assert started.status_code == 200, started.text
    asset_id = started.json()["asset_id"]
    r2.put_object(Bucket=settings.r2_bucket_name, Key=db.get(MediaAsset, asset_id).r2_key, Body=body)
    return asset_id


def test_nested_folders_preserve_ownership_and_move_live_files_atomically(client, db, as_user, second_user, r2):
    folders = "/api/media-library/folders"
    library = "/api/media-library"
    peer = auth_headers(second_user)
    parent = client.post(folders, headers=as_user, json={"name": "  Campaign  "})
    assert parent.status_code == 201, parent.text
    assert parent.json()["name"] == "Campaign"
    parent_id = parent.json()["id"]
    duplicate = client.post(folders, headers=as_user, json={"name": "CAMPAIGN"})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "media_folder_exists"
    nested = client.post(folders, headers=as_user, json={"name": "Final", "parent_id": parent_id})
    assert nested.status_code == 201, nested.text
    folder_id = nested.json()["id"]
    assert nested.json()["parent_id"] == parent_id
    assert client.get(folders, headers=peer).json() == []
    assert client.get(library, headers=peer, params={"folder": folder_id}).status_code == 404
    assert client.post(folders, headers=peer, json={"name": "Denied", "parent_id": parent_id}).status_code == 404

    first = _direct(client, r2, db, as_user, image_bytes("First"))
    second = _direct(client, r2, db, as_user, image_bytes("Second"))
    for asset_id in (first, second):
        confirmed = client.post(f"{library}/{asset_id}/confirm", headers=as_user)
        assert confirmed.status_code == 200, confirmed.text
    pending = _direct(client, r2, db, as_user, image_bytes("Pending"))
    foreign = _direct(client, r2, db, peer, image_bytes("Foreign"))
    assert client.post(f"{library}/{foreign}/confirm", headers=peer).status_code == 200
    for denied_id in (pending, foreign):
        denied = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [first, denied_id], "folder_id": folder_id})
        assert denied.status_code == 404 and denied.json()["code"] == "media_move_file_not_found"
    assert client.get(library, headers=as_user, params={"folder": folder_id}).json()["items"] == []

    source_key = db.get(MediaAsset, first).r2_key
    moved = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [first, second], "folder_id": folder_id})
    assert moved.status_code == 204, moved.text
    page = client.get(library, headers=as_user, params={"folder": folder_id}).json()
    assert {row["id"] for row in page["items"]} == {first, second}
    assert page["usage"]["files"] == 3  # pending uploads still reserve space
    assert client.get(library, headers=as_user, params={"folder": "root"}).json()["items"] == []
    assert client.get(library, headers=as_user).json()["total"] == 2  # existing flat-list client
    assert _exists(r2, source_key)

    # Each row counts what opening it shows: its own live files, never a nested folder's or a pending upload.
    counts = f"{folders}/counts"
    assert client.get(counts, headers=as_user).json() == {"root": 0, "folders": {folder_id: 2}}
    assert client.get(counts, headers=peer).json() == {"root": 1, "folders": {}}

    root = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [first], "folder_id": None})
    assert root.status_code == 204, root.text
    assert [row["id"] for row in client.get(library, headers=as_user, params={"folder": "root"}).json()["items"]] == [first]
    assert client.get(counts, headers=as_user).json() == {"root": 1, "folders": {folder_id: 1}}
    assert client.post(f"{library}/delete", headers=as_user, json={"asset_ids": [second]}).status_code == 200
    assert client.get(counts, headers=as_user).json() == {"root": 1, "folders": {}}


def test_direct_upload_targets_folder_but_a_duplicate_keeps_its_original_location(client, db, as_user, second_user, r2):
    library = "/api/media-library"
    folder_id = client.post(f"{library}/folders", headers=as_user, json={"name": "Campaign"}).json()["id"]
    peer = auth_headers(second_user)
    denied = client.post(f"{library}/upload", headers=peer, json={
        "file_name": "denied.jpg", "mime_type": "image/jpeg", "file_size": 1, "folder_id": folder_id,
    })
    assert denied.status_code == 404 and denied.json()["code"] == "media_folder_not_found"

    body = image_bytes("same bytes")
    first = _direct(client, r2, db, as_user, body, folder_id=folder_id)
    uploaded = client.post(f"{library}/{first}/confirm", headers=as_user).json()
    assert uploaded["folder_id"] == folder_id and uploaded["duplicate"] is False
    second = _direct(client, r2, db, as_user, body)
    for _ in range(2):
        duplicate = client.post(f"{library}/{second}/confirm", headers=as_user).json()
        assert duplicate["duplicate"] is True and duplicate["id"] == first
        assert duplicate["folder_id"] == folder_id
    assert client.get(library, headers=as_user, params={"folder": "root"}).json()["items"] == []


def test_order_is_folder_scoped_and_preserves_the_selected_group_across_pages(client, db, as_user, second_user, r2):
    library = "/api/media-library"
    timestamps = (datetime(2026, 11, 18, tzinfo=timezone.utc) + timedelta(seconds=n) for n in range(10))

    def upload(label, headers=as_user, *, folder_id=None):
        asset_id = _direct(client, r2, db, headers, image_bytes(label), name=f"{label}.jpg", folder_id=folder_id)
        confirmed = client.post(f"{library}/{asset_id}/confirm", headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        db.get(MediaAsset, asset_id).created_at = next(timestamps)
        db.flush()
        return asset_id

    def listed(folder="root", **params):
        response = client.get(library, headers=as_user, params={"folder": folder, **params})
        assert response.status_code == 200, response.text
        return [asset["id"] for asset in response.json()["items"]]

    first, second, third, fourth = [upload(label) for label in ("one", "two", "three", "four")]
    foreign_id = upload("foreign", auth_headers(second_user))
    folder_id = client.post(f"{library}/folders", headers=as_user, json={"name": "Campaign"}).json()["id"]
    different_folder = upload("filed", folder_id=folder_id)
    assert listed(limit=2) == [fourth, third]
    assert listed(limit=2, offset=2) == [second, first]

    body = {"folder_id": None, "asset_ids": [first, second], "anchor_id": fourth, "placement": "before"}
    for denied_id in (foreign_id, different_folder):
        invalid = client.post(f"{library}/reorder", headers=as_user, json={**body, "asset_ids": [first, denied_id]})
        assert invalid.status_code == 404 and invalid.json()["code"] == "media_reorder_file_not_found"
    overlap = client.post(f"{library}/reorder", headers=as_user, json={**body, "anchor_id": first})
    assert overlap.status_code == 422 and overlap.json()["code"] == "media_reorder_invalid_anchor"
    assert listed() == [fourth, third, second, first]

    response = client.post(f"{library}/reorder", headers=as_user, json=body)
    assert response.status_code == 204, response.text
    assert listed(limit=2) == [second, first]  # stored order, independent of request order
    assert listed(limit=2, offset=2) == [fourth, third]
    assert listed(folder_id) == [different_folder]

    after = client.post(
        f"{library}/reorder", headers=as_user, json={**body, "asset_ids": [second], "anchor_id": third, "placement": "after"},
    )
    assert after.status_code == 204, after.text
    newest = upload("new")
    assert listed() == [newest, first, fourth, third, second]
    flat = client.get(library, headers=as_user).json()["items"]
    assert [asset["id"] for asset in flat] == [newest, different_folder, fourth, third, second, first]

    # Assign manual order in the destination, then verify a cross-folder move
    # joins its unranked group and a replay does not reset an existing rank.
    arrival = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [third], "folder_id": folder_id})
    assert arrival.status_code == 204, arrival.text
    assert listed(folder_id) == [different_folder, third]
    filed_reorder = client.post(f"{library}/reorder", headers=as_user, json={
        "folder_id": folder_id, "asset_ids": [third], "anchor_id": different_folder, "placement": "before",
    })
    assert filed_reorder.status_code == 204, filed_reorder.text
    assert listed(folder_id) == [third, different_folder]
    replay = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [different_folder], "folder_id": folder_id})
    assert replay.status_code == 204, replay.text
    assert listed(folder_id) == [third, different_folder]
    ranked_arrival = client.post(f"{library}/move", headers=as_user, json={"asset_ids": [first], "folder_id": folder_id})
    assert ranked_arrival.status_code == 204, ranked_arrival.text
    assert listed(folder_id) == [first, third, different_folder]


def _usage(client, headers) -> dict:
    return client.get("/api/media-library", headers=headers).json()["usage"]


# ─── what joins on its own ──────────────────────────────────────────────────


def test_a_post_video_is_shared_and_explicit_save_pins_it(client, db, user, as_user, r2, monkeypatch):
    monkeypatch.setattr(media_video, "queue_faststart", lambda media_id: None)
    post = make_post(db, user, status="draft")

    video = _upload(client, r2, as_user, post, body=already_faststart(), name="clip.mp4", mime="video/mp4")

    assert video["asset_id"]
    assert not db.get(MediaAsset, video["asset_id"]).keep_in_library
    assert _usage(client, as_user)["files"] == 1
    saved = client.post("/api/media-library", json={"media_id": video["id"]}, headers=as_user)
    assert saved.status_code == 200, saved.text
    db.expire_all()
    assert db.get(MediaAsset, video["asset_id"]).keep_in_library
    assert (saved.json()["media_type"], saved.json()["used_in_posts"]) == ("video", 1)
    assert _usage(client, as_user)["files"] == 1


def test_a_post_upload_is_staged_and_its_confirm_moves_it_into_the_library(client, db, user, as_user, r2):
    """The PUT URL outlives its confirm by up to an hour: it names a key under the swept staging prefix,
    and the confirm copies the bytes into the library and drops the staged object."""
    post = make_post(db, user, status="draft")
    body = image_bytes("staged")
    started = client.post(
        f"/api/posts/{post.id}/media/upload",
        json={"file_name": "photo.jpg", "mime_type": "image/jpeg", "file_size": len(body)}, headers=as_user,
    ).json()
    staged = started["r2_key"]
    assert staged == f"chat-incoming/{user.id}/post-{started['media_id']}"
    r2.put_object(Bucket=settings.r2_bucket_name, Key=staged, Body=body)

    confirmed = client.post(f"/api/posts/{post.id}/media/{started['media_id']}/confirm", headers=as_user)

    assert confirmed.status_code == 200, confirmed.text
    row = db.get(PostMedia, uuid.UUID(started["media_id"]))
    db.refresh(row)
    assert row.r2_key.startswith(f"{user.id}/library/") and row.r2_key.endswith(".jpg")
    assert _exists(r2, row.r2_key) and not _exists(r2, staged)


# ─── never the same bytes twice ─────────────────────────────────────────────


def test_the_same_image_in_two_posts_is_one_file(client, db, user, as_user, r2):
    first, second = make_post(db, user, status="draft"), make_post(db, user, status="draft")
    body = image_bytes("the very same picture")

    one = _upload(client, r2, as_user, first, body=body, name="a.jpg")
    two = _upload(client, r2, as_user, second, body=body, name="b.jpg")

    assert one["asset_id"] and two["asset_id"] == one["asset_id"]
    usage = _usage(client, as_user)
    assert (usage["files"], usage["bytes"]) == (1, len(body))
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == 1
    listed = client.get("/api/media-library", headers=as_user).json()["items"]
    assert [(i["id"], i["used_in_posts"]) for i in listed] == [(one["asset_id"], 2)]
    # Explicitly saving the twin answers with the file already there.
    media = make_post_media(db, make_post(db, user, status="draft"), file_size=len(body))
    db.commit()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=body)
    saved = client.post("/api/media-library", json={"media_id": str(media.id)}, headers=as_user).json()
    assert (saved["id"], saved["duplicate"]) == (one["asset_id"], True)


def test_a_direct_upload_of_a_file_already_there_keeps_one_copy(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")
    body = image_bytes("PNGDATA")
    kept = _upload(client, r2, as_user, post, body=body)["asset_id"]
    asset_id = _direct(client, r2, db, as_user, body)
    key = db.get(MediaAsset, asset_id).r2_key

    confirmed = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)

    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["id"], confirmed.json()["duplicate"]) == (kept, True)
    assert not _exists(r2, key)
    assert _usage(client, as_user)["files"] == 1 and _usage(client, as_user)["bytes"] == len(body)
    # A replayed confirm (its response lost) answers the same.
    again = client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user)
    assert (again.status_code, again.json()["id"], again.json()["duplicate"]) == (200, kept, True)
    # Different bytes of the same size are a file of their own.
    other = _direct(client, r2, db, as_user, image_bytes("OTHERDA"))
    fresh = client.post(f"/api/media-library/{other}/confirm", headers=as_user).json()
    assert (fresh["id"], fresh["duplicate"]) == (other, False)
    assert db.get(MediaAsset, other).content_etag


# ─── deleting ───────────────────────────────────────────────────────────────


def test_bulk_delete_reports_each_file(client, db, user, as_user, r2):
    post = make_post(db, user, status="draft")
    in_post = _upload(client, r2, as_user, post)["asset_id"]
    loose = [_direct(client, r2, db, as_user, image_bytes(f"LOOSE-{i}")) for i in range(2)]
    for asset_id in loose:
        assert client.post(f"/api/media-library/{asset_id}/confirm", headers=as_user).status_code == 200
    gone = str(uuid.uuid4())

    resp = client.post("/api/media-library/delete", headers=as_user, json={
        "asset_ids": [*loose, in_post, gone, loose[0]],
    })

    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "deleted": loose, "in_use": [{"id": in_post, "post_ids": [str(post.id)], "elements": [], "skills": []}], "failed": [],
        "not_found": [gone],
    }
    db.expire_all()
    assert all(db.get(MediaAsset, a).deleted_at is not None for a in loose)
    assert db.get(MediaAsset, in_post).deleted_at is None
    forced = client.post("/api/media-library/delete", headers=as_user, json={"asset_ids": [in_post], "force": True})
    assert forced.json() == {"deleted": [in_post], "in_use": [], "failed": [], "not_found": []}
    db.expire_all()
    # The post keeps its copy, no longer linked to the deleted file.
    assert [m.asset_id for m in db.query(PostMedia).filter(PostMedia.post_id == post.id)] == [None]
    # A file already deleted is no longer there to delete.
    again = client.post("/api/media-library/delete", headers=as_user, json={"asset_ids": [loose[0]]})
    assert again.json() == {"deleted": [], "in_use": [], "failed": [], "not_found": [loose[0]]}
    assert _usage(client, as_user)["files"] == 0
    assert client.post("/api/media-library/delete", headers=as_user, json={"asset_ids": []}).status_code == 422
    assert client.post("/api/media-library/delete", headers=as_user, json={
        "asset_ids": [str(uuid.uuid4()) for _ in range(101)],
    }).status_code == 422


def test_a_storage_refusal_keeps_the_file(client, db, user, second_user, as_user, r2, monkeypatch):
    post = make_post(db, user, status="draft")
    asset_id = _upload(client, r2, as_user, post)["asset_id"]
    key = db.get(MediaAsset, asset_id).r2_key
    monkeypatch.setattr(r2_storage, "delete_objects", lambda keys, bucket=None: list(keys))

    single = client.delete(f"/api/media-library/{asset_id}?force=true", headers=as_user)
    bulk = client.post("/api/media-library/delete", headers=as_user, json={"asset_ids": [asset_id], "force": True})

    assert single.status_code == 503 and single.json()["code"] == "media_delete_failed"
    assert bulk.json() == {"deleted": [], "in_use": [], "failed": [asset_id], "not_found": []}
    db.expire_all()
    assert db.get(MediaAsset, asset_id).deleted_at is None and _exists(r2, key)
    # A file storage kept stays linked to its posts.
    assert [m.asset_id for m in db.query(PostMedia).filter(PostMedia.post_id == post.id)] == [uuid.UUID(asset_id)]
    assert [i["id"] for i in client.get("/api/media-library", headers=as_user).json()["items"]] == [asset_id]
    # Someone else's id is not found for them, never "deleted", and untouched here.
    assert client.post("/api/media-library/delete", headers=auth_headers(second_user), json={
        "asset_ids": [asset_id], "force": True,
    }).json() == {"deleted": [], "in_use": [], "failed": [], "not_found": [asset_id]}
    db.expire_all()
    assert db.get(MediaAsset, asset_id).deleted_at is None


# ─── alt and the post count ─────────────────────────────────────────────────


def test_a_posts_alt_fills_the_files_alt_only_while_it_is_empty(client, db, user, as_user, r2):
    first, second = make_post(db, user, status="draft"), make_post(db, user, status="draft")
    uploaded = _upload(client, r2, as_user, first)
    asset_id = uploaded["asset_id"]

    client.patch(f"/api/posts/{first.id}/media/{uploaded['id']}", json={"alt_text": "A red bicycle"}, headers=as_user)
    copy = client.post(f"/api/posts/{second.id}/media/from-library", json={"asset_id": asset_id}, headers=as_user).json()
    client.patch(f"/api/posts/{second.id}/media/{copy['id']}", json={"alt_text": "Other caption"}, headers=as_user)
    client.patch(f"/api/posts/{first.id}/media/{uploaded['id']}", json={"alt_text": ""}, headers=as_user)

    db.expire_all()
    assert db.get(MediaAsset, asset_id).alt_text == "A red bicycle"
    patched = client.patch(f"/api/media-library/{asset_id}", json={"alt_text": "  Bike by a wall  "}, headers=as_user)
    assert patched.status_code == 200, patched.text
    assert (patched.json()["alt_text"], patched.json()["used_in_posts"]) == ("Bike by a wall", 2)
    db.expire_all()
    assert db.get(PostMedia, copy["id"]).alt_text == "Other caption"  # a post keeps its own
    assert client.patch(f"/api/media-library/{asset_id}", json={"alt_text": "a" * 1001}, headers=as_user).status_code == 422
    assert client.patch(f"/api/media-library/{asset_id}", json={"alt_text": None}, headers=as_user).json()["alt_text"] is None
    assert client.patch(f"/api/media-library/{uuid.uuid4()}", json={"alt_text": "x"}, headers=as_user).status_code == 404


def test_a_shadow_draft_and_a_removed_attachment_are_not_a_use(client, db, user, as_user, r2):
    """Neither counts in the library's usage; a delete asks only for the chat board's post, never the removed
    attachment (a board card loses the file, so it asks first )."""
    post = make_post(db, user, status="draft")
    asset_id = _upload(client, r2, as_user, post)["asset_id"]
    shadow = make_post(db, user, status="session_shadow")
    client.post(f"/api/posts/{shadow.id}/media/from-library", json={"asset_id": asset_id}, headers=as_user)
    db.query(PostMedia).filter(PostMedia.post_id == post.id).update({"status": "removed"})
    db.commit()

    listed = client.get("/api/media-library", headers=as_user).json()["items"]
    deleted = client.delete(f"/api/media-library/{asset_id}", headers=as_user)

    assert [i["used_in_posts"] for i in listed] == [0]
    assert deleted.status_code == 409 and deleted.json()["detail"]["post_ids"] == [str(shadow.id)], deleted.text
    forced = client.delete(f"/api/media-library/{asset_id}?force=true", headers=as_user)
    assert forced.status_code == 204, forced.text


# ─── a library video on a post ──────────────────────────────────────────────


@pytest.mark.parametrize(("make", "queued"), [(moov_at_end, True), (already_faststart, False)])
def test_any_library_video_put_on_a_post_gets_fast_start(client, db, user, as_user, r2, monkeypatch, make, queued):
    """Reproduced 2026-11-17 on the worktree stack: a copy saved from a post
    before its remux ran keeps the moov at the end, and attaching it elsewhere
    queued nothing (only direct uploads were remuxed)."""
    calls = []
    monkeypatch.setattr(media_video, "queue_faststart", calls.append)
    source = make_post(db, user, status="draft")
    video = _upload(client, r2, as_user, source, body=make(), name="clip.mp4", mime="video/mp4")
    asset_id = client.post("/api/media-library", json={"media_id": video["id"]}, headers=as_user).json()["id"]
    calls.clear()

    target = make_post(db, user, status="draft")
    attached = client.post(f"/api/posts/{target.id}/media/from-library", json={"asset_id": asset_id}, headers=as_user)

    assert attached.status_code == 200, attached.text
    assert calls == ([uuid.UUID(attached.json()["id"])] if queued else [])
    assert attached.json()["duration_seconds"] is not None
